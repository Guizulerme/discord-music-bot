import asyncio
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.music import Music
from services.downloader import download_audio
from services.models import Track
from services.player import MusicPlayer
from tests.test_prefetch import eventually


class PlaybackLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_stall_releases_audio_and_advances_queue(self):
        player = MusicPlayer()
        voice = Mock()
        voice.is_connected.return_value = True
        tracks = [Track(title, 'unused', url='https://youtu.be/example') for title in ('A', 'B')]
        for track in tracks:
            player.add(track)

        source = Mock(spec=discord.AudioSource)
        source.is_opus.return_value = False
        played = []

        def play(audio, *, after):
            played.append(player.current.title)
            if player.current is tracks[1]:
                after(None)
                audio.cleanup()

        voice.play.side_effect = play
        with (
            patch('services.player.download_audio', new=AsyncMock(return_value='test.webm')),
            patch('services.player.discord.FFmpegPCMAudio', return_value=source),
            patch('services.player.PLAYBACK_STALL_TIMEOUT', 0.03),
            patch('services.player.AUDIO_CLEANUP_TIMEOUT', 0.1),
            self.assertLogs('music_bot.player', level='ERROR'),
        ):
            player.play_next(voice)
            await asyncio.wait_for(player.task, timeout=2)

        self.assertEqual(played, ['A', 'B'])
        voice.stop.assert_called_once()
        self.assertEqual(source.cleanup.call_count, 2)
        self.assertIsNone(player.task)

    async def test_pause_excludes_time_from_stall_detection(self):
        player = MusicPlayer()
        voice = Mock()
        source = Mock(spec=discord.AudioSource)
        source.is_opus.return_value = False
        callbacks = []
        voice.play.side_effect = lambda audio, after: callbacks.append((audio, after))
        with (
            patch('services.player.discord.FFmpegPCMAudio', return_value=source),
            patch('services.player.PLAYBACK_STALL_TIMEOUT', 0.04),
        ):
            task = asyncio.create_task(player._play_file(voice, 'test.webm'))
            await eventually(lambda: bool(callbacks))
            self.assertTrue(player.pause(voice))
            await asyncio.sleep(0.14)
            self.assertFalse(task.done())
            self.assertTrue(player.resume(voice))
            audio, after = callbacks[0]
            after(None)
            audio.cleanup()
            await asyncio.wait_for(task, timeout=2)
        voice.stop.assert_not_called()

    async def test_cache_close_failure_releases_player(self):
        player = MusicPlayer()
        voice = Mock()
        track = Track('A', 'unused')
        cache = Mock(get=AsyncMock(return_value='test.webm'), close=AsyncMock(side_effect=OSError))
        player.add(track)
        with (
            patch('services.player.PrefetchCache', return_value=cache),
            patch.object(player, '_play_file', new=AsyncMock(return_value=(None, 10))),
            self.assertLogs('music_bot.player', level='ERROR'),
        ):
            player.play_next(voice)
            await asyncio.wait_for(player.task, timeout=2)
            self.assertIsNone(player.task)
            self.assertIsNone(player.cache)
            player.add(track)
            self.assertTrue(player.play_next(voice))
            await asyncio.wait_for(player.task, timeout=2)

    async def test_cog_unload_waits_for_download_cleanup(self):
        cog = Music(Mock(get_guild=Mock(return_value=None)))
        player = cog.get_player(1)
        voice = Mock()
        player.add(Track('A', 'unused'))
        started = asyncio.Event()
        cleaned = asyncio.Event()
        release = asyncio.Event()

        async def download(track, directory):
            started.set()
            try:
                await asyncio.Future()
            finally:
                await release.wait()
                cleaned.set()

        with patch('services.player.download_audio', new=download):
            player.play_next(voice)
            await asyncio.wait_for(started.wait(), timeout=2)
            unloading = asyncio.create_task(cog.cog_unload())
            await eventually(lambda: cog.closing)
            self.assertFalse(unloading.done())
            release.set()
            await asyncio.wait_for(unloading, timeout=2)

        self.assertTrue(cleaned.is_set())
        self.assertFalse(player.retired)

    async def test_downloader_passes_only_allowed_environment(self):
        with TemporaryDirectory() as directory:
            file = Path(directory) / 'audio.webm'
            file.touch()
            process = Mock(returncode=0)
            process.communicate = AsyncMock(return_value=(str(file).encode(), b''))
            with (
                patch.dict(os.environ, {
                    'PATH': 'test-path', 'DISCORD_TOKEN': 'fake-for-test',
                    'OTHER_SECRET': 'another-fake',
                }, clear=True),
                patch('services.downloader.asyncio.create_subprocess_exec', return_value=process) as spawn,
            ):
                self.assertEqual(
                    await download_audio(Track('A', 'unused', url='https://youtu.be/example'), directory),
                    str(file),
                )
            self.assertEqual(spawn.call_args.kwargs['env'], {'PATH': 'test-path'})
