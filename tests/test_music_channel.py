import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from cogs.music import Music
from config import PANEL_RETRY_SECONDS
from services.database import Database
from services.models import Track
from services.player import MusicPlayer
from views.panel_manager import PanelManager


class MusicChannelDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'test.db'
        self.db = Database(self.path)

    def test_migration_preserves_history_and_settings(self):
        # Simula o esquema anterior à v0.11.
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('''CREATE TABLE guild_settings (
                guild_id TEXT PRIMARY KEY NOT NULL,
                volume INTEGER NOT NULL DEFAULT 50,
                shuffle INTEGER NOT NULL DEFAULT 0,
                loop INTEGER NOT NULL DEFAULT 0,
                idle_seconds INTEGER NOT NULL DEFAULT 300,
                music_channel_id TEXT)''')
            conn.execute("INSERT INTO guild_settings (guild_id, volume) VALUES ('1', 35)")
            conn.execute("""CREATE TABLE playback_history (
                id INTEGER PRIMARY KEY, guild_id TEXT NOT NULL, title TEXT NOT NULL,
                url TEXT NOT NULL, played_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            conn.execute("INSERT INTO playback_history (guild_id, title, url) VALUES ('1', 'Faixa', 'https://example.com')")
        self.db.initialize()
        self.db.initialize()
        settings = self.db.load_settings()['1']
        self.assertEqual(settings['volume'], 35)
        self.assertIsNone(settings['panel_message_id'])
        self.assertEqual(self.db.get_history(1)[0]['title'], 'Faixa')

    def test_save_pair_and_reopen(self):
        self.db.initialize()
        self.db.save_setting(1, 'volume', 35)
        self.db.save_music_panel(1, 10, 20)
        saved = Database(self.path).load_settings()['1']
        self.assertEqual((saved['music_channel_id'], saved['panel_message_id']), ('10', '20'))
        self.assertEqual(saved['volume'], 35)

    def test_servers_are_isolated(self):
        self.db.initialize()
        self.db.save_music_panel(1, 10, 20)
        self.db.save_music_panel(2, 30, 40)
        self.db.save_music_panel(1, 11, 21)
        saved = self.db.load_settings()
        self.assertEqual(saved['1']['panel_message_id'], '21')
        self.assertEqual(saved['2']['panel_message_id'], '40')

    def test_invalid_pair_does_not_overwrite(self):
        self.db.initialize()
        self.db.save_music_panel(1, 10, 20)
        with self.assertRaises(ValueError):
            self.db.save_music_panel(1, 30, 0)
        self.assertEqual(self.db.load_settings()['1']['music_channel_id'], '10')

    def test_legacy_channel_change_clears_old_panel_id(self):
        self.db.initialize()
        self.db.save_music_panel(1, 10, 20)
        self.db.save_setting(1, 'music_channel_id', 30)
        self.assertIsNone(self.db.load_settings()['1']['panel_message_id'])


class PanelManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.channel = Mock(spec=discord.TextChannel)
        self.channel.id = 10
        self.message = SimpleNamespace(id=20, channel=self.channel,
                                       author=SimpleNamespace(id=999),
                                       edit=AsyncMock(), delete=AsyncMock())
        self.channel.send = AsyncMock(return_value=self.message)
        self.channel.fetch_message = AsyncMock(return_value=self.message)
        self.cog = Mock()
        self.cog.closing = False
        self.player = MusicPlayer()
        self.cog.get_player.return_value = self.player
        self.cog.settings_cache = {}
        self.cog.music_channel_id.side_effect = lambda guild_id: (
            int(self.cog.settings_cache[str(guild_id)]['music_channel_id'])
            if str(guild_id) in self.cog.settings_cache else None
        )
        self.cog.bot.user.id = 999
        self.cog.bot.get_guild.return_value.get_channel.return_value = self.channel
        self.cog.bot.get_guild.return_value.voice_client = None
        self.clock = Mock(return_value=100)
        self.manager = PanelManager(self.cog, clock=self.clock)
        self.cog.panel_manager = self.manager
        self.addCleanup(self.manager.close)
        patcher = patch('views.panel_manager.log_failure')
        patcher.start()
        self.addCleanup(patcher.stop)

    def saved(self):
        self.cog.settings_cache['1'] = {'music_channel_id': '10', 'panel_message_id': '20'}

    async def test_setup_is_idempotent(self):
        await self.manager.configure_channel(1, self.channel)
        await self.manager.configure_channel(1, self.channel)
        self.channel.send.assert_awaited_once()
        self.message.edit.assert_not_awaited()
        self.cog.database.save_music_panel.assert_called_once_with(1, 10, 20)

    async def test_restore_without_voice_connection(self):
        self.saved()
        self.assertTrue(await self.manager.refresh_panel(1))
        self.channel.fetch_message.assert_awaited_once_with(20)
        self.channel.send.assert_not_awaited()
        self.cog.bot.add_view.assert_called_once()
        self.assertTrue(await self.manager.refresh_panel(1))
        self.assertIn(1, self.manager.panels)
        self.message.edit.assert_awaited_once()

    async def test_updates_buttons_queue_and_visible_progress(self):
        await self.manager.configure_channel(1, self.channel)
        self.player.add(Track('Faixa na fila', 'audio'))
        self.assertTrue(await self.manager.refresh_panel(1))
        embed = self.message.edit.call_args.kwargs['embed']
        self.assertEqual(next(field.value for field in embed.fields if field.name == 'Fila'), '1')

        self.player.current = Track('Faixa atual', 'audio', duration=60)
        self.player.started_at = 100
        self.player.paused_at = 104
        self.assertTrue(await self.manager.refresh_panel(1))
        self.assertEqual(self.message.edit.call_args.kwargs['view'].toggle_pause.label, 'Continuar')
        await self.manager.refresh_panel(1)
        self.assertEqual(self.message.edit.await_count, 2)

        self.player.paused_at = 110
        self.assertTrue(await self.manager.refresh_panel(1))
        self.assertEqual(self.message.edit.await_count, 3)
        embed = self.message.edit.call_args.kwargs['embed']
        progress = next(field.value for field in embed.fields if field.name == 'Progresso aproximado')
        self.assertIn('00:10 / 01:00', progress)

    async def test_restored_panel_registers_all_legacy_button_ids(self):
        self.saved()
        self.assertTrue(await self.manager.refresh_panel(1))
        registered_view = self.manager.panels[1][1]
        self.cog.bot.add_view.assert_called_once_with(registered_view, message_id=20)
        self.assertTrue(registered_view.is_persistent())
        self.assertCountEqual(
            [button.custom_id for button in registered_view.children],
            [
                'dj_cativeiro:shuffle',
                'dj_cativeiro:previous',
                'dj_cativeiro:toggle',
                'dj_cativeiro:skip',
                'dj_cativeiro:loop',
                'dj_cativeiro:queue',
                'dj_cativeiro:history',
                'dj_cativeiro:stop',
                'dj_cativeiro:leave',
            ],
        )

    async def test_deleted_panel_recreated(self):
        self.saved()
        self.channel.fetch_message.side_effect = discord.NotFound(Mock(status=404, reason='Not Found'), 'gone')
        self.assertTrue(await self.manager.refresh_panel(1))
        self.channel.send.assert_awaited_once()
        self.cog.database.save_music_panel.assert_called_once_with(1, 10, 20)

    async def test_temporary_http_error_does_not_duplicate(self):
        self.saved()
        self.channel.fetch_message.side_effect = discord.HTTPException(Mock(status=503, reason='Unavailable'), 'temporary')
        self.assertFalse(await self.manager.refresh_panel(1))
        self.assertFalse(await self.manager.refresh_panel(1))
        self.channel.fetch_message.assert_awaited_once()
        self.channel.send.assert_not_awaited()
        self.clock.return_value += PANEL_RETRY_SECONDS
        self.channel.fetch_message.side_effect = None
        self.assertTrue(await self.manager.refresh_panel(1))
        self.assertEqual(self.channel.fetch_message.await_count, 2)

    async def test_refresh_retries_failed_edit_without_marking_it_published(self):
        await self.manager.configure_channel(1, self.channel)
        self.player.loop = True
        self.message.edit.side_effect = discord.HTTPException(Mock(status=503, reason='Unavailable'), 'temporary')
        self.assertFalse(await self.manager.refresh_panel(1))
        self.assertFalse(await self.manager.refresh_panel(1))
        self.message.edit.assert_awaited_once()
        self.clock.return_value += PANEL_RETRY_SECONDS
        self.message.edit.side_effect = None
        self.assertTrue(await self.manager.refresh_panel(1))
        self.assertTrue(await self.manager.refresh_panel(1))
        self.assertEqual(self.message.edit.await_count, 2)
        self.channel.send.assert_awaited_once()

    async def test_raw_delete_recreates_unchanged_panel_without_editing_it(self):
        await self.manager.configure_channel(1, self.channel)
        replacement = SimpleNamespace(id=21, channel=self.channel, edit=AsyncMock())
        self.channel.send.return_value = replacement
        view = self.manager.panels[1][1]
        for message_id in (99, 20, 20):
            payload = SimpleNamespace(guild_id=1, channel_id=10, message_id=message_id)
            await Music.on_raw_message_delete(self.cog, payload)
        self.assertEqual(self.channel.send.await_count, 2)
        self.assertTrue(view.is_finished())
        self.message.edit.assert_not_awaited()
        self.cog.database.save_music_panel.assert_called_with(1, 10, 21)
        self.assertTrue(await self.manager.refresh_panel(1))
        replacement.edit.assert_not_awaited()

    async def test_bulk_delete_recreates_permanent_panel(self):
        await self.manager.configure_channel(1, self.channel)
        payload = SimpleNamespace(guild_id=1, channel_id=10, message_ids={19, 20})
        await Music.on_raw_bulk_message_delete(self.cog, payload)
        self.assertEqual(self.channel.send.await_count, 2)

    async def test_database_failure_removes_unsaved_message(self):
        self.cog.database.save_music_panel.side_effect = sqlite3.OperationalError('test')
        self.assertIsNone(await self.manager.configure_channel(1, self.channel))
        self.message.delete.assert_awaited_once()
        self.assertEqual(self.cog.settings_cache, {})
        self.assertNotIn(1, self.manager.panels)


if __name__ == '__main__':
    unittest.main()
