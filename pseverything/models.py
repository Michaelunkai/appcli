from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


TYPE_GROUPS: dict[str, set[str]] = {
    "audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff"},
    "doc": {".txt", ".md", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"},
    "code": {".py", ".ps1", ".psm1", ".json", ".js", ".ts", ".tsx", ".html", ".css", ".md", ".yml", ".yaml", ".toml"},
    "exe": {".exe", ".msi", ".cmd", ".bat", ".ps1"},
    "archive": {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2"},
}


@dataclass(slots=True)
class FileRecord:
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
    root: str
    depth: int
    hidden: bool = False
    system: bool = False
    readonly: bool = False
    archived: bool = False
    child_count: int = -1
    run_count: int = 0
    relevance: int = 0

    @classmethod
    def from_path(cls, path: Path, scan_root: Path, run_count: int = 0) -> "FileRecord":
        stat = path.stat()
        is_dir = path.is_dir()
        attrs = int(getattr(stat, "st_file_attributes", 0))
        try:
            rel = path.relative_to(scan_root)
            depth = len(rel.parts)
        except ValueError:
            depth = len(path.parts)
        child_count = -1
        if is_dir:
            try:
                child_count = sum(1 for _ in path.iterdir())
            except OSError:
                child_count = -1
        return cls(
            path=str(path),
            name=path.name or str(path),
            parent=str(path.parent),
            size=0 if is_dir else int(stat.st_size),
            modified=float(stat.st_mtime),
            created=float(stat.st_ctime),
            accessed=float(stat.st_atime),
            is_dir=is_dir,
            ext="" if is_dir else path.suffix.lower(),
            drive=path.anchor.rstrip("\\/"),
            root=str(scan_root),
            depth=depth,
            hidden=path.name.startswith(".") or bool(attrs & 0x2),
            system=bool(attrs & 0x4),
            readonly=bool(attrs & 0x1),
            archived=bool(attrs & 0x20),
            child_count=child_count,
            run_count=run_count,
        )

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, payload: dict) -> "FileRecord":
        return cls(**payload)


@dataclass(slots=True)
class ScanError:
    path: str
    message: str


@dataclass(slots=True)
class ScanState:
    roots: list[str] = field(default_factory=list)
    current_root: str = ""
    indexed_count: int = 0
    indexing: bool = False
    last_batch_count: int = 0
    last_message: str = ""
    started_at: float = 0.0
    errors: list[ScanError] = field(default_factory=list)


@dataclass(slots=True)
class Settings:
    theme: str = "dark"
    max_results: int = 100_000
    table_cap: int = 5_000
    http_port: int = 8876
    roots: list[str] = field(default_factory=list)
    recent_roots: list[str] = field(default_factory=list)
    recent_searches: list[str] = field(default_factory=list)
    bookmarks: list[dict] = field(default_factory=list)
    saved_filters: list[str] = field(default_factory=list)
    run_counts: dict[str, int] = field(default_factory=dict)
    include_hidden: bool = True
    include_system: bool = True
    preview_enabled: bool = True
    exclude_names: list[str] = field(
        default_factory=lambda: ["$Recycle.Bin", "System Volume Information", "__pycache__", ".git", ".venv", "node_modules"]
    )

    @classmethod
    def from_dict(cls, payload: dict | None) -> "Settings":
        payload = payload or {}
        base = cls()
        data = asdict(base)
        valid = set(data)
        data.update({key: value for key, value in payload.items() if key in valid})
        return cls(**data)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class ResultRow:
    path: str
    name: str
    path_text: str
    size_text: str
    modified_text: str
    type_text: str


@dataclass(slots=True)
class UIState:
    query: str = ""
    regex: bool = False
    case_sensitive: bool = False
    sort_mode: str = "size_desc"
    preview_requested: bool = True
    selected_paths: set[str] = field(default_factory=set)
    message: str = "Ready"


def format_size(size: int) -> str:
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


def format_timestamp(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def type_label(record: FileRecord) -> str:
    if record.is_dir:
        return "Folder"
    ext = record.ext.lstrip(".")
    return ext or "file"
