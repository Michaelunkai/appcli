from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .models import FileRecord, Settings


class Store:
    """JSON persistence under %APPDATA%\\PSEverything."""

    def __init__(self, root: Path | None = None) -> None:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        self.root = root or base / "PSEverything"
        self.root.mkdir(parents=True, exist_ok=True)
        self.warnings: list[str] = []
        self.settings = Settings.from_dict(self._load_json("settings.json", None))

    def path(self, name: str) -> Path:
        return self.root / name

    def _load_json(self, name: str, default):
        path = self.path(name)
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            corrupt = path.with_suffix(path.suffix + f".corrupt.{int(time.time())}")
            try:
                path.replace(corrupt)
                self.warnings.append(f"Ignored corrupt persistence file: {path.name}")
            except OSError:
                self.warnings.append(f"Failed to quarantine corrupt persistence file: {path.name}")
            return default

    def _save_json(self, name: str, payload) -> None:
        path = self.path(name)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(path)

    def save(self) -> None:
        self._save_json("settings.json", self.settings.to_dict())

    def load_index_cache(self) -> list[FileRecord]:
        path = self.path("index.jsonl")
        if not path.exists():
            return []
        items: list[FileRecord] = []
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    raw = line.strip()
                    if raw:
                        items.append(FileRecord.from_json(json.loads(raw)))
        except (OSError, json.JSONDecodeError, TypeError):
            self.warnings.append("Index cache was unreadable and was ignored")
            return []
        return items

    def save_index_cache(self, records: list[FileRecord]) -> None:
        path = self.path("index.jsonl")
        tmp = path.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            for record in records:
                handle.write(json.dumps(record.to_json(), separators=(",", ":")) + "\n")
        tmp.replace(path)

    def clear_index_cache(self) -> None:
        try:
            self.path("index.jsonl").unlink(missing_ok=True)
        except OSError:
            self.warnings.append("Failed to remove old index cache")

    def remember_root(self, root: str) -> None:
        root = str(root)
        items = [root] + [item for item in self.settings.recent_roots if item != root]
        self.settings.recent_roots = items[:20]
        if root not in self.settings.roots:
            self.settings.roots = [root]

    def remember_search(self, query: str) -> None:
        text = query.strip()
        if not text:
            return
        items = [text] + [item for item in self.settings.recent_searches if item != text]
        self.settings.recent_searches = items[:50]

    def remember_run(self, path: str) -> None:
        self.settings.run_counts[path] = self.settings.run_counts.get(path, 0) + 1

    def add_bookmark(self, name: str, path: str, query: str) -> None:
        payload = {"name": name, "path": path, "query": query, "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.settings.bookmarks = [payload] + self.settings.bookmarks[:199]
