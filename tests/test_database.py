import tempfile
import unittest
from pathlib import Path

from services.database import Database


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'data' / 'test.db'
        self.db = Database(self.path)
        self.db.initialize()

    def test_initialize_twice(self):
        self.db.record_play(1, 'Faixa A', 'https://example.org/a')
        self.db.initialize()
        self.assertEqual(len(self.db.get_history(1)), 1)

    def test_default_path_keeps_legacy_database(self):
        project = Path(__file__).resolve().parents[1]
        self.assertEqual(Database().path, project / 'data' / 'dj_cativeiro.db')

    def test_persistence(self):
        self.db.record_play(1, 'Faixa A', 'https://example.org/a')
        reopened = Database(self.path)
        self.assertEqual(reopened.get_history(1)[0]['title'], 'Faixa A')

    def test_guild_isolation(self):
        self.db.record_play(1, 'Faixa A', 'https://example.org/a')
        self.db.record_play(2, 'Faixa B', 'https://example.org/b')
        self.assertEqual([r['title'] for r in self.db.get_history(1)], ['Faixa A'])
        self.assertEqual(self.db.get_history(3), [])

    def test_order_and_limit(self):
        for title in ('A', 'B', 'C'):
            self.db.record_play(1, title, 'https://example.org/a')
        self.assertEqual([r['title'] for r in self.db.get_history(1, 2)], ['C', 'B'])
        with self.assertRaises(ValueError):
            self.db.get_history(1, -1)

    def test_parameterized_insert(self):
        title = "DJ's track'); DROP TABLE playback_history; --"
        self.db.record_play(1, title, 'https://example.org/a')
        self.db.record_play(1, 'Outra faixa', 'https://example.org/b')
        self.assertEqual(self.db.get_history(1)[1]['title'], title)


if __name__ == '__main__':
    unittest.main()
