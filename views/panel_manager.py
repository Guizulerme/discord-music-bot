import asyncio
import logging
import time

import discord

from config import PANEL_RETRY_SECONDS
from views.embeds import panel_embed
from views.music_panel import MusicView
from utils.logging_setup import log_failure

logger = logging.getLogger('music_bot.panel')


class PanelManager:
    def __init__(self, cog, *, clock=time.monotonic):
        self.cog = cog
        self.clock = clock
        self.panels = {}
        self.panel_locks = {}
        self.rendered = {}
        self.retry_at = {}

    def close(self):
        for _, view in self.panels.values():
            view.stop()
        self.panels.clear()
        self.rendered.clear()
        self.retry_at.clear()

    def panel_lock(self, guild_id):
        return self.panel_locks.setdefault(guild_id, asyncio.Lock())

    def _saved(self, guild_id):
        return self.cog.settings_cache.get(str(guild_id), {})

    async def _remove_panel(self, guild_id):
        self.rendered.pop(guild_id, None)
        self.retry_at.pop(guild_id, None)
        old = self.panels.pop(guild_id, None)
        if old:
            await self._retire(old)

    async def _retire(self, panel):
        message, view = panel
        view.stop()
        try:
            await message.edit(view=None)
        except discord.HTTPException:
            pass

    async def _publish_permanent(self, guild_id, channel):
        """Só troca o painel ativo depois que o novo ID estiver salvo."""
        view = MusicView(self.cog, guild_id)
        embed = panel_embed(self.cog.get_player(guild_id), permanent=True)
        rendered = (embed.to_dict(), view.to_components())
        message = None
        try:
            message = await channel.send(
                embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none()
            )
            await asyncio.to_thread(self.cog.database.save_music_panel,
                                    guild_id, channel.id, message.id)
        except Exception as error:
            view.stop()
            if message is not None:
                try:
                    await message.delete()
                except discord.HTTPException:
                    pass
            log_failure(logger, 'Falha ao configurar painel permanente', error)
            if isinstance(error, discord.HTTPException):
                self.retry_at[guild_id] = self.clock() + PANEL_RETRY_SECONDS
            return None
        self.cog.settings_cache.setdefault(str(guild_id), {}).update(
            music_channel_id=str(channel.id), panel_message_id=str(message.id)
        )
        old = self.panels.get(guild_id)
        self.panels[guild_id] = (message, view)
        self.rendered[guild_id] = rendered
        self.retry_at.pop(guild_id, None)
        if old:
            await self._retire(old)
        logger.info('Painel musical permanente publicado.')
        return message

    async def _restore(self, guild_id, channel):
        """Reutiliza o ID persistido; apenas NotFound autoriza recriação."""
        saved_id = self._saved(guild_id).get('panel_message_id')
        if saved_id:
            try:
                message = await channel.fetch_message(int(saved_id))
            except discord.NotFound:
                return await self._publish_permanent(guild_id, channel)
            except discord.HTTPException as error:
                self.retry_at[guild_id] = self.clock() + PANEL_RETRY_SECONDS
                log_failure(logger, 'Falha ao recuperar painel', error)
                return None
            if message.author.id != self.cog.bot.user.id:
                logger.warning('ID persistido não pertence ao bot.')
                return None
            view = MusicView(self.cog, guild_id)
            embed = panel_embed(self.cog.get_player(guild_id), permanent=True)
            rendered = (embed.to_dict(), view.to_components())
            try:
                await message.edit(embed=embed, view=view)
            except discord.NotFound:
                view.stop()
                return await self._publish_permanent(guild_id, channel)
            except discord.HTTPException as error:
                view.stop()
                self.retry_at[guild_id] = self.clock() + PANEL_RETRY_SECONDS
                log_failure(logger, 'Falha ao restaurar painel', error)
                return None
            # IDs fixos e timeout=None permitem registrar os callbacks novamente.
            self.cog.bot.add_view(view, message_id=message.id)
            self.panels[guild_id] = (message, view)
            self.rendered[guild_id] = rendered
            self.retry_at.pop(guild_id, None)
            logger.info('Painel musical recuperado.')
            return message
        return await self._publish_permanent(guild_id, channel)

    async def _refresh_permanent(self, guild_id, channel):
        if self.retry_at.get(guild_id, 0) > self.clock():
            return None
        panel = self.panels.get(guild_id)
        if panel is None:
            return await self._restore(guild_id, channel)
        message, view = panel
        if message.channel.id != channel.id:
            # A configuração persistida é a autoridade.
            await self._remove_panel(guild_id)
            return await self._restore(guild_id, channel)
        view.update_buttons()
        embed = panel_embed(self.cog.get_player(guild_id), permanent=True)
        rendered = (embed.to_dict(), view.to_components())
        if rendered == self.rendered.get(guild_id):
            self.retry_at.pop(guild_id, None)
            return message
        try:
            await message.edit(embed=embed, view=view)
            self.rendered[guild_id] = rendered
            self.retry_at.pop(guild_id, None)
            return message
        except discord.NotFound:
            self.panels.pop(guild_id, None)
            self.rendered.pop(guild_id, None)
            view.stop()
            return await self._publish_permanent(guild_id, channel)
        except discord.HTTPException as error:
            self.retry_at[guild_id] = self.clock() + PANEL_RETRY_SECONDS
            log_failure(logger, 'Falha ao atualizar painel permanente', error)
            return None

    async def panel_messages_deleted(self, guild_id, channel_id, message_ids):
        if guild_id is None or self.cog.music_channel_id(guild_id) != channel_id:
            return
        async with self.panel_lock(guild_id):
            panel = self.panels.get(guild_id)
            if panel is None or self.cog.music_channel_id(guild_id) != channel_id:
                return
            message, view = panel
            if message.channel.id != channel_id or message.id not in message_ids:
                return
            self.panels.pop(guild_id)
            self.rendered.pop(guild_id, None)
            self.retry_at.pop(guild_id, None)
            view.stop()
            await self._publish_permanent(guild_id, message.channel)

    async def configure_channel(self, guild_id, channel):
        async with self.panel_lock(guild_id):
            if self.cog.music_channel_id(guild_id) == channel.id:
                return await self._refresh_permanent(guild_id, channel)
            return await self._publish_permanent(guild_id, channel)

    async def refresh_panel(self, guild_id):
        async with self.panel_lock(guild_id):
            channel_id = self.cog.music_channel_id(guild_id)
            if channel_id is not None:
                guild = self.cog.bot.get_guild(guild_id)
                channel = guild.get_channel(channel_id) if guild else None
                if not isinstance(channel, discord.TextChannel):
                    return False
                return await self._refresh_permanent(guild_id, channel) is not None

            panel = self.panels.get(guild_id)
            if not panel:
                return False
            message, view = panel
            guild = self.cog.bot.get_guild(guild_id)
            voice = guild.voice_client if guild else None
            if not voice or not voice.is_connected():
                await self._remove_panel(guild_id)
                return False
            view.update_buttons()
            try:
                await message.edit(embed=panel_embed(self.cog.get_player(guild_id)), view=view)
                return True
            except discord.HTTPException:
                self.panels.pop(guild_id, None)
                view.stop()
                return False

    async def show_panel(self, interaction):
        guild_id = interaction.guild_id
        async with self.panel_lock(guild_id):
            channel_id = self.cog.music_channel_id(guild_id)
            if channel_id is not None:
                channel = interaction.guild.get_channel(channel_id)
                message = (await self._refresh_permanent(guild_id, channel)
                           if isinstance(channel, discord.TextChannel) else None)
                if message is None:
                    await interaction.followup.send('Não consegui abrir o painel configurado. Confira as permissões ou use /setup.', ephemeral=True)
                    return False
                await interaction.followup.send(f'[Abrir painel musical]({message.jump_url})', ephemeral=True)
                return True

            await self._remove_panel(guild_id)
            view = MusicView(self.cog, guild_id)
            try:
                message = await interaction.channel.send(
                    embed=panel_embed(self.cog.get_player(guild_id)), view=view,
                    allowed_mentions=discord.AllowedMentions.none()
                )
            except discord.HTTPException as error:
                view.stop()
                log_failure(logger, 'Falha ao publicar painel', error)
                await interaction.followup.send('Não consegui publicar o painel neste canal.', ephemeral=True)
                return False
            self.panels[guild_id] = (message, view)
            return True
