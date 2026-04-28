from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path
from typing import Iterable

from .models import FileRecord, ScanError, ScanState
from .store import Store


class Indexer:
    """Background filesystem indexer with live batch publication."""

    def __init__(self, store: Store, status_queue: queue.Queue[str], batch_size: int = 250) -> None:
        self.store = store
        self.status_queue = status_queue
        self.batch_size = batch_size
        self.entries: list[FileRecord] = store.load_index_cache()
        self.state = ScanState(indexed_count=len(self.entries))
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def default_roots(self) -> list[Path]:
        configured = [Path(item) for item in self.store.settings.roots if item]
        if configured:
            return configured
        if os.name == "nt":
            root = Path("C:\\")
            if root.exists():
                return [root]
            drives = available_windows_drives()
            if drives:
                return drives[:1]
        return [Path.cwd()]

    def start(self, roots: list[Path] | None = None, *, clear_cache: bool = False) -> None:
        self.stop()
        if clear_cache:
            with self.lock:
                self.entries = []
                self.state.indexed_count = 0
            self.store.clear_index_cache()
        self.stop_event = threading.Event()
        roots = roots or self.default_roots()
        self.thread = threading.Thread(target=self.rebuild_sync, args=(roots,), daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.thread and self.thread.is_alive():
            self.stop_event.set()
            self.thread.join(timeout=2)
        self.thread = None

    def rebuild_sync(self, roots: list[Path]) -> None:
        new_entries: list[FileRecord] = []
        state = ScanState(
            roots=[str(root) for root in roots],
            indexing=True,
            started_at=time.time(),
            indexed_count=0,
            last_message="Starting scan",
        )
        with self.lock:
            self.state = state
        excluded = {item.lower() for item in self.store.settings.exclude_names}
        try:
            for root in roots:
                if self.stop_event.is_set():
                    break
                self._set_message(f"Scanning {root}", current_root=str(root))
                self.store.remember_root(str(root))
                for record in self.walk_root(root, excluded):
                    new_entries.append(record)
                    if len(new_entries) % self.batch_size == 0:
                        self._publish_batch(new_entries, root)
                self._publish_batch(new_entries, root)
            with self.lock:
                self.entries = list(new_entries)
                self.state.indexed_count = len(new_entries)
                self.state.last_batch_count = len(new_entries)
                self.state.indexing = False
                self.state.last_message = f"Index complete: {len(new_entries):,} entries"
            self.store.save_index_cache(new_entries)
            self.store.save()
            self.status_queue.put(f"Index complete: {len(new_entries):,} entries")
        except Exception as exc:  # pragma: no cover - defensive.
            self._record_error("<indexer>", str(exc))
            self._set_message(f"Index error: {exc}")
        finally:
            with self.lock:
                self.state.indexing = False

    def walk_root(self, root: Path, excluded: set[str]) -> Iterable[FileRecord]:
        run_counts = self.store.settings.run_counts

        def on_error(exc: OSError) -> None:
            self._record_error(str(getattr(exc, "filename", root)), str(exc))

        for dirpath, dirnames, filenames in os.walk(root, topdown=True, onerror=on_error):
            if self.stop_event.is_set():
                return
            dirnames[:] = [item for item in dirnames if item.lower() not in excluded]
            current = Path(dirpath)
            try:
                current_record = FileRecord.from_path(current, root, run_counts.get(str(current), 0))
                if self._include_record(current_record):
                    yield current_record
            except OSError as exc:
                self._record_error(str(current), str(exc))
            for name in filenames:
                if name.lower() in excluded:
                    continue
                path = current / name
                try:
                    record = FileRecord.from_path(path, root, run_counts.get(str(path), 0))
                    if self._include_record(record):
                        yield record
                except OSError as exc:
                    self._record_error(str(path), str(exc))

    def snapshot(self) -> list[FileRecord]:
        with self.lock:
            return list(self.entries)

    def _include_record(self, record: FileRecord) -> bool:
        if not self.store.settings.include_hidden and record.hidden:
            return False
        if not self.store.settings.include_system and record.system:
            return False
        return True

    def _publish_batch(self, records: list[FileRecord], root: Path) -> None:
        with self.lock:
            self.entries = list(records)
            self.state.indexed_count = len(records)
            self.state.last_batch_count = len(records)
            self.state.current_root = str(root)
            self.state.last_message = f"Live index: {len(records):,} entries from {root}"
        self.status_queue.put(self.state.last_message)

    def _record_error(self, path: str, message: str) -> None:
        with self.lock:
            self.state.errors.append(ScanError(path=path, message=message))
            self.state.last_message = f"Access denied paths: {len(self.state.errors)}"
        self.status_queue.put(self.state.last_message)

    def _set_message(self, message: str, current_root: str | None = None) -> None:
        with self.lock:
            self.state.last_message = message
            if current_root is not None:
                self.state.current_root = current_root
        self.status_queue.put(message)


def available_windows_drives() -> list[Path]:
    if os.name != "nt":
        return []
    drives: list[Path] = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        if root.exists():
            drives.append(root)
    return drives


def roots_from_drive_args(drives: list[str] | None) -> list[Path]:
    roots: list[Path] = []
    for item in drives or []:
        cleaned = item.strip().rstrip("\\/")
        if len(cleaned) == 1:
            cleaned = f"{cleaned}:"
        root = Path(cleaned + "\\") if os.name == "nt" and cleaned.endswith(":") else Path(cleaned)
        roots.append(root.resolve() if root.exists() else root)
    return roots
