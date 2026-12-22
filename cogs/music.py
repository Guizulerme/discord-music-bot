
import asyncio
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import (
    IDLE_SECONDS, MAX_QUEUE, MAX_PLAYLIST, PANEL_REFRESH_SECONDS,
    PLAY_COOLDOWN, PLAYLIST_COOLDOWN, MAX_TRACK_DURATION, SEARCH_TIMEOUT,
    HISTORY_LIMIT, MUSIC_SHUTDOWN_TIMEOUT, VOICE_RECONNECT_GRACE_SECONDS
)
from services.database import Database
from services.player import MusicPlayer
from services.playlists import is_playlist_link, playlist_url, extract_playlist
from services.sources import extract_audio
from services.rate_limiter import RequestLimiter, RateLimitError, allowed_duration
from views.embeds import queue_embed, persistent_history_embed
from views.panel_manager import PanelManager
from utils.logging_setup import log_failure

logger = logging.getLogger('music_bot.music')


class Music(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self.players = {}
        self.database = Database()
        self.settings_cache = {}
        self.request_limiter = RequestLimiter()
        self.panel_manager = PanelManager(self)
        self.closing = False

    async def cog_load(self):
        await asyncio.to_thread(self.database.initialize)
        self.settings_cache = await asyncio.to_thread(self.database.load_settings)
        logger.info('Banco SQLite inicializado.')
        self.maintenance.start()

    async def cog_unload(self):
        self.closing = True
        maintenance_task = self.maintenance.get_task()
        self.maintenance.cancel()
        pending = {maintenance_task} if maintenance_task is not None else set()

        for guild_id, player in self.players.items():
            guild = self.bot.get_guild(guild_id)
            player.stop(guild.voice_client if guild else None)
            pending.update(player.retired)

        self.panel_manager.close()
        if pending:
            done, unfinished = await asyncio.wait(pending, timeout=MUSIC_SHUTDOWN_TIMEOUT)
            for task in done:
                if not task.cancelled() and (error := task.exception()) is not None:
                    log_failure(logger, 'Falha no encerramento da música', error)
            if unfinished:
                logger.warning('Encerramento da música excedeu o prazo (%d tarefas).', len(unfinished))

    def get_player(self, guild_id):
        if guild_id not in self.players:
            player = MusicPlayer(database=self.database, guild_id=guild_id)
            saved = self.settings_cache.get(str(guild_id), {})
            player.volume = saved.get('volume', round(player.volume * 100)) / 100
            player.loop = bool(saved.get('loop', False))
            player.shuffle = bool(saved.get('shuffle', False))
            player.idle_seconds = saved.get('idle_seconds', IDLE_SECONDS)
            self.players[guild_id] = player

        return self.players[guild_id]

    async def save_setting(self, guild_id, field, value):
        try:
            await asyncio.to_thread(
                self.database.save_setting, guild_id, field, value
            )
        except Exception as error:
            log_failure(logger, 'Falha ao salvar configuração', error)
            return False
        self.settings_cache.setdefault(str(guild_id), {})[field] = value
        return True

    async def get_voice(self, interaction):
        voice = interaction.guild.voice_client if interaction.guild else None
        user_voice = getattr(interaction.user, 'voice', None)

        error = None

        if not voice or not voice.is_connected():
            error = 'Nem estou na call, cidadão!'

        elif not user_voice or user_voice.channel != voice.channel:
            error = 'Entra na minha call primeiro!'

        if error:

            if interaction.response.is_done():
                await interaction.followup.send(error, ephemeral=True)

            else:
                await interaction.response.send_message(error, ephemeral=True)

            return None

        return voice

    @tasks.loop(seconds=PANEL_REFRESH_SECONDS)
    async def maintenance(self):

        for guild in self.bot.guilds:
            if self.music_channel_id(guild.id) is not None:
                self.get_player(guild.id)

        for guild_id, player in list(self.players.items()):

            try:
                guild = self.bot.get_guild(guild_id)
                async with player.lock:
                    voice = guild.voice_client if guild else None

                    if not voice or not voice.is_connected():

                        if player.task or player.queue:
                            player.stop(voice)

                        player.empty_since = player.idle_since = None

                    else:

                        now = time.monotonic()

                        humans = any(
                            not member.bot
                            for member in voice.channel.members
                        )

                        if humans:
                            player.empty_since = None

                        elif player.empty_since is None:
                            player.empty_since = now

                        if player.task is None or voice.is_paused():

                            if player.idle_since is None:
                                player.idle_since = now

                        else:
                            player.idle_since = None

                        idle = (
                            player.idle_since is not None
                            and now - player.idle_since >= player.idle_seconds
                        )

                        empty = (
                            player.empty_since is not None
                            and now - player.empty_since >= player.idle_seconds
                        )

                        if idle or empty:
                            logger.info('Desconectando por inatividade ou canal vazio.')
                            player.stop(voice)
                            await voice.disconnect()

                await self.panel_manager.refresh_panel(guild_id)

            except Exception as error:
                log_failure(logger, 'Falha na manutenção do servidor', error)

    @maintenance.before_loop
    async def before_maintenance(self):
        await self.bot.wait_until_ready()

    async def ensure_voice(self, guild, member, channel, player):
        """Reutiliza ou recupera a conexão sob o lock do player."""
        if self.closing:
            return None, 'O serviço de música está encerrando.'
        voice = guild.voice_client
        if voice is not None and voice.channel == channel and not voice.is_connected():
            try:
                async with asyncio.timeout(VOICE_RECONNECT_GRACE_SECONDS):
                    while (
                        guild.voice_client is voice
                        and voice.channel == channel
                        and not voice.is_connected()
                    ):
                        await asyncio.sleep(0.25)
            except TimeoutError:
                pass
            voice = guild.voice_client

        if self.closing:
            return None, 'O serviço de música está encerrando.'
        if getattr(member.voice, 'channel', None) != channel:
            return None, 'Tu saiu da call, criatura!'
        if voice is not None and voice.channel != channel:
            return None, 'Já estou trabalhando em outra call!'
        if voice is not None and voice.is_connected():
            return voice, None

        if voice is not None:
            try:
                await voice.disconnect(force=True)
            except (discord.DiscordException, OSError, TimeoutError) as error:
                log_failure(logger, 'Falha ao encerrar conexão de voz antiga', error)
                return None, 'Não consegui recuperar a conexão de voz.'
            if guild.voice_client is not None:
                logger.warning('A conexão de voz continuou registrada após a desconexão.')
                return None, 'Não consegui recuperar a conexão de voz.'

        if self.closing:
            return None, 'O serviço de música está encerrando.'
        if getattr(member.voice, 'channel', None) != channel:
            return None, 'Tu saiu da call, criatura!'
        if player.task is not None:
            player.reset_voice()
        try:
            voice = await channel.connect()
        except (discord.DiscordException, OSError, TimeoutError) as error:
            log_failure(logger, 'Falha na conexão de voz', error)
            return None, 'Não consegui entrar na call.'
        if self.closing:
            await voice.disconnect()
            return None, 'O serviço de música está encerrando.'
        player.idle_since = time.monotonic()
        player.empty_since = None
        return voice, None

    @app_commands.command(
        name='join',
        description='Conecta o bot ao seu canal de voz.'
    )
    @app_commands.guild_only()
    async def join(self, interaction: discord.Interaction):

        user_voice = interaction.user.voice

        if not user_voice or not user_voice.channel:

            await interaction.response.send_message(
                'Entra numa call primeiro, criatura!',
                ephemeral=True
            )

            return

        await interaction.response.defer()

        player = self.get_player(interaction.guild_id)

        async with player.lock:
            voice, error = await self.ensure_voice(
                interaction.guild, interaction.user, user_voice.channel, player,
            )
            if voice is not None:
                player.play_next(voice)

        await interaction.followup.send(
            error or 'O cativeiro musical está aberto!'
        )

    @app_commands.command(
        name='play',
        description='Adiciona uma música, playlist ou Mix do YouTube.'
    )
    @app_commands.describe(link='Link de vídeo, playlist ou Mix')
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, link: str):
        await interaction.response.defer()
        ok, text = await self.request_music(interaction.guild, interaction.user, link)
        await interaction.followup.send(text, allowed_mentions=discord.AllowedMentions.none())
        if ok and not await self.panel_manager.refresh_panel(interaction.guild_id):
            await self.panel_manager.show_panel(interaction)

    def music_channel_id(self, guild_id):
        value = self.settings_cache.get(str(guild_id), {}).get('music_channel_id')
        return int(value) if value else None

    async def request_music(self, guild, member, link, *, request_channel_id=None):
        """Fluxo compartilhado entre /play e pedidos por mensagem."""
        if self.closing:
            return False, 'O serviço de música está encerrando.'
        user_voice = getattr(member, 'voice', None)
        if not user_voice or not user_voice.channel:
            return False, 'Entra na call primeiro, desgraça!'

        link = link.strip()
        try:
            is_playlist = is_playlist_link(link)
            if is_playlist:
                link = playlist_url(link)
        except ValueError as error:
            return False, str(error)

        channel = user_voice.channel
        player = self.get_player(guild.id)
        voice = guild.voice_client
        if voice and voice.channel != channel:
            return False, 'Já estou trabalhando em outra call!'
        if len(player.queue) >= MAX_QUEUE:
            return False, 'O cativeiro atingiu sua lotação!'

        try:
            result = await self.request_limiter.search(
                guild.id, member.id,
                PLAYLIST_COOLDOWN if is_playlist else PLAY_COOLDOWN,
                extract_playlist if is_playlist else extract_audio,
                link, timeout=SEARCH_TIMEOUT
            )
            tracks = result.tracks if is_playlist else [result]
        except RateLimitError as error:
            logger.warning('Pedido recusado pelo limitador.')
            return False, str(error)
        except TimeoutError:
            logger.warning('Tempo limite da pesquisa atingido.')
            return False, 'A pesquisa demorou demais. Tente novamente mais tarde.'
        except Exception as error:
            log_failure(logger, 'Falha na pesquisa', error)
            return False, 'Deu merda! Não consegui carregar o link.'

        if not tracks:
            return False, 'Nenhuma faixa utilizável encontrada.'
        original_count = len(tracks)
        tracks = [track for track in tracks if allowed_duration(track, MAX_TRACK_DURATION)]
        rejected_duration = original_count - len(tracks)
        if rejected_duration:
            logger.info('%d faixas descartadas pela regra de duração.', rejected_duration)
        if not tracks:
            return False, f'Nenhuma faixa com duração conhecida de até {MAX_TRACK_DURATION // 60} minutos.'

        async with player.lock:
            if self.closing:
                return False, 'O serviço de música está encerrando.'
            if request_channel_id is not None and self.music_channel_id(guild.id) != request_channel_id:
                return False, 'O canal musical mudou. Envie o pedido no novo canal.'
            if not member.voice or member.voice.channel != channel:
                return False, 'Tu saiu da call, criatura!'
            available = max(0, MAX_QUEUE - len(player.queue))
            selected = tracks[:available]
            if not selected:
                return False, 'O cativeiro atingiu sua lotação!'
            voice, error = await self.ensure_voice(guild, member, channel, player)
            if voice is None:
                return False, error
            if not member.voice or member.voice.channel != channel:
                return False, 'Tu saiu da call, criatura!'
            if request_channel_id is not None and self.music_channel_id(guild.id) != request_channel_id:
                return False, 'O canal musical mudou. Envie o pedido no novo canal.'
            for track in selected:
                player.add(track)
            started = player.play_next(voice)
            logger.info('Pedido aceito: tipo=%s, adicionadas=%d, fila=%d',
                        'playlist' if is_playlist else 'faixa', len(selected), len(player.queue))

        if is_playlist:
            title = discord.utils.escape_markdown(result.title[:150])
            text = (
                f'**{title}**: {len(selected)} detentos musicais adicionados.\n'
                f'{result.skipped} entradas descartadas; '
                f'{rejected_duration} fora da regra de duração; '
                f'{len(tracks) - len(selected)} sem espaço na fila.\n'
                f'Foram consultadas até {MAX_PLAYLIST} entradas da playlist.'
            )
        else:
            title = discord.utils.escape_markdown(selected[0].title[:200])
            text = f'Carregando: **{title}**' if started else f'**{title}** adicionada à fila.'
        return True, text

    @app_commands.command(name='setup', description='Configura o canal musical e seu painel permanente.')
    @app_commands.describe(canal='Canal de texto para receber pedidos musicais')
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def setup_channel(self, interaction: discord.Interaction, canal: discord.TextChannel):
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message('Só quem gerencia o servidor pode configurar o canal.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        permissions = canal.permissions_for(interaction.guild.me)
        if not all((permissions.view_channel, permissions.send_messages,
                    permissions.embed_links, permissions.read_message_history)):
            await interaction.followup.send('Preciso ver o canal, enviar mensagens, incorporar links e ler o histórico.', ephemeral=True)
            return
        message = await self.panel_manager.configure_channel(interaction.guild_id, canal)
        if message is None:
            await interaction.followup.send('Não consegui configurar o painel. Confira os logs e permissões.', ephemeral=True)
            return
        await interaction.followup.send(f'Canal musical configurado: {canal.mention} | [Abrir painel]({message.jump_url})', ephemeral=True)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        if not self.closing:
            await self.panel_manager.panel_messages_deleted(
                payload.guild_id, payload.channel_id, {payload.message_id},
            )

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload):
        if not self.closing:
            await self.panel_manager.panel_messages_deleted(
                payload.guild_id, payload.channel_id, payload.message_ids,
            )

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.guild is None or message.author.bot or message.webhook_id is not None:
            return
        if self.music_channel_id(message.guild.id) != message.channel.id:
            return
        link = message.content.strip()
        if link.startswith('<') and link.endswith('>'):
            link = link[1:-1]
        if not link.startswith(('https://', 'http://')) or any(c.isspace() for c in link):
            return
        try:
            ok, text = await self.request_music(message.guild, message.author, link,
                                                request_channel_id=message.channel.id)
            await message.reply(text, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
            if ok:
                await self.panel_manager.refresh_panel(message.guild.id)
        except Exception as error:
            log_failure(logger, 'Falha no pedido por mensagem', error)

    async def send_persistent_history(self, interaction):
        try:
            rows = await asyncio.to_thread(
                self.database.get_history, interaction.guild_id, HISTORY_LIMIT
            )
        except Exception as error:
            log_failure(logger, 'Falha ao consultar histórico musical', error)
            await interaction.followup.send(
                'Não consegui consultar o histórico agora.', ephemeral=True
            )
            return

        await interaction.followup.send(
            embed=persistent_history_embed(rows),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none()
        )

    async def control(self, interaction, action, value=None):

        voice = await self.get_voice(interaction)

        if voice is None:
            return

        await interaction.response.defer(
            ephemeral=True,
            thinking=True
        )

        if action == 'history':
            if await self.get_voice(interaction) is not None:
                await self.send_persistent_history(interaction)
            return

        player = self.get_player(interaction.guild_id)

        async with player.lock:

            if (
                not voice.is_connected()
                or not interaction.user.voice
                or interaction.user.voice.channel != voice.channel
            ):

                await interaction.followup.send(
                    'A call mudou. Tente novamente.',
                    ephemeral=True
                )

                return

            if action == 'queue':

                await interaction.followup.send(
                    embed=queue_embed(player),
                    ephemeral=True
                )

                return

            if action == 'toggle':
                action = 'resume' if voice.is_paused() else 'pause'

            if action == 'pause':

                text = (
                    'Intervalo para os desgraçados.'
                    if player.pause(voice)
                    else 'Não tem música tocando!'
                )

            elif action == 'resume':

                text = (
                    'Acabou a liberdade condicional.'
                    if player.resume(voice)
                    else 'Não tem música pausada!'
                )

                if voice.is_playing():
                    player.idle_since = None

            elif action == 'skip':

                text = (
                    'Censura musical detectada.'
                    if player.skip(voice)
                    else 'Nada para pular!'
                )

            elif action == 'previous':

                text = (
                    'Reincidência musical detectada.'
                    if player.previous(voice)
                    else 'Não é possível voltar agora!'
                )

            elif action == 'loop':

                if not await self.save_setting(interaction.guild_id, 'loop', not player.loop):
                    await interaction.followup.send('Não consegui salvar o loop.', ephemeral=True)
                    return
                player.loop = not player.loop

                text = f'Loop {"ligado" if player.loop else "desligado"}.'

            elif action == 'shuffle':

                if not await self.save_setting(interaction.guild_id, 'shuffle', not player.shuffle):
                    await interaction.followup.send('Não consegui salvar o shuffle.', ephemeral=True)
                    return
                text = (
                    f'Shuffle '
                    f'{"ligado" if player.toggle_shuffle() else "desligado"}.'
                )

            elif action == 'volume':

                if not await self.save_setting(interaction.guild_id, 'volume', value):
                    await interaction.followup.send('Não consegui salvar o volume.', ephemeral=True)
                    return
                player.set_volume(voice, value)

                text = (
                    f'Sofrimento auditivo: '
                    f'{round(player.volume * 100)}%.'
                )

            elif action == 'stop':

                player.stop(voice)
                logger.info('Reprodução encerrada por comando.')

                text = 'A festa acabou, seus felas da puta!'

            elif action == 'leave':

                player.stop(voice)

                await voice.disconnect()
                logger.info('Conexão de voz encerrada por comando.')

                text = 'Cativeiro encerrado. Vão com Deus.'

            else:

                text = 'Comando desconhecido.'

        await interaction.followup.send(
            text,
            ephemeral=True
        )

        await self.panel_manager.refresh_panel(interaction.guild_id)

    @app_commands.command(
        name='pause',
        description='Pausa a música.'
    )
    @app_commands.guild_only()
    async def pause(self, interaction: discord.Interaction):
        await self.control(interaction, 'pause')

    @app_commands.command(
        name='resume',
        description='Continua a música.'
    )
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction):
        await self.control(interaction, 'resume')

    @app_commands.command(
        name='skip',
        description='Pula para a próxima música.'
    )
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction):
        await self.control(interaction, 'skip')

    @app_commands.command(
        name='loop',
        description='Liga ou desliga a repetição da faixa atual.'
    )
    @app_commands.guild_only()
    async def loop(self, interaction: discord.Interaction):
        await self.control(interaction, 'loop')

    @app_commands.command(
        name='shuffle',
        description='Liga ou desliga o embaralhamento da fila.'
    )
    @app_commands.guild_only()
    async def shuffle(self, interaction: discord.Interaction):
        await self.control(interaction, 'shuffle')

    @app_commands.command(
        name='queue',
        description='Mostra a fila de músicas por página.'
    )
    @app_commands.describe(pagina='Número da página (20 músicas por página)')
    @app_commands.guild_only()
    async def queue(self, interaction: discord.Interaction, pagina: int = 1):
        await interaction.response.send_message(
            embed=queue_embed(self.get_player(interaction.guild_id), pagina)
        )

    @app_commands.command(
        name='volume',
        description='Ajusta o sofrimento auditivo.'
    )
    @app_commands.guild_only()
    async def volume(
        self,
        interaction: discord.Interaction,
        nivel: app_commands.Range[int, 0, 100]
    ):
        await self.control(interaction, 'volume', nivel)

    @app_commands.command(
        name='remove',
        description='Expulsa uma música da fila.'
    )
    @app_commands.guild_only()
    async def remove(
        self,
        interaction: discord.Interaction,
        posicao: int
    ):
        await self.edit_queue(interaction, 'remove', posicao)

    @app_commands.command(
        name='move',
        description='Muda uma música de posição na fila.'
    )
    @app_commands.guild_only()
    async def move(
        self,
        interaction: discord.Interaction,
        origem: int,
        destino: int
    ):
        await self.edit_queue(
            interaction,
            'move',
            origem,
            destino
        )

    @app_commands.command(
        name='clearqueue',
        description='Limpa a fila sem parar a música atual.'
    )
    @app_commands.guild_only()
    async def clearqueue(self, interaction: discord.Interaction):
        await self.edit_queue(interaction, 'clear')

    async def edit_queue(
        self,
        interaction,
        action,
        origin=None,
        destination=None
    ):

        voice = await self.get_voice(interaction)

        if voice is None:
            return

        await interaction.response.defer(ephemeral=True)

        player = self.get_player(interaction.guild_id)

        async with player.lock:

            if (
                not voice.is_connected()
                or not interaction.user.voice
                or interaction.user.voice.channel != voice.channel
            ):

                message = 'A call mudou. Tente novamente.'

            else:

                try:

                    if action == 'remove':

                        track = player.remove_track(origin)

                        message = (
                            f'**{track.title[:200]}** '
                            'foi expulsa do cativeiro.'
                        )

                    elif action == 'move':

                        track = player.move_track(
                            origin,
                            destination
                        )

                        message = (
                            f'**{track.title[:200]}** '
                            f'movida para a posição {destination}.'
                        )

                    else:

                        quantity = player.clear_queue()

                        message = (
                            f'{quantity} detentos musicais '
                            'foram libertados.'
                        )

                except ValueError as error:
                    message = str(error)

        await interaction.followup.send(
            message,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none()
        )

        await self.panel_manager.refresh_panel(interaction.guild_id)

    @app_commands.command(
        name='history',
        description='Mostra o histórico musical.'
    )
    @app_commands.guild_only()
    async def history(self, interaction: discord.Interaction):

        await interaction.response.defer(ephemeral=True)
        await self.send_persistent_history(interaction)

    @app_commands.command(name='settings', description='Mostra as configurações do servidor.')
    @app_commands.describe(inatividade='Tempo em minutos (somente quem gerencia o servidor)')
    @app_commands.guild_only()
    async def settings(
        self, interaction: discord.Interaction,
        inatividade: app_commands.Range[int, 1, 60] = None
    ):
        if inatividade is not None and not interaction.permissions.manage_guild:
            await interaction.response.send_message(
                'Só quem gerencia o servidor pode alterar esse limite.', ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        player = self.get_player(interaction.guild_id)
        async with player.lock:
            if inatividade is not None:
                seconds = inatividade * 60
                if not await self.save_setting(interaction.guild_id, 'idle_seconds', seconds):
                    await interaction.followup.send('Não consegui salvar o limite.', ephemeral=True)
                    return
                player.idle_seconds = seconds
            text = (
                f'Volume: {round(player.volume * 100)}%\n'
                f'Loop: {"ligado" if player.loop else "desligado"}\n'
                f'Shuffle: {"ligado" if player.shuffle else "desligado"}\n'
                f'Inatividade: {player.idle_seconds // 60} min'
            )
        await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(name='stats', description='Mostra as estatísticas musicais do servidor.')
    @app_commands.guild_only()
    async def stats(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            stats = await asyncio.to_thread(self.database.get_stats, interaction.guild_id)
        except Exception as error:
            log_failure(logger, 'Falha ao consultar estatísticas', error)
            await interaction.followup.send('Não consegui consultar as estatísticas.', ephemeral=True)
            return
        embed = discord.Embed(title='Estatísticas do cativeiro', color=discord.Color.red())
        embed.add_field(name='Registros de reprodução', value=str(stats['total']))
        embed.add_field(name='Faixas diferentes (por link)', value=str(stats['unique_tracks']))
        lines = []
        for i, row in enumerate(stats['top'], 1):
            title = discord.utils.escape_markdown(' '.join(row['title'].split())[:70])
            lines.append(f"{i}. {title or 'Sem título'} | {row['plays']}x")
        embed.add_field(name='Top 5', value='\n'.join(lines) or 'Nenhum registro ainda.', inline=False)
        embed.set_footer(text='Contabiliza os registros do histórico persistente.')
        await interaction.followup.send(
            embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    @app_commands.command(
        name='previous',
        description='Volta para a música anterior.'
    )
    @app_commands.guild_only()
    async def previous(self, interaction: discord.Interaction):
        await self.control(interaction, 'previous')

    @app_commands.command(
        name='nowplaying',
        description='Abre o painel musical.'
    )
    @app_commands.guild_only()
    async def nowplaying(self, interaction: discord.Interaction):

        permanent = self.music_channel_id(interaction.guild_id) is not None
        if not permanent and await self.get_voice(interaction) is None:
            return

        await interaction.response.defer(ephemeral=True)

        if await self.panel_manager.show_panel(interaction) and not permanent:

            await interaction.followup.send(
                'Painel aberto!',
                ephemeral=True
            )

    @app_commands.command(
        name='stop',
        description='Para a música e limpa a fila.'
    )
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction):
        await self.control(interaction, 'stop')

    @app_commands.command(
        name='leave',
        description='Desconecta o bot do canal de voz.'
    )
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction):
        await self.control(interaction, 'leave')


async def setup(bot):
    await bot.add_cog(Music(bot))
