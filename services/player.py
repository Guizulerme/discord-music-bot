import asyncio
import logging
import random
import time
from collections import deque
from itertools import islice

import discord

from config import (
    AUDIO_CLEANUP_TIMEOUT, DEFAULT_VOLUME, HISTORY_LIMIT, MAX_QUEUE,
    PLAYBACK_STALL_TIMEOUT, PREFETCH_COUNT,
)
from services.audio import CachedAudio
from services.downloader import download_audio
from services.prefetch import PrefetchCache
from utils.logging_setup import log_failure

logger = logging.getLogger('music_bot.player')

class MusicPlayer:

    def __init__(self, database=None, guild_id=None):
        self.database = database
        self.guild_id = guild_id
        self.queue = deque()
        self.history = deque(maxlen=HISTORY_LIMIT)
        self.returning = False
        self.current = None
        self.volume = DEFAULT_VOLUME
        self.lock = asyncio.Lock()
        self.loop = False
        self.shuffle = False
        self.task = None
        self.cache = None
        self.retired = set()
        self.started_at = None
        self.paused_at = None
        self._playback_resumed_at = 0
        self.skipping = False
        self.status = 'Aguardando música'
        self.idle_since = None
        self.empty_since = None

    @property
    def elapsed(self):
        if self.started_at is None:
            return 0
        end = self.paused_at if self.paused_at is not None else time.monotonic()
        elapsed = max(0, end - self.started_at)
        if self.current and self.current.duration is not None:
            return min(elapsed, self.current.duration)
        return elapsed

    def play_next(self, voice):
        if self.task is not None or not self.queue or (not voice.is_connected()):
            return False
        self.task = asyncio.create_task(self._run(voice))
        return True

    async def _play_file(self, voice, file):
        event_loop = asyncio.get_running_loop()
        finished = event_loop.create_future()
        cleaned = asyncio.Event()
        audio = CachedAudio(
            discord.FFmpegPCMAudio(file, options='-vn -loglevel warning', stderr=None),
            volume=self.volume, loop=event_loop, cleaned=cleaned
        )
        started = False

        def after(error):

            def deliver():
                if not finished.done():
                    finished.set_result(error)
            try:
                event_loop.call_soon_threadsafe(deliver)
            except RuntimeError:
                pass
        try:
            voice.play(audio, after=after)
            started = True
            self.started_at = time.monotonic()
            self._playback_resumed_at = self.started_at
            self.paused_at = None
            self.status = 'Reproduzindo'
            while not finished.done():
                last_progress = max(self._playback_resumed_at, audio.last_frame_at)
                if self.paused_at is None and time.monotonic() - last_progress >= PLAYBACK_STALL_TIMEOUT:
                    voice.stop()
                    raise TimeoutError('A fonte de áudio parou de enviar quadros.')
                await asyncio.wait((finished,), timeout=min(1, PLAYBACK_STALL_TIMEOUT))
            return (finished.result(), self.elapsed)
        finally:
            finished.cancel()
            if started:
                try:
                    await asyncio.wait_for(cleaned.wait(), timeout=AUDIO_CLEANUP_TIMEOUT)
                except TimeoutError:
                    pass
            if not cleaned.is_set():
                try:
                    async with asyncio.timeout(AUDIO_CLEANUP_TIMEOUT):
                        await asyncio.to_thread(audio.cleanup)
                        await cleaned.wait()
                except Exception as error:
                    log_failure(logger, 'Falha na limpeza da fonte de áudio', error)

    async def _run(self, voice):
        owner = asyncio.current_task()
        cache = None
        try:
            # Aguarda a limpeza da sessão anterior.
            if self.retired:
                await asyncio.gather(*(asyncio.shield(task) for task in tuple(self.retired)), return_exceptions=True)
            cache = PrefetchCache(download_audio)
            self.cache = cache
            while self.queue and voice.is_connected():
                track = self.queue.popleft()
                self.current = track
                self.started_at = None
                self.paused_at = None
                self.skipping = False
                self.status = 'Preparando áudio...'
                self.returning = False
                played_in_session = False
                try:
                    self._sync_cache()
                    file = await cache.get(track)
                    if not voice.is_connected():
                        break
                    while voice.is_connected():
                        if self.skipping:
                            break
                        error, elapsed = await self._play_file(voice, file)
                        if error is None and elapsed > 0:
                            played_in_session = True
                        if self.skipping:
                            self.status = 'Faixa pulada'
                            break
                        if error:
                            raise RuntimeError(str(error))
                        duration = track.duration
                        if duration:
                            tolerance = max(2, min(8, duration * 0.05))
                            interrupted = elapsed <= 0 or elapsed + tolerance < duration
                        else:
                            interrupted = elapsed < 1
                        if interrupted or not voice.is_connected():
                            self.status = 'Áudio terminou antes do esperado'
                            logger.warning('Faixa interrompida: %.1fs de %ss.', elapsed, duration)
                            break
                        await self._record_history(track)
                        if self.skipping:
                            self.status = 'Faixa pulada'
                            break
                        if not self.loop:
                            self.status = 'Faixa encerrada'
                            break
                        self.started_at = None
                        self.paused_at = None
                        self.status = 'Repetindo música...'
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    if self.skipping:
                        self.status = 'Faixa pulada'
                    else:
                        log_failure(logger, 'Falha na reprodução da faixa', error)
                        self.status = 'Falha ao reproduzir uma faixa'
                if played_in_session and not self.returning:
                    self.history.append(track)
                self.current = None
                self.started_at = None
                self.paused_at = None
                self._sync_cache()
        finally:
            if self.cache is cache:
                self.cache = None
            try:
                if cache is not None:
                    closing = asyncio.create_task(cache.close())
                    try:
                        await asyncio.shield(closing)
                    except asyncio.CancelledError:
                        try:
                            await closing
                        except Exception as error:
                            log_failure(logger, 'Falha ao limpar arquivos de áudio', error)
                        raise
            except Exception as error:
                log_failure(logger, 'Falha ao limpar arquivos de áudio', error)
            finally:
                if self.task is owner:
                    self.task = None
                    self.current = None
                    self.started_at = None
                    self.paused_at = None
                    self.idle_since = time.monotonic()
                    if self.status in ('Reproduzindo', 'Faixa encerrada', 'Faixa pulada'):
                        self.status = 'Fila encerrada'
                    if not owner.cancelling() and self.queue and voice.is_connected():
                        self.play_next(voice)

    async def _record_history(self, track):
        # Mantém o banco independente do histórico usado por /previous.
        if self.database is None or self.guild_id is None or not track.url:
            return
        try:
            await asyncio.to_thread(
                self.database.record_play,
                self.guild_id, track.title, track.url
            )
        except Exception as error:
            log_failure(logger, 'Falha ao salvar histórico musical', error)

    def pause(self, voice):
        if not voice.is_playing():
            return False
        voice.pause()
        self.paused_at = time.monotonic()
        self.status = 'Pausado'
        return True

    def resume(self, voice):
        if not voice.is_paused():
            return False
        voice.resume()
        self._playback_resumed_at = time.monotonic()
        if self.paused_at is not None and self.started_at is not None:
            self.started_at += self._playback_resumed_at - self.paused_at
        self.paused_at = None
        self.status = 'Reproduzindo'
        return True

    def skip(self, voice):
        if self.task is None:
            return False
        self.skipping = True
        if voice.is_playing() or voice.is_paused():
            voice.stop()
        elif self.current is None:
            if self.queue:
                self.queue.popleft()
            self._sync_cache()
        elif self.started_at is None:
            self._sync_cache()
        return True

    def reset_voice(self, voice=None):
        """Encerra a sessão de reprodução sem esvaziar a fila."""
        task, self.task = (self.task, None)
        self.cache = None
        if voice is not None:
            voice.stop()
        if task is not None:
            self.retired.add(task)
            task.add_done_callback(self.retired.discard)
            task.cancel()
        self.current = None
        self.started_at = None
        self.paused_at = None
        self.idle_since = time.monotonic()

    def stop(self, voice=None):
        self.queue.clear()
        self.reset_voice(voice)
        self.status = 'A festa acabou!'

    def _sync_cache(self):
        if self.cache is not None:
            tracks = list(islice(self.queue, PREFETCH_COUNT))
            if self.current is not None and (not (self.skipping and self.started_at is None)):
                tracks.insert(0, self.current)
            self.cache.update(tracks)

    def add(self, track):
        self.queue.append(track)
        if self.shuffle:
            self._shuffle_queue()
        self.idle_since = None
        self._sync_cache()

    def _shuffle_queue(self):
        tracks = list(self.queue)
        random.shuffle(tracks)
        self.queue = deque(tracks)
        self._sync_cache()

    def toggle_shuffle(self):
        self.shuffle = not self.shuffle
        if self.shuffle:
            self._shuffle_queue()
        return self.shuffle

    def previous(self, voice):
        if (
            not self.history or self.current is None or self.skipping
            or len(self.queue) + 2 > MAX_QUEUE
            or not (voice.is_playing() or voice.is_paused())
        ):
            return False
        previous_track = self.history.pop()
        self.queue.appendleft(self.current)
        self.queue.appendleft(previous_track)
        self.returning = True
        self.skipping = True
        self._sync_cache()
        voice.stop()
        return True

    def remove_track(self, position):
        if not 1 <= position <= len(self.queue):
            raise ValueError('Posição inválida.')
        return self._remove_at(position)

    def _remove_at(self, position):
        track = self.queue[position - 1]
        del self.queue[position - 1]
        self._sync_cache()
        return track

    def move_track(self, origin, destination):
        size = len(self.queue)
        if not 1 <= origin <= size:
            raise ValueError('Origem inválida.')
        if not 1 <= destination <= size:
            raise ValueError('Destino inválido.')
        track = self.queue[origin - 1]
        del self.queue[origin - 1]
        self.queue.insert(destination - 1, track)
        self._sync_cache()
        return track

    def clear_queue(self):
        quantity = len(self.queue)
        self.queue.clear()
        self._sync_cache()
        return quantity

    def set_volume(self, voice, value):
        self.volume = max(0, min(100, value)) / 100
        if isinstance(voice.source, discord.PCMVolumeTransformer):
            voice.source.volume = self.volume
