from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from pseverything.models import FileRecord, format_size
from pseverything.search import SearchEngine, SearchOptions
from pseverything.store import Store


class SearchStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="pse_test_")
        self.root = Path(self.tempdir.name)
        self.store = Store(self.root / "store")
        now = datetime.now().timestamp()
        self.records = [
            FileRecord(str(self.root / "alpha.txt"), "alpha.txt", str(self.root), 128, now, now, now, False, ".txt", "C:", str(self.root), 1),
            FileRecord(str(self.root / "beta.py"), "beta.py", str(self.root), 2048, now, now, now, False, ".py", "C:", str(self.root), 1),
            FileRecord(str(self.root / "big.bin"), "big.bin", str(self.root), 5 * 1024 * 1024, now, now, now, False, ".bin", "C:", str(self.root), 1),
            FileRecord(str(self.root / "docs"), "docs", str(self.root), 0, now, now, now, True, "", "C:", str(self.root), 1, child_count=0),
        ]

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_query_parser_filters_and_biggest_first(self) -> None:
        engine = SearchEngine()
        largest, _ = engine.search(self.records, "", SearchOptions(sort_mode="size_desc"))
        self.assertEqual(largest[0].name, "big.bin")
        self.assertEqual(engine.search(self.records, "ext:py", SearchOptions())[1], 1)
        self.assertEqual(engine.search(self.records, "size:>1mb", SearchOptions())[1], 1)
        self.assertEqual(engine.search(self.records, "empty:true", SearchOptions())[1], 1)
        self.assertGreaterEqual(engine.search(self.records, '"alpha" | beta !ext:bin', SearchOptions())[1], 2)

    def test_date_and_type_filters(self) -> None:
        engine = SearchEngine()
        self.assertGreaterEqual(engine.search(self.records, "dm:today", SearchOptions())[1], 1)
        self.assertEqual(engine.search(self.records, "type:code", SearchOptions())[1], 1)

    def test_store_quarantines_corrupt_json(self) -> None:
        settings = self.store.path("settings.json")
        settings.write_text("{broken", encoding="utf-8")
        reloaded = Store(self.root / "store")
        self.assertTrue(any("Ignored corrupt persistence file" in warning for warning in reloaded.warnings))
        self.assertEqual(reloaded.settings.http_port, 8876)

    def test_store_ignores_unknown_legacy_settings_keys(self) -> None:
        settings = self.store.path("settings.json")
        settings.write_text('{"theme":"dark","Version":"legacy","http_port":9000}', encoding="utf-8")
        reloaded = Store(self.root / "store")
        self.assertEqual(reloaded.settings.http_port, 9000)
        self.assertFalse(hasattr(reloaded.settings, "Version"))

    def test_store_index_round_trip_and_size_format(self) -> None:
        self.store.save_index_cache(self.records)
        loaded = self.store.load_index_cache()
        self.assertEqual(len(loaded), len(self.records))
        self.assertEqual(format_size(1024 ** 3), "1.00 GB")
        self.assertEqual(format_size(2 * 1024 ** 2), "2.00 MB")


if __name__ == "__main__":
    unittest.main()
