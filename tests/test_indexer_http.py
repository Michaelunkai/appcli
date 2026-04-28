from __future__ import annotations

import queue
import tempfile
import unittest
import urllib.request
from pathlib import Path

from pseverything.http import HTTPSearchServer
from pseverything.indexer import Indexer
from pseverything.search import SearchEngine, SearchOptions
from pseverything.selftest import free_port
from pseverything.store import Store


class IndexerHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="pse_index_")
        self.root = Path(self.tempdir.name) / "tree"
        self.root.mkdir()
        (self.root / "small.txt").write_text("small", encoding="utf-8")
        (self.root / "large.bin").write_bytes(b"x" * (2 * 1024 * 1024))
        (self.root / "docs").mkdir()
        (self.root / "docs" / "notes.md").write_text("notes", encoding="utf-8")
        self.store = Store(Path(self.tempdir.name) / "store")
        self.status = queue.Queue()
        self.indexer = Indexer(self.store, self.status, batch_size=2)

    def tearDown(self) -> None:
        self.indexer.stop()
        self.tempdir.cleanup()

    def test_indexer_reindexs_create_rename_delete_paths(self) -> None:
        self.indexer.rebuild_sync([self.root])
        engine = SearchEngine()
        results, _ = engine.search(self.indexer.snapshot(), "", SearchOptions(sort_mode="size_desc"))
        self.assertEqual(results[0].name, "large.bin")

        created = self.root / "new.txt"
        created.write_text("new file", encoding="utf-8")
        self.indexer.rebuild_sync([self.root])
        self.assertTrue(any(item.name == "new.txt" for item in self.indexer.snapshot()))

        renamed = self.root / "renamed.txt"
        created.rename(renamed)
        self.indexer.rebuild_sync([self.root])
        names = {item.name for item in self.indexer.snapshot()}
        self.assertIn("renamed.txt", names)
        self.assertNotIn("new.txt", names)

        renamed.unlink()
        self.indexer.rebuild_sync([self.root])
        self.assertFalse(any(item.name == "renamed.txt" for item in self.indexer.snapshot()))

    def test_http_server_returns_html_and_json(self) -> None:
        self.indexer.rebuild_sync([self.root])
        engine = SearchEngine()
        server = HTTPSearchServer(
            lambda query: engine.search(self.indexer.snapshot(), query, SearchOptions(limit=20))[0],
            free_port(),
        )
        server.start()
        try:
            html_body = urllib.request.urlopen(f"http://127.0.0.1:{server.port}/", timeout=5).read().decode("utf-8")
            json_body = urllib.request.urlopen(f"http://127.0.0.1:{server.port}/search?q=large", timeout=5).read().decode("utf-8")
        finally:
            server.stop()
        self.assertIn("PSEverything", html_body)
        self.assertIn("large.bin", json_body)
        self.assertIn("isDirectory", json_body)


if __name__ == "__main__":
    unittest.main()
