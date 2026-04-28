from __future__ import annotations

import fnmatch
import re
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Iterable

from .models import FileRecord, TYPE_GROUPS


@dataclass(slots=True)
class SearchOptions:
    regex: bool = False
    case_sensitive: bool = False
    sort_mode: str = "size_desc"
    limit: int = 100_000
    bookmarks: list[dict] | None = None


class RegexCache:
    def __init__(self, limit: int = 256) -> None:
        self.limit = limit
        self.items: OrderedDict[tuple[str, int], re.Pattern[str]] = OrderedDict()

    def get(self, pattern: str, flags: int) -> re.Pattern[str]:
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
    def __init__(self) -> None:
        self.regex_cache = RegexCache()

    def search(self, entries: Iterable[FileRecord], query: str, options: SearchOptions | None = None) -> tuple[list[FileRecord], int]:
        options = options or SearchOptions()
        bookmarks = options.bookmarks or []
        records = list(entries)
        if options.regex and query:
            flags = 0 if options.case_sensitive else re.IGNORECASE
            try:
                pattern = self.regex_cache.get(query, flags)
            except re.error:
                return [], 0
            matched = [self.score(entry, query) for entry in records if pattern.search(entry.path)]
        elif "dupe:" in query.lower():
            matched = self.find_duplicates(records, query)
        else:
            groups = self.parse_or_groups(query)
            matched = [
                self.score(entry, query)
                for entry in records
                if self.match_groups(entry, groups, options.case_sensitive, bookmarks)
            ]
        total = len(matched)
        return self.sort(matched, options.sort_mode)[: options.limit], total

    def parse_or_groups(self, query: str) -> list[list[tuple[bool, str]]]:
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
        if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
            return token[1:-1].replace('\\"', '"')
        return token

    def match_groups(self, entry: FileRecord, groups: list[list[tuple[bool, str]]], case_sensitive: bool, bookmarks: list[dict]) -> bool:
        for group in groups:
            ok = True
            for negated, token in group:
                hit = self.match_token(entry, token, case_sensitive, bookmarks)
                if negated:
                    hit = not hit
                if not hit:
                    ok = False
                    break
            if ok:
                return True
        return False

    def match_token(self, entry: FileRecord, token: str, case_sensitive: bool, bookmarks: list[dict]) -> bool:
        key, sep, value = token.partition(":")
        if sep and key.lower() in {
            "path",
            "name",
            "ext",
            "type",
            "size",
            "dm",
            "dc",
            "da",
            "attrib",
            "empty",
            "dupe",
            "parent",
            "root",
            "depth",
            "childcount",
            "runcount",
            "bookmark",
        }:
            return self.match_modifier(entry, key.lower(), value, case_sensitive, bookmarks)
        return match_text(entry.name, token, case_sensitive)

    def match_modifier(self, entry: FileRecord, key: str, value: str, case_sensitive: bool, bookmarks: list[dict]) -> bool:
        if key == "path":
            return match_text(entry.path, value, case_sensitive)
        if key == "name":
            return match_text(entry.name, value, case_sensitive)
        if key == "ext":
            return entry.ext.lstrip(".").lower() == value.lower().lstrip(".")
        if key == "type":
            low = value.lower()
            if low in {"folder", "dir", "directory"}:
                return entry.is_dir
            return entry.ext.lower() in TYPE_GROUPS.get(low, set())
        if key == "size":
            return number_filter(entry.size, value, parse_size)
        if key in {"dm", "dc", "da"}:
            timestamp = {"dm": entry.modified, "dc": entry.created, "da": entry.accessed}[key]
            return date_filter(datetime.fromtimestamp(timestamp), value)
        if key == "attrib":
            return attrib_filter(entry, value)
        if key == "empty":
            value = value.lower() if value else "true"
            is_empty = entry.size == 0 or (entry.is_dir and entry.child_count == 0)
            return is_empty if value in {"1", "true", "yes"} else not is_empty
        if key == "dupe":
            return True
        if key == "parent":
            return match_text(entry.parent, value, case_sensitive)
        if key == "root":
            target = value.lower().rstrip("\\/")
            return entry.root.lower().rstrip("\\/").startswith(target) or entry.drive.lower().rstrip("\\/") == target
        if key == "depth":
            return number_filter(entry.depth, value, int)
        if key == "childcount":
            return entry.child_count >= 0 and number_filter(entry.child_count, value, int)
        if key == "runcount":
            return number_filter(entry.run_count, value, int)
        if key == "bookmark":
            return any(bookmark.get("path") == entry.path or bookmark.get("query", "").lower() in entry.path.lower() for bookmark in bookmarks)
        return False

    def find_duplicates(self, entries: Iterable[FileRecord], query: str) -> list[FileRecord]:
        by_name: dict[str, list[FileRecord]] = defaultdict(list)
        for entry in entries:
            by_name[entry.name.lower()].append(entry)
        matched: list[FileRecord] = []
        for group in by_name.values():
            if len(group) > 1:
                matched.extend(self.score(item, query) for item in group)
        return matched

    @staticmethod
    def score(entry: FileRecord, query: str) -> FileRecord:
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
    def sort(entries: list[FileRecord], mode: str) -> list[FileRecord]:
        reverse_modes = {"name_desc", "path_desc", "size_desc", "modified_desc", "created_desc", "accessed_desc", "ext_desc", "runcount_desc", "relevance"}
        key_map: dict[str, Callable[[FileRecord], object]] = {
            "name_asc": lambda e: (e.name.lower(), e.path.lower()),
            "name_desc": lambda e: (e.name.lower(), e.path.lower()),
            "path_asc": lambda e: e.path.lower(),
            "path_desc": lambda e: e.path.lower(),
            "size_asc": lambda e: e.size,
            "size_desc": lambda e: e.size,
            "modified_asc": lambda e: e.modified,
            "modified_desc": lambda e: e.modified,
            "dm_asc": lambda e: e.modified,
            "dm_desc": lambda e: e.modified,
            "created_asc": lambda e: e.created,
            "created_desc": lambda e: e.created,
            "accessed_asc": lambda e: e.accessed,
            "accessed_desc": lambda e: e.accessed,
            "ext_asc": lambda e: (e.ext, e.name.lower()),
            "ext_desc": lambda e: (e.ext, e.name.lower()),
            "runcount_desc": lambda e: e.run_count,
            "relevance": lambda e: (e.relevance, e.size, e.name.lower()),
        }
        key = key_map.get(mode, key_map["size_desc"])
        return sorted(entries, key=key, reverse=mode in reverse_modes)


def parse_size(value: str) -> int:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(b|kb|mb|gb|tb)?", value.strip().lower())
    if not match:
        raise ValueError(f"Unsupported size value: {value}")
    number = float(match.group(1))
    unit = match.group(2) or "b"
    scale = {"b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3, "tb": 1024 ** 4}[unit]
    return int(number * scale)


def number_filter(number: int, expr: str, parser: Callable[[str], int]) -> bool:
    expr = expr.strip()
    try:
        if ".." in expr:
            left, right = expr.split("..", 1)
            return parser(left) <= number <= parser(right)
        match = re.fullmatch(r"(>=|<=|>|<|=)?(.+)", expr)
        if not match:
            return False
        op, raw = match.group(1) or "=", match.group(2)
        value = parser(raw)
    except ValueError:
        return False
    return {">": number > value, "<": number < value, ">=": number >= value, "<=": number <= value, "=": number == value}[op]


def date_filter(value: datetime, expr: str) -> bool:
    text = expr.strip().lower()
    target = value.date()
    if ".." in text:
        left, right = text.split("..", 1)
        start = parse_date_token(left)
        end = parse_date_token(right)
        return start <= target <= end
    match = re.fullmatch(r"(>=|<=|>|<|=)?(.+)", text)
    if not match:
        return False
    op = match.group(1) or "="
    raw = match.group(2)
    day = parse_date_token(raw)
    return {">": target > day, "<": target < day, ">=": target >= day, "<=": target <= day, "=": target == day}[op]


def parse_date_token(token: str) -> date:
    today = datetime.now().date()
    text = token.strip().lower()
    if text == "today":
        return today
    if text == "yesterday":
        return today - timedelta(days=1)
    if text == "thisweek":
        return today - timedelta(days=today.weekday())
    if text == "thismonth":
        return today.replace(day=1)
    return datetime.fromisoformat(text).date()


def match_text(text: str, token: str, case_sensitive: bool) -> bool:
    haystack = text if case_sensitive else text.lower()
    needle = token if case_sensitive else token.lower()
    if "*" in needle or "?" in needle:
        return fnmatch.fnmatchcase(haystack, needle)
    return needle in haystack


def attrib_filter(entry: FileRecord, value: str) -> bool:
    wanted = {part.strip().upper() for part in value.split(",") if part.strip()}
    if not wanted:
        return False
    checks = {
        "H": entry.hidden,
        "S": entry.system,
        "R": entry.readonly,
        "D": entry.is_dir,
        "A": entry.archived,
    }
    return all(checks.get(flag, False) for flag in wanted)
