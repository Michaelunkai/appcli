from __future__ import annotations

import queue
import time
from pathlib import Path

from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, Static

from .fileops import copy_paths, open_path, recycle_paths, rename_path, reveal_path
from .http import HTTPSearchServer
from .indexer import Indexer, available_windows_drives
from .models import FileRecord, ResultRow, UIState, format_size, format_timestamp, type_label
from .search import SearchEngine, SearchOptions
from .store import Store


QUICK_FILTERS: list[tuple[str, str]] = [
    ("All", ""),
    ("Audio", "type:audio"),
    ("Video", "type:video"),
    ("Images", "type:image"),
    ("Docs", "type:doc"),
    ("Code", "type:code"),
    ("Exes", "type:exe"),
    ("Archives", "type:archive"),
    ("Empty", "empty:true"),
]

SORT_MODES = [
    "size_desc",
    "size_asc",
    "name_asc",
    "name_desc",
    "path_asc",
    "path_desc",
    "modified_desc",
    "created_desc",
    "accessed_desc",
    "ext_asc",
    "runcount_desc",
    "relevance",
]


class SearchInput(Input):
    def key_up(self, event: events.Key) -> None:
        event.stop()
        self.app.action_cursor_up()

    def key_down(self, event: events.Key) -> None:
        event.stop()
        self.app.action_cursor_down()

    def key_pageup(self, event: events.Key) -> None:
        event.stop()
        self.app.action_page_up()

    def key_pagedown(self, event: events.Key) -> None:
        event.stop()
        self.app.action_page_down()

    def key_home(self, event: events.Key) -> None:
        event.stop()
        self.app.action_go_home()

    def key_end(self, event: events.Key) -> None:
        event.stop()
        self.app.action_go_end()

    def key_enter(self, event: events.Key) -> None:
        event.stop()
        self.app.action_open_selected()

    def key_escape(self, event: events.Key) -> None:
        event.stop()
        self.app.action_escape_focus()


class ResultsTable(DataTable):
    def key_up(self, event: events.Key) -> None:
        event.stop()
        self.app.action_cursor_up()

    def key_down(self, event: events.Key) -> None:
        event.stop()
        self.app.action_cursor_down()

    def key_pageup(self, event: events.Key) -> None:
        event.stop()
        self.app.action_page_up()

    def key_pagedown(self, event: events.Key) -> None:
        event.stop()
        self.app.action_page_down()

    def key_home(self, event: events.Key) -> None:
        event.stop()
        self.app.action_go_home()

    def key_end(self, event: events.Key) -> None:
        event.stop()
        self.app.action_go_end()

    def key_enter(self, event: events.Key) -> None:
        event.stop()
        self.app.action_open_selected()

    def key_space(self, event: events.Key) -> None:
        event.stop()
        self.app.action_toggle_selection()

    def key_escape(self, event: events.Key) -> None:
        event.stop()
        self.app.action_escape_focus()


class PreviewPane(Static):
    can_focus = True


class HelpScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
    }
    #help-dialog {
        width: 92%;
        height: auto;
        max-height: 90%;
        border: round #f59e0b;
        background: #08111f;
        padding: 1 2;
    }
    #help-title {
        color: #fbbf24;
        text-style: bold;
        margin-bottom: 1;
    }
    """

    def __init__(self, error_count: int) -> None:
        super().__init__()
        self.error_count = error_count

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("PSEverything Controls", id="help-title"),
            Static(
                "Type to search filenames. Use quoted phrases, wildcards, OR/|, NOT/!, or modifiers like "
                "path:, ext:, type:, size:, dm:, attrib:, empty:, dupe:, root:, depth:, childcount:, runcount:.\n\n"
                "Navigation: Up/Down, PageUp/PageDown, Home/End, Enter open, Ctrl+Enter reveal, Ctrl+P parent folder.\n"
                "Actions: Ctrl+C copy path(s), Space toggle selection, Ctrl+A select visible, Delete recycle, F2 rename.\n"
                "Modes: Ctrl+F search, Esc back to results, F5 reindex, Shift+F5 rebuild cache, F6 sort, F9 filters, "
                "F10 roots, F11 preview, F12 export, Ctrl+H HTTP.\n\n"
                f"Access denied or other scan errors recorded this session: {self.error_count}."
            ),
            Button("Close", id="help-close", variant="primary"),
            id="help-dialog",
        )

    @on(Button.Pressed, "#help-close")
    def close(self) -> None:
        self.dismiss(None)

    def key_escape(self, event: events.Key) -> None:
        event.stop()
        self.dismiss(None)


class ConfirmDeleteScreen(ModalScreen[bool]):
    DEFAULT_CSS = """
    ConfirmDeleteScreen {
        align: center middle;
    }
    #delete-dialog {
        width: 92%;
        height: auto;
        border: round #ef4444;
        background: #08111f;
        padding: 1 2;
    }
    #delete-title {
        color: #f87171;
        text-style: bold;
        margin-bottom: 1;
    }
    #delete-actions {
        height: 3;
        align-horizontal: right;
        margin-top: 1;
    }
    """

    def __init__(self, paths: list[str]) -> None:
        super().__init__()
        self.paths = paths

    def compose(self) -> ComposeResult:
        sample = self.paths[0] if self.paths else ""
        yield Vertical(
            Label(f"Recycle {len(self.paths)} selected item(s)?", id="delete-title"),
            Static(sample),
            Static("The app uses the Windows Recycle Bin only. There is no permanent-delete fallback."),
            Horizontal(
                Button("Cancel", id="delete-cancel"),
                Button("Recycle Bin", id="delete-confirm", variant="error"),
                id="delete-actions",
            ),
            id="delete-dialog",
        )

    @on(Button.Pressed)
    def choose(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "delete-confirm")

    def key_escape(self, event: events.Key) -> None:
        event.stop()
        self.dismiss(False)


class RenameScreen(ModalScreen[str | None]):
    DEFAULT_CSS = """
    RenameScreen {
        align: center middle;
    }
    #rename-dialog {
        width: 92%;
        height: auto;
        border: round #38bdf8;
        background: #08111f;
        padding: 1 2;
    }
    #rename-actions {
        height: 3;
        align-horizontal: right;
        margin-top: 1;
    }
    """

    def __init__(self, current_name: str) -> None:
        super().__init__()
        self.current_name = current_name

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label("Rename selected item"),
            Input(value=self.current_name, id="rename-input"),
            Horizontal(
                Button("Cancel", id="rename-cancel"),
                Button("Rename", id="rename-confirm", variant="primary"),
                id="rename-actions",
            ),
            id="rename-dialog",
        )

    def on_mount(self) -> None:
        self.query_one("#rename-input", Input).focus()

    @on(Button.Pressed)
    def choose(self, event: Button.Pressed) -> None:
        if event.button.id == "rename-confirm":
            value = self.query_one("#rename-input", Input).value
            self.dismiss(value)
        else:
            self.dismiss(None)

    def key_escape(self, event: events.Key) -> None:
        event.stop()
        self.dismiss(None)


class DrivePickerScreen(ModalScreen[list[Path] | None]):
    DEFAULT_CSS = """
    DrivePickerScreen {
        align: center middle;
    }
    #drive-dialog {
        width: 92%;
        height: auto;
        border: round #38bdf8;
        background: #08111f;
        padding: 1 2;
    }
    #drive-buttons {
        height: auto;
        margin-top: 1;
    }
    """

    def __init__(self, roots: list[Path]) -> None:
        super().__init__()
        self.roots = roots

    def compose(self) -> ComposeResult:
        choices = self.roots or available_windows_drives() or [Path.cwd()]
        with Vertical(id="drive-dialog"):
            yield Label("Choose a root or drive")
            yield Static("Selecting one restarts live indexing immediately.")
            with Horizontal(id="drive-buttons"):
                for root in choices:
                    label = str(root)
                    yield Button(label, id=f"drive-{label.replace(':', '').replace(chr(92), '_')}")
                yield Button("Cancel", id="drive-cancel")

    @on(Button.Pressed)
    def choose(self, event: Button.Pressed) -> None:
        if event.button.id == "drive-cancel":
            self.dismiss(None)
            return
        self.dismiss([Path(str(event.button.label))])

    def key_escape(self, event: events.Key) -> None:
        event.stop()
        self.dismiss(None)


class PSEverythingApp(App[None]):
    CSS = """
    Screen {
        background: #08111f;
        color: #e2e8f0;
    }
    #titlebar {
        height: 1;
        background: #020617;
        color: #e2e8f0;
        text-style: bold;
        padding: 0 1;
    }
    #toolbar {
        height: 3;
        padding: 0 1;
        background: #0f172a;
    }
    #search {
        width: 1fr;
        margin-right: 1;
    }
    #chips {
        height: 2;
        padding: 0 1;
        background: #111827;
        color: #cbd5e1;
    }
    #main {
        height: 1fr;
    }
    #results {
        width: 1fr;
        height: 1fr;
    }
    #preview {
        width: 38;
        min-width: 28;
        border-left: solid #334155;
        padding: 1;
        color: #cbd5e1;
    }
    #status {
        height: 1;
        background: #0f172a;
        color: #e2e8f0;
        padding: 0 1;
    }
    #hints {
        height: 1;
        background: #111827;
        color: #94a3b8;
        padding: 0 1;
    }
    """

    BINDINGS = [
        Binding("up", "cursor_up", show=False),
        Binding("down", "cursor_down", show=False),
        Binding("pageup", "page_up", show=False),
        Binding("pagedown", "page_down", show=False),
        Binding("home", "go_home", show=False),
        Binding("end", "go_end", show=False),
        Binding("enter", "open_selected", show=False),
        Binding("ctrl+enter", "reveal_selected", show=False),
        Binding("ctrl+p", "open_parent", show=False),
        Binding("ctrl+c", "copy_selected_paths", show=False),
        Binding("delete", "delete_selected", show=False),
        Binding("f2", "rename_selected", show=False),
        Binding("ctrl+f", "focus_search", show=False),
        Binding("escape", "escape_focus", show=False),
        Binding("tab", "cycle_focus", show=False),
        Binding("space", "toggle_selection", show=False),
        Binding("ctrl+a", "select_all_visible", show=False),
        Binding("f1", "open_help", show=False),
        Binding("f5", "reindex", show=False),
        Binding("shift+f5", "rebuild_cache", show=False),
        Binding("f6", "cycle_sort", show=False),
        Binding("f9", "cycle_filter", show=False),
        Binding("f10", "pick_drive", show=False),
        Binding("f11", "toggle_preview", show=False),
        Binding("f12", "export_results", show=False),
        Binding("ctrl+h", "toggle_http", show=False),
        Binding("ctrl+s", "bookmark_selection", show=False),
    ]

    def __init__(self, roots: list[Path] | None = None, store_root: Path | None = None) -> None:
        super().__init__()
        self.store = Store(store_root)
        self.status_queue: queue.Queue[str] = queue.Queue()
        self.indexer = Indexer(self.store, self.status_queue)
        self.search_engine = SearchEngine()
        self.roots = roots
        self.ui = UIState(
            sort_mode="size_desc",
            preview_requested=self.store.settings.preview_enabled,
            message="Scanning live, biggest files first",
        )
        self.results: list[FileRecord] = []
        self.total_matches = 0
        self.http_server: HTTPSearchServer | None = None
        self.filter_index = 0
        self.last_signature: tuple = ()
        self.column_mode = ""
        self.quit_pending_until = 0.0
        self.search_snapshot = ""

    def compose(self) -> ComposeResult:
        yield Static("PSEverything  |  live index  |  biggest files first", id="titlebar")
        with Horizontal(id="toolbar"):
            yield SearchInput(placeholder="Type to search files, wildcards, or modifiers like size:>1gb", id="search")
        yield Static("", id="chips")
        with Horizontal(id="main"):
            yield ResultsTable(id="results", cursor_type="row", zebra_stripes=True)
            yield PreviewPane("Preview", id="preview")
        yield Static("", id="status")
        yield Static("", id="hints")

    def on_mount(self) -> None:
        table = self.query_one("#results", DataTable)
        table.focus()
        self.configure_layout(force=True)
        self.refresh_chrome()
        self.indexer.start(self.roots)
        self.set_interval(0.15, self.drain_status)
        self.set_interval(0.20, self.refresh_results)
        self.refresh_results()

    def on_resize(self, _event: events.Resize) -> None:
        self.configure_layout(force=True)
        self.refresh_results()

    def on_key(self, event: events.Key) -> None:
        if len(self.screen_stack) > 1:
            return
        if event.character and event.character.isprintable() and event.key != "space" and not isinstance(self.focused, Input):
            search = self.query_one("#search", Input)
            search.focus()
            search.insert_text_at_cursor(event.character)
            event.stop()

    @on(Input.Changed, "#search")
    def search_changed(self, event: Input.Changed) -> None:
        self.ui.query = event.value
        self.quit_pending_until = 0.0
        self.refresh_results(force=True)

    @on(DataTable.RowHighlighted, "#results")
    def row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
        self.update_preview()
        self.refresh_status_line()

    def configure_layout(self, force: bool = False) -> None:
        width = max(1, self.size.width)
        preview = self.query_one("#preview", PreviewPane)
        preview.display = self.ui.preview_requested and width >= 120
        if width < 90:
            mode = "compact"
        elif width < 120:
            mode = "normal"
        else:
            mode = "wide"
        if force or mode != self.column_mode:
            self.column_mode = mode
            self.configure_table_columns()
            self.refresh_chrome()

    def configure_table_columns(self) -> None:
        table = self.query_one("#results", DataTable)
        table.clear(columns=True)
        if self.column_mode == "compact":
            table.add_columns("Name", "Size", "Path")
        elif self.column_mode == "normal":
            table.add_columns("Name", "Path", "Size", "Modified")
        else:
            table.add_columns("Name", "Path", "Size", "Modified", "Type")

    def refresh_results(self, force: bool = False) -> None:
        entries = self.indexer.snapshot()
        options = SearchOptions(
            regex=self.ui.regex,
            case_sensitive=self.ui.case_sensitive,
            sort_mode=self.ui.sort_mode,
            limit=self.store.settings.max_results,
            bookmarks=self.store.settings.bookmarks,
        )
        results, total = self.search_engine.search(entries, self.ui.query, options)
        selected_path = self.current_selection_path()
        self.results = results
        self.total_matches = total
        signature = (
            self.ui.query,
            self.ui.sort_mode,
            self.ui.regex,
            self.ui.case_sensitive,
            self.column_mode,
            len(entries),
            total,
            tuple((item.path, item.size, item.modified) for item in results[:50]),
        )
        if force or signature != self.last_signature:
            self.populate_table(selected_path)
            self.last_signature = signature
        self.update_preview()
        self.refresh_chrome()
        self.refresh_status_line()

    def populate_table(self, selected_path: str | None) -> None:
        table = self.query_one("#results", DataTable)
        table.clear(columns=False)
        visible_rows = self.results[: self.store.settings.table_cap]
        target_row = 0
        for index, record in enumerate(visible_rows):
            row = build_result_row(record)
            if self.column_mode == "compact":
                table.add_row(style_name(record, record.path in self.ui.selected_paths), row.size_text, row.path_text, key=record.path)
            elif self.column_mode == "normal":
                table.add_row(style_name(record, record.path in self.ui.selected_paths), row.path_text, row.size_text, row.modified_text, key=record.path)
            else:
                table.add_row(style_name(record, record.path in self.ui.selected_paths), row.path_text, row.size_text, row.modified_text, row.type_text, key=record.path)
            if selected_path and record.path == selected_path:
                target_row = index
        if table.row_count:
            target_row = min(target_row, table.row_count - 1)
            table.move_cursor(row=target_row, animate=False, scroll=True)
        table.focus() if self.focused is None else None

    def refresh_chrome(self) -> None:
        roots = self.roots or self.indexer.default_roots()
        root_text = ", ".join(str(item) for item in roots[:2])
        if len(roots) > 2:
            root_text += f" +{len(roots) - 2}"
        scan = self.indexer.state
        chips = (
            f" root:{root_text or '-'}  |  "
            f"index:{'live' if scan.indexing else 'idle'}  |  "
            f"sort:{self.ui.sort_mode}  |  "
            f"results:{self.total_matches:,}  |  "
            f"errors:{len(scan.errors)}  |  "
            f"http:{self.http_server.port if self.http_server else 'off'}"
        )
        self.query_one("#chips", Static).update(chips)
        hint = "Enter open  Ctrl+Enter reveal  Ctrl+C copy  Delete recycle  F1 help  F10 root  F11 preview  Ctrl+H http"
        self.query_one("#hints", Static).update(hint)

    def refresh_status_line(self) -> None:
        table = self.query_one("#results", DataTable)
        selected = self.selected_record()
        selected_size = format_size(selected.size) if selected else "-"
        row_number = table.cursor_row + 1 if table.row_count else 0
        status = (
            f"indexed:{self.indexer.state.indexed_count:,}  "
            f"visible:{min(len(self.results), self.store.settings.table_cap):,}/{self.total_matches:,}  "
            f"selected:{row_number}  "
            f"size:{selected_size}  "
            f"root:{self.indexer.state.current_root or '-'}  "
            f"{self.ui.message}"
        )
        self.query_one("#status", Static).update(status[: max(20, self.size.width - 1)])

    def drain_status(self) -> None:
        changed = False
        while True:
            try:
                self.ui.message = self.status_queue.get_nowait()
                changed = True
            except queue.Empty:
                break
        if self.store.warnings:
            self.ui.message = self.store.warnings[-1]
            changed = True
        if changed:
            self.refresh_chrome()
            self.refresh_status_line()

    def current_selection_path(self) -> str | None:
        selected = self.selected_record()
        return selected.path if selected else None

    def selected_record(self) -> FileRecord | None:
        table = self.query_one("#results", DataTable)
        if not self.results or table.row_count == 0 or table.cursor_row < 0:
            return None
        index = min(table.cursor_row, min(len(self.results), self.store.settings.table_cap) - 1)
        return self.results[index]

    def selected_paths(self) -> list[str]:
        explicit = [path for path in self.ui.selected_paths if Path(path).exists()]
        if explicit:
            return explicit
        selected = self.selected_record()
        return [selected.path] if selected else []

    def move_cursor(self, delta: int) -> None:
        table = self.query_one("#results", DataTable)
        if table.row_count == 0:
            self.ui.message = "No results visible yet"
            self.refresh_status_line()
            return
        next_row = max(0, min(table.row_count - 1, table.cursor_row + delta))
        table.focus()
        table.move_cursor(row=next_row, animate=False, scroll=True)
        self.quit_pending_until = 0.0
        self.update_preview()
        self.refresh_status_line()

    def move_cursor_page(self, direction: int) -> None:
        page = max(1, self.query_one("#results", DataTable).size.height - 4)
        self.move_cursor(page * direction)

    def action_cursor_up(self) -> None:
        self.move_cursor(-1)

    def action_cursor_down(self) -> None:
        self.move_cursor(1)

    def action_page_up(self) -> None:
        self.move_cursor_page(-1)

    def action_page_down(self) -> None:
        self.move_cursor_page(1)

    def action_go_home(self) -> None:
        table = self.query_one("#results", DataTable)
        if table.row_count:
            table.focus()
            table.move_cursor(row=0, animate=False, scroll=True)
            self.update_preview()
            self.refresh_status_line()

    def action_go_end(self) -> None:
        table = self.query_one("#results", DataTable)
        if table.row_count:
            table.focus()
            table.move_cursor(row=table.row_count - 1, animate=False, scroll=True)
            self.update_preview()
            self.refresh_status_line()

    def action_focus_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_escape_focus(self) -> None:
        if len(self.screen_stack) > 1:
            return
        if isinstance(self.focused, Input):
            self.query_one("#results", DataTable).focus()
            self.ui.message = "Back to results"
            self.refresh_status_line()
            return
        now = time.time()
        if now < self.quit_pending_until:
            self.action_quit()
            return
        self.quit_pending_until = now + 2.0
        self.ui.message = "Press Esc again to quit"
        self.refresh_status_line()

    def action_cycle_focus(self) -> None:
        search = self.query_one("#search", Input)
        table = self.query_one("#results", DataTable)
        preview = self.query_one("#preview", PreviewPane)
        focusables = [search, table]
        if preview.display:
            focusables.append(preview)
        current = self.focused if self.focused in focusables else table
        next_index = (focusables.index(current) + 1) % len(focusables)
        focusables[next_index].focus()

    def action_toggle_selection(self) -> None:
        record = self.selected_record()
        if not record:
            return
        if record.path in self.ui.selected_paths:
            self.ui.selected_paths.remove(record.path)
        else:
            self.ui.selected_paths.add(record.path)
        self.populate_table(record.path)
        self.refresh_status_line()

    def action_select_all_visible(self) -> None:
        visible = self.results[: self.store.settings.table_cap]
        self.ui.selected_paths = {item.path for item in visible}
        self.ui.message = f"Selected {len(self.ui.selected_paths)} visible rows"
        self.populate_table(self.current_selection_path())
        self.refresh_status_line()

    def action_open_help(self) -> None:
        self.push_screen(HelpScreen(len(self.indexer.state.errors)))

    def action_reindex(self) -> None:
        self.ui.selected_paths.clear()
        self.indexer.start(self.roots)
        self.ui.message = "Reindex started"
        self.refresh_status_line()

    def action_rebuild_cache(self) -> None:
        self.ui.selected_paths.clear()
        self.indexer.start(self.roots, clear_cache=True)
        self.ui.message = "Cache cleared and full rebuild started"
        self.refresh_status_line()

    def action_cycle_sort(self) -> None:
        current = self.ui.sort_mode
        self.ui.sort_mode = SORT_MODES[(SORT_MODES.index(current) + 1) % len(SORT_MODES)] if current in SORT_MODES else "size_desc"
        self.ui.message = f"Sort: {self.ui.sort_mode}"
        self.refresh_results(force=True)

    def action_cycle_filter(self) -> None:
        self.filter_index = (self.filter_index + 1) % len(QUICK_FILTERS)
        label, query = QUICK_FILTERS[self.filter_index]
        self.set_query(query)
        self.ui.message = f"Filter: {label}"
        self.refresh_results(force=True)

    def action_pick_drive(self) -> None:
        options = available_windows_drives() or (self.roots or [Path.cwd()])
        self.push_screen(DrivePickerScreen(options), self.apply_drive_selection)

    def apply_drive_selection(self, roots: list[Path] | None) -> None:
        if not roots:
            return
        self.roots = roots
        self.store.settings.roots = [str(item) for item in roots]
        for root in roots:
            self.store.remember_root(str(root))
        self.store.save()
        self.action_reindex()

    def action_toggle_preview(self) -> None:
        self.ui.preview_requested = not self.ui.preview_requested
        self.store.settings.preview_enabled = self.ui.preview_requested
        self.configure_layout(force=True)
        self.update_preview()
        self.refresh_status_line()

    def action_toggle_http(self) -> None:
        if self.http_server:
            self.http_server.stop()
            self.http_server = None
            self.ui.message = "HTTP stopped"
        else:
            try:
                self.http_server = HTTPSearchServer(lambda q: self.search_for_http(q), self.store.settings.http_port)
                self.ui.message = self.http_server.start()
            except OSError as exc:
                self.http_server = None
                self.ui.message = f"HTTP failed: {exc}"
        self.refresh_chrome()
        self.refresh_status_line()

    def search_for_http(self, query: str) -> list[FileRecord]:
        options = SearchOptions(sort_mode=self.ui.sort_mode, limit=200, bookmarks=self.store.settings.bookmarks)
        return self.search_engine.search(self.indexer.snapshot(), query, options)[0]

    def action_bookmark_selection(self) -> None:
        record = self.selected_record()
        if record:
            self.store.add_bookmark(record.name, record.path, self.ui.query)
        else:
            self.store.add_bookmark(self.ui.query or "Query", "", self.ui.query)
        self.store.save()
        self.ui.message = "Bookmark saved"
        self.refresh_status_line()

    def action_open_selected(self) -> None:
        record = self.selected_record()
        if not record:
            return
        self.store.remember_run(record.path)
        self.store.save()
        ok, message = open_path(record.path)
        self.ui.message = message
        if ok:
            record.run_count += 1
        self.refresh_status_line()

    def action_reveal_selected(self) -> None:
        record = self.selected_record()
        if not record:
            return
        _ok, message = reveal_path(record.path)
        self.ui.message = message
        self.refresh_status_line()

    def action_open_parent(self) -> None:
        record = self.selected_record()
        if not record:
            return
        _ok, message = open_path(record.parent)
        self.ui.message = message
        self.refresh_status_line()

    def action_copy_selected_paths(self) -> None:
        ok, message = copy_paths(self.selected_paths())
        self.ui.message = message
        if ok:
            self.quit_pending_until = 0.0
        self.refresh_status_line()

    def action_delete_selected(self) -> None:
        paths = self.selected_paths()
        if not paths:
            self.ui.message = "Nothing selected"
            self.refresh_status_line()
            return
        self.push_screen(ConfirmDeleteScreen(paths), self.finish_delete)

    def finish_delete(self, confirmed: bool) -> None:
        if not confirmed:
            self.ui.message = "Delete cancelled"
            self.refresh_status_line()
            return
        paths = self.selected_paths()
        ok, message = recycle_paths(paths)
        self.ui.message = message
        if ok:
            deleted = set(paths)
            self.ui.selected_paths.difference_update(deleted)
            with self.indexer.lock:
                self.indexer.entries = [item for item in self.indexer.entries if item.path not in deleted]
                self.indexer.state.indexed_count = len(self.indexer.entries)
            self.refresh_results(force=True)
        self.refresh_status_line()

    def action_rename_selected(self) -> None:
        record = self.selected_record()
        if not record:
            return
        self.push_screen(RenameScreen(record.name), lambda name: self.finish_rename(record.path, name))

    def finish_rename(self, path: str, new_name: str | None) -> None:
        if new_name is None:
            self.ui.message = "Rename cancelled"
            self.refresh_status_line()
            return
        ok, message, new_path = rename_path(path, new_name)
        self.ui.message = message
        if ok and new_path:
            self.ui.selected_paths.discard(path)
            with self.indexer.lock:
                for record in self.indexer.entries:
                    if record.path == path:
                        record.path = new_path
                        record.name = Path(new_path).name
                        record.parent = str(Path(new_path).parent)
                        record.ext = Path(new_path).suffix.lower()
                        break
            self.refresh_results(force=True)
        self.refresh_status_line()

    def action_export_results(self) -> None:
        export_path = self.store.root / f"export_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        visible = self.results[: self.store.settings.table_cap]
        lines = ["name,path,size,modified,type"]
        for record in visible:
            safe_name = record.name.replace('"', '""')
            safe_path = record.path.replace('"', '""')
            lines.append(
                f'"{safe_name}","{safe_path}",{record.size},"{format_timestamp(record.modified)}","{type_label(record)}"'
            )
        export_path.write_text("\n".join(lines), encoding="utf-8")
        self.ui.message = f"Exported {len(visible):,} rows to {export_path}"
        self.refresh_status_line()

    def action_quit(self) -> None:
        if self.http_server:
            self.http_server.stop()
        self.indexer.stop()
        self.store.settings.preview_enabled = self.ui.preview_requested
        self.store.save()
        self.exit()

    def update_preview(self) -> None:
        preview = self.query_one("#preview", PreviewPane)
        if not preview.display:
            return
        record = self.selected_record()
        if not record:
            preview.update("Scanning...\n\nWait for results or start typing to filter.")
            return
        preview.update("\n".join(build_preview_lines(record, width=max(20, preview.size.width - 2), height=max(8, preview.size.height - 2))))

    def set_query(self, query: str) -> None:
        search = self.query_one("#search", Input)
        search.value = query
        self.ui.query = query
        if query and query != self.search_snapshot:
            self.store.remember_search(query)
            self.search_snapshot = query


def build_result_row(record: FileRecord) -> ResultRow:
    return ResultRow(
        path=record.path,
        name=record.name,
        path_text=record.path,
        size_text=format_size(record.size),
        modified_text=format_timestamp(record.modified),
        type_text=type_label(record),
    )


def style_name(record: FileRecord, selected: bool) -> Text:
    marker = "[*] " if selected else "    "
    text = Text(marker + record.name)
    if record.is_dir:
        text.stylize("#22d3ee")
    elif record.ext in {".exe", ".msi", ".cmd", ".bat"}:
        text.stylize("#4ade80")
    elif record.hidden or record.system:
        text.stylize("#94a3b8")
    else:
        text.stylize("#e2e8f0")
    return text


def build_preview_lines(record: FileRecord, width: int, height: int) -> list[str]:
    path = Path(record.path)
    lines = [
        record.name,
        record.path,
        f"Size: {format_size(record.size)}",
        f"Modified: {format_timestamp(record.modified)}",
        f"Type: {type_label(record)}",
        "",
    ]
    if record.is_dir:
        try:
            children = sorted(path.iterdir(), key=lambda item: item.name.lower())[: max(0, height - len(lines))]
            lines.extend(f"{'[D]' if child.is_dir() else '[F]'} {child.name}" for child in children)
        except OSError as exc:
            lines.append(f"Cannot read folder: {exc}")
    elif record.size <= 1_000_000 and record.ext in {".txt", ".md", ".py", ".ps1", ".json", ".yml", ".yaml", ".toml", ".csv"}:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for _, line in zip(range(max(0, height - len(lines))), handle):
                    lines.append(line.rstrip("\n"))
        except OSError as exc:
            lines.append(f"Preview failed: {exc}")
    else:
        try:
            data = path.read_bytes()[:256]
            for index in range(0, len(data), 16):
                chunk = data[index:index + 16]
                lines.append(f"{index:08X}  " + " ".join(f"{byte:02X}" for byte in chunk))
        except OSError as exc:
            lines.append(f"Binary preview failed: {exc}")
    return [fit_plain(line, width) for line in lines[:height]]


def fit_plain(text: str, width: int) -> str:
    if width <= 0:
        return ""
    return text[: width - 1] + "…" if len(text) > width else text.ljust(width)
