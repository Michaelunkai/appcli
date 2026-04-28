from __future__ import annotations

import asyncio
import socket
import tempfile
import urllib.request
from pathlib import Path

from textual.widgets import DataTable, Input

from .http import HTTPSearchServer
from .indexer import Indexer
from .models import format_size
from .search import SearchEngine, SearchOptions
from .store import Store
from .ui import PSEverythingApp


def run_self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="pseverything_") as tmp:
        tmp_path = Path(tmp)
        root = tmp_path / "tree"
        root.mkdir()
        (root / "alpha.txt").write_text("alpha\nhello world\n", encoding="utf-8")
        (root / "beta.py").write_text("print('beta')\n", encoding="utf-8")
        (root / "huge.bin").write_bytes(b"x" * (3 * 1024 * 1024))
        docs = root / "docs"
        docs.mkdir()
        (docs / "report.md").write_text("# report\n", encoding="utf-8")
        store = Store(tmp_path / "store")
        status_queue = __import__("queue").Queue()
        indexer = Indexer(store, status_queue, batch_size=2)
        search = SearchEngine()
        indexer.rebuild_sync([root])
        records = indexer.snapshot()

        checks: list[tuple[str, bool]] = []
        checks.append(("temp indexing", len(records) >= 5))
        largest, _ = search.search(records, "", SearchOptions(sort_mode="size_desc"))
        checks.append(("default biggest first", bool(largest) and largest[0].name == "huge.bin"))
        checks.append(("size filter", search.search(records, "size:>1mb")[1] == 1))
        checks.append(("date/type filters", search.search(records, "type:code | dm:today")[1] >= 1))
        checks.append(("query parser", search.search(records, '"alpha" | ext:py !ext:md')[1] >= 2))
        checks.append(("explicit size units", format_size(1024 ** 3) == "1.00 GB" and format_size(2 * 1024 ** 2) == "2.00 MB"))
        store.save_index_cache(records)
        checks.append(("persistence read/write", len(Store(tmp_path / "store").load_index_cache()) == len(records)))

        port = free_port()
        server = HTTPSearchServer(lambda q: search.search(records, q, SearchOptions(limit=50))[0], port)
        server.start()
        try:
            html_body = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
            json_body = urllib.request.urlopen(f"http://127.0.0.1:{port}/search?q=beta", timeout=5).read().decode("utf-8")
            checks.append(("http html and json", "PSEverything" in html_body and "beta.py" in json_body))
        finally:
            server.stop()

        async def app_smoke() -> bool:
            app = PSEverythingApp([root], tmp_path / "ui-store")
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause(0.8)
                table = app.query_one("#results", DataTable)
                if not table.has_focus or table.row_count == 0:
                    return False
                await pilot.press("ctrl+f")
                await pilot.pause(0.1)
                search_input = app.query_one("#search", Input)
                if not search_input.has_focus:
                    return False
                await pilot.press("escape")
                await pilot.pause(0.1)
                if not table.has_focus:
                    return False
            return True

        checks.append(("app initialization", asyncio.run(app_smoke())))

        failed = [name for name, ok in checks if not ok]
        for name, ok in checks:
            print(("PASS" if ok else "FAIL"), name)
        return 1 if failed else 0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
