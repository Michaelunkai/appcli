#!/usr/bin/env python3
"""
PSEverything Python TUI.

A standard-library, terminal-only Windows file search app with a styled ANSI
interface, background indexing, query filtering, preview, persistence, tabs,
bookmarks, and optional localhost HTTP search.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import dataclasses
import fnmatch
import html
import http.server
import json
import math
import os
import queue
import re
import shutil
import signal
import socket
import socketserver
import sys
import tempfile
import threading
import time
import urllib.parse
import asyncio
from collections import OrderedDict, defaultdict, deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

try:
    from textual import on
    from textual.app import App as TextualApp, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical
    from textual.screen import ModalScreen
    from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static
except ImportError:  # pragma: no cover - exercised only when dependency is missing.
    TextualApp = None
    ComposeResult = object

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

APP_NAME = "PSEverything"
VERSION = "0.2.0-python"
RESET = "\x1b[0m"
ALT_SCREEN = "\x1b[?1049h"
MAIN_SCREEN = "\x1b[?1049l"
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"
CLEAR = "\x1b[2J"

BOX = {
    "h": "─",
    "v": "│",
    "tl": "╭",
    "tr": "╮",
    "bl": "╰",
    "br": "╯",
}

THEMES = {
    "dark": {
        "bg": "\x1b[48;2;10;14;23m",
        "panel": "\x1b[48;2;17;24;39m",
        "panel2": "\x1b[48;2;24;34;54m",
        "fg": "\x1b[38;2;226;232;240m",
        "muted": "\x1b[38;2;148;163;184m",
        "line": "\x1b[38;2;56;189;248m",
        "accent": "\x1b[38;2;251;191;36m",
        "green": "\x1b[38;2;74;222;128m",
        "cyan": "\x1b[38;2;34;211;238m",
        "red": "\x1b[38;2;248;113;113m",
        "selected": "\x1b[38;2;15;23;42m\x1b[48;2;125;211;252m",
        "tab": "\x1b[38;2;255;255;255m\x1b[48;2;37;99;235m",
    },
    "light": {
        "bg": "\x1b[48;2;242;246;252m",
        "panel": "\x1b[48;2;230;239;252m",
        "panel2": "\x1b[48;2;214;229;248m",
        "fg": "\x1b[38;2;15;23;42m",
        "muted": "\x1b[38;2;71;85;105m",
        "line": "\x1b[38;2;2;132;199m",
        "accent": "\x1b[38;2;180;83;9m",
        "green": "\x1b[38;2;21;128;61m",
        "cyan": "\x1b[38;2;8;145;178m",
        "red": "\x1b[38;2;185;28;28m",
        "selected": "\x1b[38;2;255;255;255m\x1b[48;2;37;99;235m",
        "tab": "\x1b[38;2;255;255;255m\x1b[48;2;29;78;216m",
    },
}

TYPE_MACROS = {
    "audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff"},
    "doc": {".txt", ".md", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"},
    "code": {".py", ".ps1", ".psm1", ".json", ".js", ".ts", ".tsx", ".html", ".css", ".md", ".yml", ".yaml", ".toml"},
    "exe": {".exe", ".msi", ".cmd", ".bat", ".ps1"},
    "archive": {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2"},
}

QUICK_FILTERS = [
    ("All", ""),
    ("Audio", "type:audio"),
    ("Video", "type:video"),
    ("Images", "type:image"),
    ("Docs", "type:doc"),
    ("Code", "type:code"),
    ("Exes", "type:exe"),
    ("Archives", "type:archive"),
    ("Bookmarks", "bookmark:true"),
    ("Recent", "runcount:>0"),
]


@dataclasses.dataclass(slots=True)
class Entry:
    """Indexed filesystem entry."""

    path: str
    name: str
    parent: str
    size: int
    modified: float
    created: float
    accessed: float
    is_dir: bool
    ext: str
    drive: str
    depth: int
    hidden: bool = False
    run_count: int = 0
    child_count: int = -1
    relevance: int = 0

    def to_json(self) -> dict:
        """Return a compact JSON-serializable representation."""
        return dataclasses.asdict(self)

    @staticmethod
    def from_path(path: Path, root: Path, run_count: int = 0) -> "Entry":
        """Create an index entry from a filesystem path."""
        stat = path.stat()
        is_dir = path.is_dir()
        try:
            drive = path.anchor.rstrip("\\/")
        except OSError:
            drive = ""
        try:
            rel = path.relative_to(root)
            depth = len(rel.parts)
        except ValueError:
            depth = len(path.parts)
        child_count = -1
        if is_dir:
            try:
                child_count = sum(1 for _ in path.iterdir())
            except OSError:
                child_count = -1
        return Entry(
            path=str(path),
            name=path.name or str(path),
            parent=str(path.parent),
            size=0 if is_dir else stat.st_size,
            modified=stat.st_mtime,
            created=stat.st_ctime,
            accessed=stat.st_atime,
            is_dir=is_dir,
            ext="" if is_dir else path.suffix.lower(),
            drive=drive,
            depth=depth,
            hidden=path.name.startswith(".") or bool(getattr(stat, "st_file_attributes", 0) & 2),
            run_count=run_count,
            child_count=child_count,
        )


@dataclasses.dataclass
class Tab:
    """Independent search tab context."""

    query: str = ""
    results: list[Entry] = dataclasses.field(default_factory=list)
    selected: int = 0
    scroll: int = 0
    regex: bool = False
    case: bool = False
    sort: str = "size_desc"
    preview: bool = True


class Store:
    """JSON persistence under APPDATA/PSEverythingPy."""

    def __init__(self, root: Path | None = None) -> None:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        self.root = root or base / "PSEverythingPy"
        self.root.mkdir(parents=True, exist_ok=True)
        self.settings = self.load_json("settings.json", {
            "theme": "dark",
            "max_results": 1000000,
            "default_sort": "size_desc",
            "http_port": 8876,
            "roots": [],
            "exclude": ["$Recycle.Bin", "System Volume Information", "__pycache__", ".git"],
        })
        self.bookmarks: list[dict] = self.load_json("bookmarks.json", [])
        self.history: list[str] = self.load_json("history.json", [])
        self.run_counts: dict[str, int] = self.load_json("runcounts.json", {})

    def path(self, name: str) -> Path:
        """Return a file path inside the persistence root."""
        return self.root / name

    def load_json(self, name: str, default):
        """Load JSON and quarantine corrupt files."""
        path = self.path(name)
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            corrupt = path.with_suffix(path.suffix + f".corrupt.{int(time.time())}")
            try:
                path.replace(corrupt)
            except OSError:
                pass
            return default

    def save_json(self, name: str, value) -> None:
        """Atomically save JSON."""
        path = self.path(name)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
        tmp.replace(path)

    def save(self) -> None:
        """Persist user data."""
        self.save_json("settings.json", self.settings)
        self.save_json("bookmarks.json", self.bookmarks[-200:])
        self.save_json("history.json", self.history[-50:])
        self.save_json("runcounts.json", self.run_counts)

    def save_index(self, entries: list[Entry]) -> None:
        """Persist an index snapshot as JSON lines."""
        path = self.path("index.jsonl")
        tmp = path.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            for entry in entries:
                handle.write(json.dumps(entry.to_json(), separators=(",", ":")) + "\n")
        tmp.replace(path)

    def load_index(self) -> list[Entry]:
        """Load a cached index snapshot."""
        path = self.path("index.jsonl")
        if not path.exists():
            return []
        entries: list[Entry] = []
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        entries.append(Entry(**json.loads(line)))
        except (OSError, json.JSONDecodeError, TypeError):
            return []
        return entries


class RegexCache:
    """Small LRU cache for compiled regex patterns."""

    def __init__(self, limit: int = 200) -> None:
        self.limit = limit
        self.items: OrderedDict[tuple[str, int], re.Pattern] = OrderedDict()

    def get(self, pattern: str, flags: int) -> re.Pattern:
        """Return a cached compiled regex."""
        key = (pattern, flags)
        if key in self.items:
            self.items.move_to_end(key)
            return self.items[key]
        compiled = re.compile(pattern, flags)
        self.items[key] = compiled
        while len(self.items) > self.limit:
            self.items.popitem(last=False)
        return compiled


class SearchEngine:
    """Query parser and evaluator."""

    def __init__(self) -> None:
        self.regex_cache = RegexCache()

    def search(self, entries: Iterable[Entry], query: str, *, regex: bool = False, case: bool = False, sort: str = "relevance", limit: int = 10000, bookmarks: list[dict] | None = None) -> tuple[list[Entry], int]:
        """Search entries and return capped results plus total match count."""
        bookmarks = bookmarks or []
        if regex and query:
            flags = 0 if case else re.IGNORECASE
            try:
                pattern = self.regex_cache.get(query, flags)
            except re.error:
                return [], 0
            matched = [self.score(e, query) for e in entries if pattern.search(e.path)]
        elif "dupe:" in query.lower():
            matched = self.find_duplicates(entries, query)
        else:
            groups = self.parse_or_groups(query)
            matched = [self.score(e, query) for e in entries if self.match_groups(e, groups, case, bookmarks)]
        total = len(matched)
        matched = self.sort(matched, sort)
        return matched[:limit], total

    def parse_or_groups(self, query: str) -> list[list[tuple[bool, str]]]:
        """Parse a query into OR groups with implicit AND terms."""
        tokens = re.findall(r'"(?:\\"|[^"])*"|\||\S+', query)
        if not tokens:
            return [[]]
        groups: list[list[tuple[bool, str]]] = [[]]
        negate_next = False
        for token in tokens:
            upper = token.upper()
            if token == "|" or upper == "OR":
                groups.append([])
                negate_next = False
                continue
            if upper == "AND":
                continue
            if upper == "NOT" or token == "!":
                negate_next = True
                continue
            negated = negate_next or token.startswith("!")
            token = token[1:] if token.startswith("!") else token
            negate_next = False
            groups[-1].append((negated, self.unquote(token)))
        return groups

    @staticmethod
    def unquote(token: str) -> str:
        """Remove one layer of double quotes."""
        if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
            return token[1:-1].replace('\\"', '"')
        return token

    def match_groups(self, entry: Entry, groups: list[list[tuple[bool, str]]], case: bool, bookmarks: list[dict]) -> bool:
        """Evaluate OR groups against an entry."""
        for group in groups:
            ok = True
            for negated, token in group:
                hit = self.match_token(entry, token, case, bookmarks)
                if negated:
                    hit = not hit
                if not hit:
                    ok = False
                    break
            if ok:
                return True
        return False

    def match_token(self, entry: Entry, token: str, case: bool, bookmarks: list[dict]) -> bool:
        """Evaluate a term or modifier against an entry."""
        key, sep, value = token.partition(":")
        if sep and key.lower() in {"path", "name", "ext", "size", "dm", "dc", "da", "type", "empty", "parent", "root", "depth", "childcount", "runcount", "bookmark"}:
            return self.match_modifier(entry, key.lower(), value, case, bookmarks)
        name = entry.name if case else entry.name.lower()
        needle = token if case else token.lower()
        if "*" in needle or "?" in needle:
            return fnmatch.fnmatchcase(name, needle) if case else fnmatch.fnmatch(name, needle)
        return needle in name

    def match_modifier(self, entry: Entry, key: str, value: str, case: bool, bookmarks: list[dict]) -> bool:
        """Evaluate supported modifiers."""
        cmp_value = value if case else value.lower()
        if key == "path":
            target = entry.path if case else entry.path.lower()
            return cmp_value in target
        if key == "name":
            target = entry.name if case else entry.name.lower()
            return cmp_value in target
        if key == "ext":
            return entry.ext.lstrip(".").lower() == value.lower().lstrip(".")
        if key == "type":
            return entry.ext.lower() in TYPE_MACROS.get(value.lower(), set())
        if key == "size":
            return number_filter(entry.size, value, parse_size)
        if key in {"dm", "dc", "da"}:
            timestamp = {"dm": entry.modified, "dc": entry.created, "da": entry.accessed}[key]
            return date_filter(datetime.fromtimestamp(timestamp), value)
        if key == "empty":
            return entry.size == 0 or (entry.is_dir and entry.child_count == 0)
        if key == "parent":
            target = entry.parent if case else entry.parent.lower()
            return cmp_value in target
        if key == "root":
            return entry.drive.lower().rstrip("\\/") == value.lower().rstrip("\\/")
        if key == "depth":
            return number_filter(entry.depth, value, int)
        if key == "childcount":
            return entry.child_count >= 0 and number_filter(entry.child_count, value, int)
        if key == "runcount":
            return number_filter(entry.run_count, value, int)
        if key == "bookmark":
            return any(b.get("path") == entry.path or b.get("query", "").lower() in entry.path.lower() for b in bookmarks)
        return False

    def find_duplicates(self, entries: Iterable[Entry], query: str) -> list[Entry]:
        """Find entries with duplicate case-insensitive names."""
        by_name: dict[str, list[Entry]] = defaultdict(list)
        for entry in entries:
            by_name[entry.name.lower()].append(entry)
        matched: list[Entry] = []
        for group in by_name.values():
            if len(group) > 1:
                matched.extend(self.score(entry, query) for entry in group)
        return matched

    @staticmethod
    def score(entry: Entry, query: str) -> Entry:
        """Attach relevance score to an entry."""
        q = re.sub(r'["*?]', "", query).strip().lower()
        score = 10
        if q:
            low_name = entry.name.lower()
            low_path = entry.path.lower()
            if low_name == q:
                score = 100
            elif low_name.startswith(q):
                score = 80
            elif q in low_name:
                score = 60
            elif entry.ext.lstrip(".") == q.lstrip("."):
                score = 45
            elif q in low_path:
                score = 25
        entry.relevance = score
        return entry

    @staticmethod
    def sort(entries: list[Entry], mode: str) -> list[Entry]:
        """Sort entries by a named mode."""
        reverse_modes = {"name_desc", "path_desc", "size_desc", "dm_desc", "created_desc", "accessed_desc", "ext_desc", "runcount_desc", "relevance"}
        key_map: dict[str, Callable[[Entry], object]] = {
            "name_asc": lambda e: (e.name.lower(), e.path.lower()),
            "name_desc": lambda e: (e.name.lower(), e.path.lower()),
            "path_asc": lambda e: e.path.lower(),
            "path_desc": lambda e: e.path.lower(),
            "size_asc": lambda e: e.size,
            "size_desc": lambda e: e.size,
            "dm_asc": lambda e: e.modified,
            "dm_desc": lambda e: e.modified,
            "created_asc": lambda e: e.created,
            "created_desc": lambda e: e.created,
            "accessed_asc": lambda e: e.accessed,
            "accessed_desc": lambda e: e.accessed,
            "ext_asc": lambda e: (e.ext, e.name.lower()),
            "ext_desc": lambda e: (e.ext, e.name.lower()),
            "runcount_desc": lambda e: e.run_count,
            "relevance": lambda e: (e.relevance, e.name.lower()),
        }
        key = key_map.get(mode, key_map["relevance"])
        return sorted(entries, key=key, reverse=mode in reverse_modes)


class Indexer:
    """Background filesystem indexer."""

    def __init__(self, store: Store, status: queue.Queue[str]) -> None:
        self.store = store
        self.status = status
        self.entries: list[Entry] = store.load_index()
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.indexing = False

    def start(self, roots: list[Path] | None = None) -> None:
        """Start background indexing."""
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        roots = roots or self.default_roots()
        self.thread = threading.Thread(target=self.rebuild, args=(roots,), daemon=True)
        self.thread.start()

    def default_roots(self) -> list[Path]:
        """Return configured roots or safe defaults."""
        configured = [Path(p) for p in self.store.settings.get("roots", []) if p]
        if configured:
            return configured
        if os.name == "nt":
            c_root = Path("C:\\")
            if c_root.exists():
                return [c_root]
            return available_windows_drives()[:1] or [Path.cwd()]
        return [Path.home()]

    def rebuild(self, roots: list[Path]) -> None:
        """Rebuild the in-memory index by walking roots."""
        self.indexing = True
        new_entries: list[Entry] = []
        excluded = tuple(str(x).lower() for x in self.store.settings.get("exclude", []))
        try:
            for root in roots:
                if self.stop.is_set():
                    break
                self.status.put(f"Indexing {root}")
                for entry in self.walk_root(root, excluded):
                    new_entries.append(entry)
                    if len(new_entries) % 500 == 0:
                        with self.lock:
                            self.entries = list(new_entries)
                        self.status.put(f"Live index: {len(new_entries):,} entries from {root}")
            with self.lock:
                self.entries = new_entries
            self.store.save_index(new_entries)
            self.status.put(f"Index complete: {len(new_entries):,} entries")
        except Exception as exc:
            self.status.put(f"Index error: {exc}")
        finally:
            self.indexing = False

    def walk_root(self, root: Path, excluded: tuple[str, ...]) -> Iterable[Entry]:
        """Yield entries from one root with per-directory error handling."""
        run_counts = self.store.run_counts
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, onerror=lambda e: self.status.put(f"Denied: {e.filename}")):
            if self.stop.is_set():
                return
            dirnames[:] = [d for d in dirnames if not any(x in d.lower() for x in excluded)]
            current = Path(dirpath)
            try:
                yield Entry.from_path(current, root, run_counts.get(str(current), 0))
            except OSError as exc:
                self.status.put(f"Skip {current}: {exc}")
            for name in filenames:
                path = current / name
                if any(x in name.lower() for x in excluded):
                    continue
                try:
                    yield Entry.from_path(path, root, run_counts.get(str(path), 0))
                except OSError as exc:
                    self.status.put(f"Skip {path}: {exc}")

    def snapshot(self) -> list[Entry]:
        """Return a thread-safe copy of entries."""
        with self.lock:
            return list(self.entries)


class HttpSearchServer:
    """Optional localhost HTTP search server."""

    def __init__(self, app: "App", port: int) -> None:
        self.app = app
        self.port = port
        self.httpd: socketserver.TCPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> str:
        """Start the server."""
        app = self.app

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/search":
                    query = urllib.parse.parse_qs(parsed.query).get("q", [""])[0]
                    results, _ = app.search.search(app.indexer.snapshot(), query, limit=200, bookmarks=app.store.bookmarks)
                    body = json.dumps([
                        {"name": r.name, "path": r.path, "size": r.size, "dateModified": datetime.fromtimestamp(r.modified).isoformat()}
                        for r in results
                    ]).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = self.html().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def html(self) -> str:
                return """<!doctype html><meta charset=utf-8><title>PSEverything</title>
<style>body{margin:40px;background:#07111f;color:#eaf2ff;font:16px Consolas,monospace}input{width:90%;padding:12px;background:#10213b;color:#fff;border:1px solid #38bdf8;border-radius:10px}li{padding:6px}</style>
<h1>PSEverything Python Search</h1><input id=q autofocus aria-label=Search><ul id=r></ul>
<script>async function run(){let q=document.getElementById('q').value;let d=await fetch('/search?q='+encodeURIComponent(q)).then(r=>r.json());r.innerHTML=d.map(x=>`<li><b>${x.name}</b><br>${x.path}</li>`).join('')}q.oninput=run;run()</script>"""

            def log_message(self, *_args) -> None:
                return

        self.httpd = socketserver.TCPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return f"HTTP on http://127.0.0.1:{self.port}/"

    def stop(self) -> None:
        """Stop the server."""
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


class Terminal:
    """ANSI terminal helpers and keyboard reading."""

    def __init__(self) -> None:
        self.is_windows = os.name == "nt"
        if self.is_windows:
            self.msvcrt = __import__("msvcrt")
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)

    def size(self) -> tuple[int, int]:
        """Return terminal size."""
        s = shutil.get_terminal_size((120, 36))
        return max(80, s.columns), max(24, s.lines)

    def write(self, text: str) -> None:
        """Write directly to stdout."""
        sys.stdout.write(text)
        sys.stdout.flush()

    def read_key(self) -> str | None:
        """Read one non-blocking key."""
        if self.is_windows:
            if not self.msvcrt.kbhit():
                return None
            ch = self.msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                code = self.msvcrt.getwch()
                return {
                    "H": "up",
                    "P": "down",
                    "K": "left",
                    "M": "right",
                    "I": "pageup",
                    "Q": "pagedown",
                    "G": "home",
                    "O": "end",
                    "S": "delete",
                    ";": "f1",
                    "<": "f2",
                    "=": "f3",
                    ">": "f4",
                    "?": "f5",
                    "@": "f6",
                    "A": "f7",
                    "B": "f8",
                    "C": "f9",
                    "D": "f10",
                    "\x85": "f11",
                    "\x86": "f12",
                }.get(code, f"special:{ord(code)}")
            control = {
                "\x03": "ctrl_c",
                "\x08": "backspace",
                "\r": "enter",
                "\x1b": "escape",
                "\t": "tab",
                "\x13": "ctrl_s",
                "\x02": "ctrl_b",
                "\x06": "ctrl_f",
                "\x04": "ctrl_d",
                "\x11": "ctrl_q",
                "\x01": "ctrl_a",
                "\x12": "ctrl_r",
                "\x07": "ctrl_g",
                "\x0e": "ctrl_n",
                "\x17": "ctrl_w",
                "\x14": "ctrl_t",
                "\x0b": "ctrl_k",
                "\x10": "ctrl_p",
                "\x1a": "ctrl_z",
                "\x18": "ctrl_x",
                "\x05": "ctrl_e",
                "\x0c": "ctrl_l",
            }
            return control.get(ch, ch if ch >= " " else None)
        return None


class Renderer:
    """Beautiful ANSI double-buffer renderer."""

    def __init__(self, terminal: Terminal) -> None:
        self.terminal = terminal
        self.previous = ""

    def draw(self, app: "App") -> None:
        """Render the current app state."""
        frame = self.compose(app)
        if frame != self.previous:
            self.terminal.write("\x1b[H" + frame)
            self.previous = frame

    def compose(self, app: "App") -> str:
        """Compose a full-screen frame."""
        width, height = self.terminal.size()
        theme = THEMES[app.theme]
        tab = app.tab
        preview_w = max(28, width // 3) if tab.preview else 0
        side_w = 16
        body_h = height - 6
        app.visible_rows = max(1, body_h - 3)
        app.keep_selection_visible()
        table_w = width - side_w - preview_w - 2
        lines: list[str] = []
        lines.append(theme["bg"] + theme["fg"] + self.header(app, width) + RESET)
        lines.append(theme["panel"] + self.tabs(app, width, theme) + RESET)
        search = f"  🔎 {tab.query}"
        flags = f"{'[REGEX]' if tab.regex else ''}{'[CASE]' if tab.case else ''}  {len(tab.results):,}/{app.total:,}"
        lines.append(theme["panel2"] + theme["fg"] + fit(search, width - len(flags) - 1) + theme["accent"] + flags + RESET)
        for i in range(body_h):
            left = self.sidebar(app, side_w, i, theme)
            table = self.table(app, table_w, body_h, i, theme)
            preview = self.preview(app, preview_w, body_h, i, theme) if preview_w else ""
            lines.append(left + table + preview + RESET)
        if app.show_help:
            lines = self.overlay_help(lines, app, width, height, theme)
        lines.append(theme["panel2"] + theme["fg"] + self.status(app, width, theme) + RESET)
        return "\n".join(lines[:height])

    def header(self, app: "App", width: int) -> str:
        """Render the top brand bar."""
        title = f" ✦ {APP_NAME} Python {VERSION} "
        subtitle = f"indexed {len(app.indexer.entries):,} | {spinner()} | F1 help | Esc quit"
        return gradient_title(title, width - len(strip_ansi(subtitle))) + subtitle

    def tabs(self, app: "App", width: int, theme: dict[str, str]) -> str:
        """Render tab labels."""
        parts = []
        for idx, tab in enumerate(app.tabs[:9], start=1):
            label = (tab.query[:14] or "New Search").ljust(14)
            style = theme["tab"] if idx - 1 == app.active_tab else theme["panel"] + theme["muted"]
            parts.append(f"{style} {idx}:{label} {RESET}")
        return fit("".join(parts), width)

    def sidebar(self, app: "App", width: int, row: int, theme: dict[str, str]) -> str:
        """Render left filter rail."""
        active_filter = QUICK_FILTERS[app.filter_index][0]
        items = [
            "F9 Filters",
            f"→ {active_filter}",
            "",
            "Type search",
            "↑↓/jk Move",
            "←→ Tabs",
            "Enter Open",
            "Del Clear",
            "",
            "F3 Case",
            "F4 Regex",
            "F5 Reindex",
            "F6 Sort",
            "F11 Preview",
            "Ctrl+H HTTP",
            "Ctrl+T Theme",
            "Ctrl+L Clear",
            "Ctrl+N Tab",
            "Ctrl+W Close",
        ]
        text = items[row] if row < len(items) else ""
        style = theme["accent"] if row in {0, 1} else theme["fg"]
        return theme["panel"] + theme["line"] + BOX["v"] + style + fit(text, width - 1)

    def table(self, app: "App", width: int, height: int, row: int, theme: dict[str, str]) -> str:
        """Render result table."""
        tab = app.tab
        if row == 0:
            return theme["bg"] + theme["line"] + BOX["tl"] + BOX["h"] * (width - 2) + BOX["tr"]
        if row == 1:
            return theme["bg"] + theme["line"] + BOX["v"] + theme["muted"] + fit(" Name                         Size       Modified           Path", width - 2) + theme["line"] + BOX["v"]
        if row == height - 1:
            return theme["bg"] + theme["line"] + BOX["bl"] + BOX["h"] * (width - 2) + BOX["br"]
        result_index = tab.scroll + row - 2
        if result_index >= len(tab.results):
            if not tab.results and row in {3, 4, 5, 6}:
                hints = [
                    "  Start typing to search the index",
                    "  Press F5 to rebuild the index",
                    "  Press F9 to cycle common filters",
                    "  Default scans C:\\ live, biggest files first",
                    "  Use --drive D or --all-drives to choose scope",
                ]
                return theme["bg"] + theme["line"] + BOX["v"] + theme["muted"] + fit(hints[row - 3], width - 2) + theme["line"] + BOX["v"]
            return theme["bg"] + theme["line"] + BOX["v"] + " " * (width - 2) + BOX["v"]
        entry = tab.results[result_index]
        selected = result_index == tab.selected
        style = theme["selected"] if selected else (theme["cyan"] if entry.is_dir else theme["green"] if entry.ext in TYPE_MACROS["exe"] else theme["fg"])
        icon = "📁" if entry.is_dir else "◆"
        line = f" {icon} {fit_plain(entry.name, 27)} {format_size(entry.size):>9} {format_time(entry.modified):<16} {entry.parent}"
        return theme["bg"] + theme["line"] + BOX["v"] + style + fit(line, width - 2) + theme["line"] + BOX["v"]

    def preview(self, app: "App", width: int, height: int, row: int, theme: dict[str, str]) -> str:
        """Render preview pane."""
        tab = app.tab
        if row == 0:
            return theme["panel"] + theme["line"] + BOX["tl"] + BOX["h"] * (width - 2) + BOX["tr"]
        if row == height - 1:
            return theme["panel"] + theme["line"] + BOX["bl"] + BOX["h"] * (width - 2) + BOX["br"]
        lines = app.preview_lines(width - 2, height - 2)
        text = lines[row - 1] if row - 1 < len(lines) else ""
        return theme["panel"] + theme["line"] + BOX["v"] + theme["muted"] + fit(text, width - 2) + theme["line"] + BOX["v"]

    def status(self, app: "App", width: int, theme: dict[str, str]) -> str:
        """Render status bar."""
        http = f"HTTP:{app.http.port}" if app.http else "HTTP:off"
        msg = app.message[-90:]
        modes = []
        if app.tab.regex:
            modes.append("REGEX")
        if app.tab.case:
            modes.append("CASE")
        if app.tab.preview:
            modes.append("PREVIEW")
        mode_text = ",".join(modes) or "normal"
        selection = f"{app.tab.selected + 1 if app.tab.results else 0}/{len(app.tab.results):,}"
        return fit(f" {http} | {mode_text} | sort:{app.tab.sort} | selected:{selection} | {msg}", width)

    def overlay_help(self, lines: list[str], app: "App", width: int, height: int, theme: dict[str, str]) -> list[str]:
        """Paint a centered help overlay into composed frame lines."""
        raw = [strip_ansi(line) for line in lines]
        box_w = min(92, max(58, width - 12))
        help_lines = [
            "PSEverything Navigation",
            "",
            "Type anywhere to search. Backspace edits. Delete/Ctrl+L clears.",
            "Move: ↑/↓, j/k, PageUp/PageDown, Home/End. Open: Enter.",
            "Tabs: Ctrl+N new, Ctrl+W close, Tab or ←/→ switch.",
            "Filters: F9 cycles All, Audio, Video, Images, Docs, Code, Exes, Archives, Bookmarks, Recent.",
            "Modes: F3 case, F4 regex, F6 sort, F11 preview, Ctrl+T theme.",
            "Actions: Ctrl+S bookmark, Ctrl+B bookmarks, Ctrl+P parent, Ctrl+F selected path, F12 export.",
            "HTTP: Ctrl+H toggles localhost /search JSON.",
            "",
            "Press F1 or Esc to close this help.",
        ]
        box_h = len(help_lines) + 2
        top = max(3, (height - box_h) // 2)
        left = max(2, (width - box_w) // 2)
        border_top = BOX["tl"] + BOX["h"] * (box_w - 2) + BOX["tr"]
        border_bottom = BOX["bl"] + BOX["h"] * (box_w - 2) + BOX["br"]
        overlay = [border_top] + [BOX["v"] + fit_plain(text, box_w - 2) + BOX["v"] for text in help_lines] + [border_bottom]
        for i, text in enumerate(overlay):
            y = top + i
            if 0 <= y < len(raw):
                line = raw[y]
                raw[y] = line[:left] + text + line[left + len(text):]
        return [theme["bg"] + theme["fg"] + line + RESET for line in raw]


class App:
    """Application controller."""

    def __init__(self, roots: list[Path] | None = None, store_root: Path | None = None) -> None:
        self.store = Store(store_root)
        self.status: queue.Queue[str] = queue.Queue()
        self.indexer = Indexer(self.store, self.status)
        self.search = SearchEngine()
        self.tabs = [Tab(sort=str(self.store.settings.get("default_sort", "size_desc")))]
        self.active_tab = 0
        self.total = 0
        self.theme = self.store.settings.get("theme", "dark") if self.store.settings.get("theme") in THEMES else "dark"
        self.message = "Ready - scanning live, biggest files first"
        self.terminal = Terminal()
        self.renderer = Renderer(self.terminal)
        self.http: HttpSearchServer | None = None
        self.roots = roots
        self.running = True
        self.last_search = 0.0
        self.visible_rows = 20
        self.show_help = False
        self.filter_index = 0

    @property
    def tab(self) -> Tab:
        """Return active tab."""
        return self.tabs[self.active_tab]

    def start(self) -> None:
        """Run the TUI application loop."""
        old_title = ""
        try:
            if os.name == "nt":
                old_title = ctypes.create_unicode_buffer(512)
                ctypes.windll.kernel32.GetConsoleTitleW(old_title, 512)
                ctypes.windll.kernel32.SetConsoleTitleW(f"{APP_NAME} Python")
            self.terminal.write(ALT_SCREEN + HIDE_CURSOR + CLEAR + "\x1b[H")
            self.indexer.start(self.roots)
            roots_text = ", ".join(str(p) for p in (self.roots or self.indexer.default_roots()))
            self.message = f"Scanning live: {roots_text}"
            self.refresh(force=True)
            while self.running:
                self.drain_status()
                key = self.terminal.read_key()
                if key:
                    self.handle_key(key)
                self.refresh()
                self.renderer.draw(self)
                time.sleep(0.016)
        finally:
            self.shutdown()
            if os.name == "nt" and old_title:
                ctypes.windll.kernel32.SetConsoleTitleW(old_title.value)

    def shutdown(self) -> None:
        """Persist state and restore terminal state."""
        self.indexer.stop.set()
        if self.http:
            self.http.stop()
        self.store.settings["theme"] = self.theme
        self.store.save()
        self.terminal.write(RESET + SHOW_CURSOR + MAIN_SCREEN)

    def drain_status(self) -> None:
        """Drain worker status messages."""
        while True:
            try:
                self.message = self.status.get_nowait()
            except queue.Empty:
                return

    def refresh(self, force: bool = False) -> None:
        """Refresh search results with a 50 ms debounce."""
        now = time.perf_counter()
        if not force and now - self.last_search < 0.05:
            return
        self.last_search = now
        tab = self.tab
        results, total = self.search.search(
            self.indexer.snapshot(),
            tab.query,
            regex=tab.regex,
            case=tab.case,
            sort=tab.sort,
            limit=int(self.store.settings.get("max_results", 10000)),
            bookmarks=self.store.bookmarks,
        )
        tab.results = results
        self.total = total
        tab.selected = min(tab.selected, max(0, len(results) - 1))
        self.keep_selection_visible()

    def keep_selection_visible(self) -> None:
        """Keep the selected row inside the visible result window."""
        tab = self.tab
        window = max(1, self.visible_rows)
        if tab.selected < tab.scroll:
            tab.scroll = tab.selected
        if tab.selected >= tab.scroll + window:
            tab.scroll = max(0, tab.selected - window + 1)
        tab.scroll = max(0, min(tab.scroll, max(0, len(tab.results) - window)))

    def handle_key(self, key: str) -> None:
        """Dispatch keyboard actions."""
        tab = self.tab
        if self.show_help and key not in {"f1", "escape", "ctrl_q"}:
            self.show_help = False
        if key == "escape":
            if self.show_help:
                self.show_help = False
            else:
                self.running = False
        elif key == "ctrl_q":
            self.running = False
        elif key == "backspace":
            tab.query = tab.query[:-1]
            self.refresh(True)
        elif key == "delete":
            tab.query = ""
            self.refresh(True)
        elif key == "ctrl_l":
            tab.query = ""
            self.filter_index = 0
            self.refresh(True)
        elif key in {"up", "k"}:
            tab.selected = max(0, tab.selected - 1)
            self.keep_selection_visible()
        elif key in {"down", "j"}:
            tab.selected = min(max(0, len(tab.results) - 1), tab.selected + 1)
            self.keep_selection_visible()
        elif key == "left":
            self.active_tab = (self.active_tab - 1) % len(self.tabs)
            self.refresh(True)
        elif key == "right":
            self.active_tab = (self.active_tab + 1) % len(self.tabs)
            self.refresh(True)
        elif key == "pageup":
            tab.selected = max(0, tab.selected - 15)
            self.keep_selection_visible()
        elif key == "pagedown":
            tab.selected = min(max(0, len(tab.results) - 1), tab.selected + 15)
            self.keep_selection_visible()
        elif key == "home":
            tab.selected = 0
            self.keep_selection_visible()
        elif key == "end":
            tab.selected = max(0, len(tab.results) - 1)
            self.keep_selection_visible()
        elif key == "enter":
            self.open_selected()
        elif key == "f1":
            self.show_help = not self.show_help
        elif key == "f3":
            tab.case = not tab.case
            self.refresh(True)
        elif key == "f4":
            tab.regex = not tab.regex
            self.refresh(True)
        elif key == "f5":
            self.indexer.start(self.roots)
            self.message = "Reindex started"
        elif key == "f6":
            modes = ["size_desc", "size_asc", "relevance", "name_asc", "name_desc", "path_asc", "path_desc", "dm_desc", "ext_asc", "runcount_desc"]
            tab.sort = modes[(modes.index(tab.sort) + 1) % len(modes)] if tab.sort in modes else "size_desc"
            self.refresh(True)
        elif key == "f11":
            tab.preview = not tab.preview
        elif key == "f12":
            self.export_results()
        elif key == "ctrl_t":
            self.theme = "light" if self.theme == "dark" else "dark"
            self.renderer.previous = ""
        elif key == "ctrl_h":
            self.toggle_http()
        elif key == "ctrl_s":
            self.bookmark()
        elif key == "ctrl_b":
            tab.query = "bookmark:true"
            self.refresh(True)
        elif key == "ctrl_p":
            entry = self.selected()
            if entry:
                tab.query = f'parent:"{entry.parent}"'
                self.refresh(True)
        elif key == "ctrl_f":
            entry = self.selected()
            if entry:
                tab.query = f'path:"{entry.path}"'
                self.refresh(True)
        elif key == "ctrl_n":
            if len(self.tabs) < 9:
                self.tabs.append(Tab(sort=str(self.store.settings.get("default_sort", "size_desc"))))
                self.active_tab = len(self.tabs) - 1
        elif key == "ctrl_w":
            if len(self.tabs) > 1:
                self.tabs.pop(self.active_tab)
                self.active_tab = max(0, self.active_tab - 1)
        elif key == "tab":
            self.active_tab = (self.active_tab + 1) % len(self.tabs)
            self.refresh(True)
        elif key == "f9":
            self.filter_index = (self.filter_index + 1) % len(QUICK_FILTERS)
            name, query = QUICK_FILTERS[self.filter_index]
            tab.query = query
            self.message = f"Filter: {name}"
            self.refresh(True)
        elif len(key) == 1 and key >= " ":
            tab.query += key
            self.refresh(True)
        else:
            self.message = f"Unsupported key: {key}"

    def selected(self) -> Entry | None:
        """Return selected entry."""
        tab = self.tab
        if not tab.results:
            return None
        return tab.results[tab.selected]

    def open_selected(self) -> None:
        """Open selected path with the OS shell."""
        entry = self.selected()
        if not entry:
            return
        self.store.run_counts[entry.path] = self.store.run_counts.get(entry.path, 0) + 1
        entry.run_count += 1
        try:
            os.startfile(entry.path)  # type: ignore[attr-defined]
            self.message = f"Opened {entry.name}"
        except Exception as exc:
            self.message = f"Open failed: {exc}"

    def bookmark(self) -> None:
        """Save selected path or current query as a bookmark."""
        entry = self.selected()
        self.store.bookmarks.append({
            "name": entry.name if entry else self.tab.query,
            "path": entry.path if entry else "",
            "query": self.tab.query,
            "created": datetime.now().isoformat(),
        })
        self.message = "Bookmark saved"

    def toggle_http(self) -> None:
        """Start or stop HTTP search."""
        if self.http:
            self.http.stop()
            self.http = None
            self.message = "HTTP stopped"
            return
        port = int(self.store.settings.get("http_port", 8876))
        try:
            self.http = HttpSearchServer(self, port)
            self.message = self.http.start()
        except OSError as exc:
            self.http = None
            self.message = f"HTTP failed: {exc}"

    def preview_lines(self, width: int, height: int) -> list[str]:
        """Return preview lines for selected entry."""
        entry = self.selected()
        if not entry:
            return ["No selection"]
        path = Path(entry.path)
        lines = [entry.name, entry.path, f"Size {format_size(entry.size)}", f"Modified {format_time(entry.modified)}", ""]
        if entry.is_dir:
            try:
                lines.extend([f"↳ {p.name}" for p in list(path.iterdir())[: max(0, height - len(lines))]])
            except OSError as exc:
                lines.append(f"Cannot read folder: {exc}")
            return [fit_plain(x, width) for x in lines]
        if entry.size <= 1_000_000 and entry.ext in TYPE_MACROS["code"].union(TYPE_MACROS["doc"]):
            try:
                with path.open("r", encoding="utf-8", errors="replace") as handle:
                    lines.extend(line.rstrip("\n") for _, line in zip(range(max(0, height - len(lines))), handle))
                return [fit_plain(x, width) for x in lines]
            except OSError as exc:
                lines.append(f"Preview failed: {exc}")
        else:
            try:
                data = path.read_bytes()[:256]
                for i in range(0, len(data), 16):
                    lines.append(f"{i:08X}  " + " ".join(f"{b:02X}" for b in data[i:i + 16]))
            except OSError as exc:
                lines.append(f"Hex failed: {exc}")
        return [fit_plain(x, width) for x in lines[:height]]

    def export_results(self) -> None:
        """Export current results to CSV."""
        path = self.store.root / f"export_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["name", "path", "size", "modified"])
            writer.writeheader()
            for entry in self.tab.results:
                writer.writerow({"name": entry.name, "path": entry.path, "size": entry.size, "modified": datetime.fromtimestamp(entry.modified).isoformat()})
        self.message = f"Exported {len(self.tab.results):,} rows to {path}"


def parse_size(value: str) -> int:
    """Parse human size text into bytes."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(b|kb|mb|gb|tb)?", value.strip().lower())
    if not match:
        return 0
    number = float(match.group(1))
    unit = match.group(2) or "b"
    scale = {"b": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3, "tb": 1024**4}[unit]
    return int(number * scale)


def number_filter(number: int, expr: str, parser: Callable[[str], int]) -> bool:
    """Evaluate >, <, =, and a..b numeric filters."""
    expr = expr.strip()
    if ".." in expr:
        left, right = expr.split("..", 1)
        return parser(left) <= number <= parser(right)
    match = re.fullmatch(r"(>=|<=|>|<|=)?(.+)", expr)
    if not match:
        return False
    op, raw = match.group(1) or "=", match.group(2)
    value = parser(raw)
    return {">": number > value, "<": number < value, ">=": number >= value, "<=": number <= value, "=": number == value}[op]


def date_filter(date: datetime, expr: str) -> bool:
    """Evaluate named and range date filters."""
    today = datetime.now().date()
    value = expr.lower()
    if value == "today":
        return date.date() == today
    if value == "yesterday":
        return date.date() == today - timedelta(days=1)
    if value == "thisweek":
        return date.date() >= today - timedelta(days=today.weekday())
    if value == "thismonth":
        return date.year == today.year and date.month == today.month
    if ".." in value:
        left, right = value.split("..", 1)
        return datetime.fromisoformat(left).date() <= date.date() <= datetime.fromisoformat(right).date()
    try:
        return date.date() == datetime.fromisoformat(value).date()
    except ValueError:
        return False


def format_size(size: int) -> str:
    """Format byte count with explicit GB/MB units for file tables."""
    if size <= 0:
        return "0 B"
    if size >= 1024 ** 4:
        return f"{size / (1024 ** 4):,.2f} TB"
    if size >= 1024 ** 3:
        return f"{size / (1024 ** 3):,.2f} GB"
    if size >= 1024 ** 2:
        return f"{size / (1024 ** 2):,.2f} MB"
    if size >= 1024:
        return f"{size / 1024:,.2f} KB"
    return f"{size:,} B"


def format_time(timestamp: float) -> str:
    """Format timestamp for table rows."""
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def fit(text: str, width: int) -> str:
    """Fit ANSI-containing text approximately to width."""
    raw = strip_ansi(text)
    if len(raw) <= width:
        return text + " " * (width - len(raw))
    return text[: max(0, width - 1)] + "…"


def fit_plain(text: str, width: int) -> str:
    """Fit plain text to width."""
    if width <= 0:
        return ""
    return text[: width - 1] + "…" if len(text) > width else text.ljust(width)


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences."""
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)


def gradient_title(text: str, width: int) -> str:
    """Render a compact blue-to-gold title segment."""
    colors = ["\x1b[38;2;56;189;248m", "\x1b[38;2;34;211;238m", "\x1b[38;2;74;222;128m", "\x1b[38;2;251;191;36m"]
    chars = []
    padded = fit_plain(text, max(0, width))
    for i, ch in enumerate(padded):
        chars.append(colors[min(len(colors) - 1, int(i / max(1, len(padded)) * len(colors)))] + ch)
    return "".join(chars) + RESET


def spinner() -> str:
    """Return a time-based spinner glyph."""
    return "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(time.time() * 12) % 10]


def available_windows_drives() -> list[Path]:
    """Return existing Windows drive roots."""
    if os.name != "nt":
        return []
    roots = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        if root.exists():
            roots.append(root)
    return roots


def roots_from_drive_args(drives: list[str] | None) -> list[Path]:
    """Convert --drive arguments like C or D: to drive root paths."""
    roots: list[Path] = []
    for drive in drives or []:
        cleaned = drive.strip().rstrip("\\/")
        if len(cleaned) == 1:
            cleaned = f"{cleaned}:"
        root = Path(cleaned + "\\") if os.name == "nt" and cleaned.endswith(":") else Path(cleaned)
        roots.append(root.resolve() if root.exists() else root)
    return roots


def copy_text_to_clipboard(text: str) -> bool:
    """Copy text to the Windows clipboard using Win32 APIs."""
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        data = text + "\0"
        handle = kernel32.GlobalAlloc(0x0002, len(data) * 2)
        if not handle:
            return False
        locked = kernel32.GlobalLock(handle)
        if not locked:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(locked, data.encode("utf-16-le"), len(data) * 2)
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(13, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def recycle_path(path: str) -> tuple[bool, str]:
    """Send a file or folder to the Windows Recycle Bin without permanent fallback."""
    if os.name != "nt":
        return False, "Recycle Bin delete is only available on Windows"
    if not Path(path).exists():
        return False, "Path no longer exists"

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_bool),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    operation = SHFILEOPSTRUCTW()
    operation.wFunc = 0x0003
    operation.pFrom = str(Path(path)) + "\0\0"
    operation.fFlags = 0x0040 | 0x0010 | 0x0400
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result == 0 and not operation.fAnyOperationsAborted:
        return True, "Moved to Recycle Bin"
    return False, f"Recycle Bin operation failed with code {result}"


class ConfirmDeleteScreen(ModalScreen[bool]):
    """Confirmation dialog for safe Recycle Bin deletion."""

    DEFAULT_CSS = """
    ConfirmDeleteScreen {
        align: center middle;
    }
    #delete-dialog {
        width: 74;
        height: auto;
        border: tall $error;
        background: $surface;
        padding: 1 2;
    }
    #delete-title {
        text-style: bold;
        color: $error;
        margin-bottom: 1;
    }
    #delete-buttons {
        height: 3;
        align-horizontal: right;
        margin-top: 1;
    }
    """

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path

    def compose(self) -> ComposeResult:
        """Build the delete confirmation modal."""
        with Vertical(id="delete-dialog"):
            yield Label("Recycle selected item?", id="delete-title")
            yield Static(self.path)
            yield Static("The app will use the Windows Recycle Bin only. It will not permanently delete as a fallback.")
            with Horizontal(id="delete-buttons"):
                yield Button("Cancel", id="cancel-delete")
                yield Button("Recycle Bin", variant="error", id="confirm-delete")

    @on(Button.Pressed)
    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Return the delete decision."""
        self.dismiss(event.button.id == "confirm-delete")

    def key_escape(self, event) -> None:
        """Cancel deletion with Escape."""
        event.stop()
        self.dismiss(False)


class HelpScreen(ModalScreen[None]):
    """Keyboard and workflow help modal."""

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
    }
    #help-dialog {
        width: 94;
        height: auto;
        border: round $accent;
        background: $surface;
        padding: 1 2;
    }
    #help-title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    """

    def compose(self) -> ComposeResult:
        """Build the help modal."""
        yield Vertical(
            Label("PSEverything controls", id="help-title"),
            Static(
                "Type to search | Arrows move | Enter open | Delete recycle | Ctrl+F focus search | Ctrl+L clear\n"
                "F5 reindex | F6 sort | F9 filters | F10 drives | F11 preview | F12 export | Ctrl+H HTTP\n"
                "Buttons are focusable with Tab. Click or press Enter/Space on a focused button.\n"
                "Default launch scans C:\\ live and ranks biggest files first. Use --drive D or --all-drives to change scope."
            ),
            Button("Close", id="close-help", variant="primary"),
            id="help-dialog",
        )

    @on(Button.Pressed, "#close-help")
    def close_help(self) -> None:
        """Close the help modal."""
        self.dismiss(None)

    def key_escape(self, event) -> None:
        """Close help with Escape."""
        event.stop()
        self.dismiss(None)


class DrivePickerScreen(ModalScreen[list[Path] | None]):
    """Drive selection modal."""

    DEFAULT_CSS = """
    DrivePickerScreen {
        align: center middle;
    }
    #drive-dialog {
        width: 72;
        height: auto;
        border: round $accent;
        background: $surface;
        padding: 1 2;
    }
    #drive-buttons {
        height: auto;
        margin-top: 1;
    }
    """

    def compose(self) -> ComposeResult:
        """Build drive buttons from mounted Windows drives."""
        drives = available_windows_drives() or [Path.cwd()]
        with Vertical(id="drive-dialog"):
            yield Label("Choose a drive to scan live")
            yield Static("Selecting a drive starts a new live biggest-first scan.")
            with Horizontal(id="drive-buttons"):
                for drive in drives:
                    yield Button(str(drive), id=f"drive-{str(drive).replace(':', '').replace(chr(92), '')}")
                yield Button("Cancel", id="cancel-drive")

    @on(Button.Pressed)
    def choose_drive(self, event: Button.Pressed) -> None:
        """Return the selected drive root."""
        if event.button.id == "cancel-drive":
            self.dismiss(None)
            return
        label = str(event.button.label)
        self.dismiss([Path(label)])

    def key_escape(self, event) -> None:
        """Close drive picker with Escape."""
        event.stop()
        self.dismiss(None)


if TextualApp is not None:

    class SearchInput(Input):
        """Search input that keeps Up/Down dedicated to result navigation."""

        def key_up(self, event) -> None:
            """Move file selection up instead of moving inside input history."""
            event.stop()
            self.app.action_cursor_up()

        def key_down(self, event) -> None:
            """Move file selection down instead of moving inside input history."""
            event.stop()
            self.app.action_cursor_down()

    class EverythingTextualApp(TextualApp):
        """Textual UI for PSEverything."""

        CSS = """
        Screen {
            background: #08111f;
        }
        #app-title {
            height: 1;
            background: #020617;
            color: #e2e8f0;
            text-style: bold;
            padding: 0 1;
        }
        #topbar {
            height: 3;
            background: #111827;
            padding: 0 1;
        }
        #search {
            width: 1fr;
            height: 3;
            margin: 0;
        }
        #actions {
            height: 3;
            background: #0f172a;
            padding: 0 1;
        }
        Button {
            min-width: 8;
            margin: 0 1 0 0;
        }
        #btn-parent, #btn-filter, #btn-http {
            min-width: 7;
        }
        #main {
            height: 1fr;
        }
        #results {
            width: 1fr;
            height: 1fr;
        }
        #preview {
            width: 34;
            min-width: 24;
            border-left: solid #334155;
            padding: 1;
            color: #cbd5e1;
        }
        #status {
            height: 1;
            background: #1e293b;
            color: #e2e8f0;
            padding: 0 1;
        }
        """

        BINDINGS = [
            Binding("up", "cursor_up", "Up", show=False),
            Binding("down", "cursor_down", "Down", show=False),
            Binding("ctrl+f", "focus_search", "Search", show=True),
            Binding("f1", "help", "Help", show=True),
            Binding("f5", "reindex", "Reindex", show=True),
            Binding("f6", "cycle_sort", "Sort", show=True),
            Binding("f9", "cycle_filter", "Filter", show=True),
            Binding("f10", "pick_drive", "Drives", show=True),
            Binding("f11", "toggle_preview", "Preview", show=True),
            Binding("f12", "export", "Export", show=True),
            Binding("delete", "delete_selected", "Delete", show=True),
            Binding("enter", "open_selected", "Open", show=True),
            Binding("ctrl+l", "clear_query", "Clear", show=True),
            Binding("ctrl+h", "toggle_http", "HTTP", show=True),
            Binding("ctrl+s", "bookmark", "Bookmark", show=True),
            Binding("ctrl+p", "parent_scope", "Parent", show=False),
            Binding("escape", "quit", "Quit", show=True),
        ]

        def __init__(self, roots: list[Path] | None = None, store_root: Path | None = None) -> None:
            super().__init__()
            self.store = Store(store_root)
            self.status_queue: queue.Queue[str] = queue.Queue()
            self.indexer = Indexer(self.store, self.status_queue)
            self.search = SearchEngine()
            self.roots = roots
            self.search_text = ""
            self.sort_mode = "size_desc"
            self.filter_index = 0
            self.regex = False
            self.case = False
            self.preview_visible = True
            self.results: list[Entry] = []
            self.total = 0
            self.http: HttpSearchServer | None = None
            self.message = "Ready"
            self.last_signature: tuple = ()

        def compose(self) -> ComposeResult:
            """Build the Textual layout."""
            yield Static("PSEverything - live drive scan, biggest files first | Ctrl+F search | Up/Down navigate | Delete recycle | F1 help", id="app-title")
            with Horizontal(id="topbar"):
                yield SearchInput(id="search")
                yield Button("Help", id="btn-help")
            with Horizontal(id="actions"):
                yield Button("Open", id="btn-open", variant="primary")
                yield Button("Parent", id="btn-parent")
                yield Button("Copy", id="btn-copy")
                yield Button("Delete", id="btn-delete", variant="error")
                yield Button("Filter", id="btn-filter")
                yield Button("Drive", id="btn-drives")
                yield Button("Sort", id="btn-sort")
                yield Button("HTTP", id="btn-http")
            with Horizontal(id="main"):
                yield DataTable(id="results", cursor_type="row", zebra_stripes=True)
                yield Static("Preview", id="preview")
            yield Static("Starting", id="status")

        def on_mount(self) -> None:
            """Initialize table columns, timers, and live scan."""
            table = self.query_one("#results", DataTable)
            table.add_columns("Name", "Path", "Size", "Date Modified", "Type")
            table.focus()
            self.indexer.start(self.roots)
            roots_text = ", ".join(str(p) for p in (self.roots or self.indexer.default_roots()))
            self.message = f"Scanning live: {roots_text}"
            self.set_interval(0.25, self.drain_status)
            self.set_interval(0.5, self.refresh_results)
            self.refresh_results()

        def drain_status(self) -> None:
            """Drain indexer status messages into the status bar."""
            while True:
                try:
                    self.message = self.status_queue.get_nowait()
                except queue.Empty:
                    break
            self.update_status()

        def refresh_results(self) -> None:
            """Refresh the results table from the current live index."""
            entries = self.indexer.snapshot()
            results, total = self.search.search(
                entries,
                self.search_text,
                regex=self.regex,
                case=self.case,
                sort=self.sort_mode,
                limit=int(self.store.settings.get("max_results", 1000000)),
                bookmarks=self.store.bookmarks,
            )
            self.results = results
            self.total = total
            top_keys = tuple((e.path, e.size, e.modified) for e in results[:2000])
            signature = (self.search_text, self.sort_mode, self.regex, self.case, len(entries), total, top_keys[:50])
            if signature != self.last_signature:
                try:
                    self.populate_table(results[:2000])
                except Exception:
                    return
                self.last_signature = signature
            self.update_preview()
            self.update_status()

        def populate_table(self, results: list[Entry]) -> None:
            """Populate the visible table rows."""
            table = self.query_one("#results", DataTable)
            table.clear()
            for entry in results:
                table.add_row(
                    entry.name,
                    entry.parent,
                    format_size(entry.size),
                    format_time(entry.modified),
                    "Folder" if entry.is_dir else entry.ext.lstrip(".") or "file",
                    key=entry.path,
                )

        def selected_entry(self) -> Entry | None:
            """Return the entry selected in the table."""
            table = self.query_one("#results", DataTable)
            if not self.results or table.cursor_row < 0:
                return None
            index = min(table.cursor_row, len(self.results) - 1)
            return self.results[index]

        def move_table_cursor(self, delta: int) -> None:
            """Focus the results table and move the selected file row exactly one step."""
            table = self.query_one("#results", DataTable)
            if table.row_count == 0:
                self.message = "No files visible yet - wait for scan or change search"
                self.update_status()
                return
            next_row = max(0, min(table.row_count - 1, table.cursor_row + delta))
            table.focus()
            table.move_cursor(row=next_row, animate=False, scroll=True)
            self.update_preview()

        def action_cursor_up(self) -> None:
            """Move selection up in the file table."""
            self.move_table_cursor(-1)

        def action_cursor_down(self) -> None:
            """Move selection down in the file table."""
            self.move_table_cursor(1)

        def key_up(self) -> None:
            """Always navigate files with the Up arrow."""
            self.action_cursor_up()

        def key_down(self) -> None:
            """Always navigate files with the Down arrow."""
            self.action_cursor_down()

        def update_preview(self) -> None:
            """Update the preview panel for the current selection."""
            try:
                preview = self.query_one("#preview", Static)
            except Exception:
                return
            preview.display = self.preview_visible
            if not self.preview_visible:
                return
            entry = self.selected_entry()
            if not entry:
                preview.update("No selection\n\nType to search or wait for the live drive scan.")
                return
            preview.update("\n".join(build_preview_lines(entry, width=60, height=28)))

        def update_status(self) -> None:
            """Update the bottom status bar."""
            try:
                status = self.query_one("#status", Static)
            except Exception:
                return
            http = f"HTTP:{self.http.port}" if self.http else "HTTP:off"
            modes = []
            if self.regex:
                modes.append("REGEX")
            if self.case:
                modes.append("CASE")
            mode_text = ",".join(modes) or "normal"
            visible = min(len(self.results), 2000)
            status.update(
                f"{http} | {mode_text} | sort:{self.sort_mode} | indexed:{len(self.indexer.entries):,} | "
                f"matches:{self.total:,} | table:{visible:,} | {self.message}"
            )

        @on(Input.Changed, "#search")
        def on_search_changed(self, event: Input.Changed) -> None:
            """Apply search text changes immediately."""
            self.search_text = event.value
            self.refresh_results()

        @on(DataTable.RowSelected, "#results")
        def on_row_selected(self, _event: DataTable.RowSelected) -> None:
            """Open selected rows on double-enter style selection."""
            self.action_open_selected()

        @on(DataTable.RowHighlighted, "#results")
        def on_row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
            """Refresh preview when the highlighted row changes."""
            self.update_preview()

        @on(Button.Pressed)
        def on_button_pressed(self, event: Button.Pressed) -> None:
            """Dispatch action buttons."""
            actions = {
                "btn-help": self.action_help,
                "btn-open": self.action_open_selected,
                "btn-parent": self.action_parent_scope,
                "btn-copy": self.action_copy_path,
                "btn-delete": self.action_delete_selected,
                "btn-filter": self.action_cycle_filter,
                "btn-drives": self.action_pick_drive,
                "btn-sort": self.action_cycle_sort,
                "btn-http": self.action_toggle_http,
            }
            action = actions.get(event.button.id or "")
            if action:
                action()

        def action_focus_search(self) -> None:
            """Focus the search input."""
            self.set_focus(self.query_one("#search", Input))

        def key_ctrl_f(self) -> None:
            """Focus search for terminals that bypass binding dispatch."""
            self.action_focus_search()

        def action_clear_query(self) -> None:
            """Clear the search query."""
            self.query_one("#search", Input).value = ""
            self.search_text = ""
            self.refresh_results()

        def action_help(self) -> None:
            """Show help modal."""
            self.push_screen(HelpScreen())

        def action_reindex(self) -> None:
            """Restart live indexing."""
            self.indexer.stop.set()
            self.indexer = Indexer(self.store, self.status_queue)
            self.indexer.start(self.roots)
            self.message = "Reindex started"
            self.refresh_results()

        def action_cycle_sort(self) -> None:
            """Cycle table sort modes."""
            modes = ["size_desc", "size_asc", "name_asc", "name_desc", "path_asc", "path_desc", "dm_desc", "relevance", "runcount_desc"]
            self.sort_mode = modes[(modes.index(self.sort_mode) + 1) % len(modes)] if self.sort_mode in modes else "size_desc"
            self.message = f"Sort: {self.sort_mode}"
            self.refresh_results()

        def action_cycle_filter(self) -> None:
            """Cycle common filters."""
            self.filter_index = (self.filter_index + 1) % len(QUICK_FILTERS)
            name, query_text = QUICK_FILTERS[self.filter_index]
            self.query_one("#search", Input).value = query_text
            self.search_text = query_text
            self.message = f"Filter: {name}"
            self.refresh_results()

        def action_pick_drive(self) -> None:
            """Open drive picker modal."""
            self.push_screen(DrivePickerScreen(), self.apply_drive_selection)

        def apply_drive_selection(self, roots: list[Path] | None) -> None:
            """Start scanning the selected drive roots."""
            if not roots:
                return
            self.roots = roots
            self.store.settings["roots"] = [str(root) for root in roots]
            self.action_reindex()

        def action_toggle_preview(self) -> None:
            """Toggle preview panel visibility."""
            self.preview_visible = not self.preview_visible
            self.update_preview()

        def action_toggle_http(self) -> None:
            """Toggle localhost HTTP search."""
            if self.http:
                self.http.stop()
                self.http = None
                self.message = "HTTP stopped"
            else:
                try:
                    self.http = HttpSearchServer(self, self.store.settings.get("http_port", 8876))
                    self.message = self.http.start()
                except OSError as exc:
                    self.http = None
                    self.message = f"HTTP failed: {exc}"
            self.update_status()

        def action_bookmark(self) -> None:
            """Bookmark the selected entry or current query."""
            entry = self.selected_entry()
            self.store.bookmarks.append({
                "name": entry.name if entry else self.search_text,
                "path": entry.path if entry else "",
                "query": self.search_text,
                "created": datetime.now().isoformat(),
            })
            self.store.save()
            self.message = "Bookmark saved"

        def action_parent_scope(self) -> None:
            """Search within the selected item's parent path."""
            entry = self.selected_entry()
            if not entry:
                return
            query_text = f'parent:"{entry.parent}"'
            self.query_one("#search", Input).value = query_text
            self.search_text = query_text
            self.refresh_results()

        def action_copy_path(self) -> None:
            """Copy selected path to clipboard."""
            entry = self.selected_entry()
            if not entry:
                self.message = "Nothing selected"
                return
            self.message = "Path copied" if copy_text_to_clipboard(entry.path) else "Clipboard unavailable"
            self.update_status()

        def action_open_selected(self) -> None:
            """Open selected file or folder."""
            entry = self.selected_entry()
            if not entry:
                return
            self.store.run_counts[entry.path] = self.store.run_counts.get(entry.path, 0) + 1
            self.store.save()
            try:
                os.startfile(entry.path)  # type: ignore[attr-defined]
                self.message = f"Opened {entry.name}"
            except Exception as exc:
                self.message = f"Open failed: {exc}"
            self.update_status()

        def action_delete_selected(self) -> None:
            """Confirm and recycle the selected item."""
            entry = self.selected_entry()
            if not entry:
                self.message = "Nothing selected"
                self.update_status()
                return
            self.push_screen(ConfirmDeleteScreen(entry.path), lambda confirmed: self.finish_delete(entry, confirmed))

        def finish_delete(self, entry: Entry, confirmed: bool) -> None:
            """Recycle after confirmation and update index."""
            if not confirmed:
                self.message = "Delete cancelled"
                self.update_status()
                return
            ok, msg = recycle_path(entry.path)
            self.message = msg
            if ok:
                with self.indexer.lock:
                    self.indexer.entries = [item for item in self.indexer.entries if item.path != entry.path]
                self.refresh_results()
            else:
                self.update_status()

        def action_export(self) -> None:
            """Export current result set to CSV."""
            path = self.store.root / f"export_{datetime.now():%Y%m%d_%H%M%S}.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["name", "path", "size", "modified"])
                writer.writeheader()
                for entry in self.results:
                    writer.writerow({"name": entry.name, "path": entry.path, "size": entry.size, "modified": datetime.fromtimestamp(entry.modified).isoformat()})
            self.message = f"Exported {len(self.results):,} rows to {path}"
            self.update_status()

        def action_quit(self) -> None:
            """Persist state and quit."""
            if self.http:
                self.http.stop()
            self.indexer.stop.set()
            self.store.save()
            self.exit()

else:

    class EverythingTextualApp:
        """Fallback used only when Textual is not installed."""

        def __init__(self, *_args, **_kwargs) -> None:
            raise RuntimeError("Textual is not installed. Run: python -m pip install -r requirements.txt")


def build_preview_lines(entry: Entry, width: int, height: int) -> list[str]:
    """Build preview text for the Textual preview pane."""
    path = Path(entry.path)
    lines = [
        entry.name,
        entry.path,
        f"Size: {format_size(entry.size)}",
        f"Modified: {format_time(entry.modified)}",
        f"Type: {'Folder' if entry.is_dir else entry.ext or 'file'}",
        "",
    ]
    if entry.is_dir:
        try:
            lines.extend(f"↳ {child.name}" for child in list(path.iterdir())[: max(0, height - len(lines))])
        except OSError as exc:
            lines.append(f"Cannot read folder: {exc}")
    elif entry.size <= 1_000_000 and entry.ext in TYPE_MACROS["code"].union(TYPE_MACROS["doc"]):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines.extend(line.rstrip("\n") for _, line in zip(range(max(0, height - len(lines))), handle))
        except OSError as exc:
            lines.append(f"Preview failed: {exc}")
    else:
        try:
            data = path.read_bytes()[:256]
            for i in range(0, len(data), 16):
                lines.append(f"{i:08X}  " + " ".join(f"{b:02X}" for b in data[i:i + 16]))
        except OSError as exc:
            lines.append(f"Hex failed: {exc}")
    return [fit_plain(line, width) for line in lines[:height]]


def run_self_test() -> int:
    """Run deterministic smoke tests."""
    with tempfile.TemporaryDirectory(prefix="pseverything_py_") as tmp:
        root = Path(tmp) / "tree"
        root.mkdir()
        (root / "alpha.txt").write_text("alpha", encoding="utf-8")
        (root / "beta.py").write_text("print('beta')", encoding="utf-8")
        (root / "media").mkdir()
        (root / "media" / "song.mp3").write_bytes(b"music")
        app = App([root], Path(tmp) / "store")
        app.indexer.rebuild([root])
        entries = app.indexer.snapshot()
        checks = []
        checks.append(("index", len(entries) >= 4))
        checks.append(("search ext", app.search.search(entries, "ext:py")[1] == 1))
        checks.append(("search or", app.search.search(entries, "alpha | beta")[1] == 2))
        checks.append(("search not", app.search.search(entries, "!ext:mp3")[1] >= 3))
        checks.append(("search type", app.search.search(entries, "type:audio")[1] == 1))
        checks.append(("search size", app.search.search(entries, "size:>1b")[1] >= 3))
        checks.append(("regex", app.search.search(entries, r".*\.py$", regex=True)[1] == 1))
        app.refresh(True)
        checks.append(("default biggest first", app.tab.sort == "size_desc" and bool(app.tab.results) and app.tab.results[0].size >= app.tab.results[-1].size))
        checks.append(("explicit size units", format_size(1024**3) == "1.00 GB" and format_size(2 * 1024**2) == "2.00 MB"))
        frame = app.renderer.compose(app)
        checks.append(("render", "PSEverything" in strip_ansi(frame) and "alpha" in strip_ansi(frame)))
        app.handle_key("f1")
        help_frame = strip_ansi(app.renderer.compose(app))
        checks.append(("help overlay", app.show_help and "PSEverything Navigation" in help_frame))
        app.handle_key("f1")
        app.handle_key("f9")
        checks.append(("quick filter", app.tab.query == "type:audio"))
        app.handle_key("ctrl_l")
        checks.append(("clear query", app.tab.query == ""))
        app.handle_key("ctrl_n")
        app.handle_key("left")
        checks.append(("tab navigation", len(app.tabs) == 2 and app.active_tab == 0))
        app.handle_key("j")
        checks.append(("vim movement", app.tab.selected >= 0))
        port = free_port()
        app.http = HttpSearchServer(app, port)
        app.http.start()
        try:
            import urllib.request

            body = urllib.request.urlopen(f"http://127.0.0.1:{port}/search?q=py", timeout=3).read().decode("utf-8")
            checks.append(("http", "beta.py" in body))
        finally:
            app.http.stop()
        app.store.save()
        app.store.save_index(entries)
        checks.append(("persistence", len(Store(Path(tmp) / "store").load_index()) >= 4))
        if TextualApp is not None:
            async def textual_smoke() -> bool:
                textual_store = Path(tmp) / "textual-store"
                Store(textual_store).save_json("settings.json", {"default_sort": "size_asc", "max_results": 1000000, "http_port": 8876, "roots": []})
                textual_app = EverythingTextualApp([root], textual_store)
                async with textual_app.run_test(size=(80, 24)) as pilot:
                    await pilot.pause(0.2)
                    starts_biggest = textual_app.sort_mode == "size_desc"
                    await pilot.press("f1")
                    await pilot.pause(0.1)
                    has_help = textual_app.screen_stack[-1].__class__.__name__ == "HelpScreen"
                    await pilot.press("escape")
                    await pilot.press("ctrl+f")
                    search_input = textual_app.query_one("#search", Input)
                    focused_search = search_input.has_focus
                    await pilot.press("a", "l", "p", "h", "a")
                    await pilot.pause(0.2)
                    has_rows = textual_app.query_one("#results", DataTable).row_count > 0
                    await pilot.press("ctrl+l")
                    await pilot.pause(0.2)
                    table = textual_app.query_one("#results", DataTable)
                    start_row = table.cursor_row
                    search_still_routes_arrows = textual_app.query_one("#search", Input).has_focus
                    await pilot.press("down")
                    await pilot.pause(0.1)
                    moved_down = table.cursor_row == min(table.row_count - 1, start_row + 1)
                    await pilot.press("up")
                    await pilot.pause(0.1)
                    moved_up = table.cursor_row == start_row
                    await pilot.press("f6")
                    sort_changed = textual_app.sort_mode != "size_desc"
                    return starts_biggest and has_help and focused_search and has_rows and search_still_routes_arrows and moved_down and moved_up and table.has_focus and sort_changed

            checks.append(("textual smoke", asyncio.run(textual_smoke())))
        failed = [name for name, ok in checks if not ok]
        for name, ok in checks:
            print(("PASS" if ok else "FAIL"), name)
        return 1 if failed else 0


def free_port() -> int:
    """Return an available localhost port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main(argv: list[str] | None = None) -> int:
    """Program entrypoint."""
    parser = argparse.ArgumentParser(description="PSEverything Python TUI")
    parser.add_argument("--root", action="append", help="Root to index. Can be passed multiple times.")
    parser.add_argument("--drive", action="append", help="Windows drive to index, for example C or D:. Can be passed multiple times.")
    parser.add_argument("--all-drives", action="store_true", help="Index every currently mounted Windows drive.")
    parser.add_argument("--self-test", action="store_true", help="Run non-interactive verification.")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test()
    if TextualApp is None:
        print("Textual is required for the TUI. Run: python -m pip install -r requirements.txt", file=sys.stderr)
        return 2
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    roots = [Path(p).resolve() for p in args.root] if args.root else []
    roots.extend(roots_from_drive_args(args.drive))
    if args.all_drives:
        roots.extend(available_windows_drives())
    roots = list(dict.fromkeys(roots))
    if not roots:
        roots = None
    EverythingTextualApp(roots).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
