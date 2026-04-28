# PSEverything

PSEverything is a terminal-only PowerShell 7+ file search TUI inspired by voidtools Everything. It is self-contained in PowerShell files, uses no GUI framework, third-party module, external indexer, or helper binary, and stores data under `%APPDATA%\PSEverything`.

## Launch

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\PSEverything.ps1
pwsh -NoProfile -ExecutionPolicy Bypass -File .\PSEverything.ps1 -SelfTest
```

Version: `0.1.0`.

## Files

- `PSEverything.ps1` is the entry point and owns startup, shutdown, app state, config constants, theme constants, box constants, and `-SelfTest`.
- `Modules\Indexer.ps1` owns drive discovery, USN P/Invoke boundary, fallback recursive indexing, watcher updates, and shared index writes.
- `Modules\Search.ps1` owns tokenization, AST evaluation, wildcard/regex cache, modifiers, duplicate mode, relevance, sorting, and result caps.
- `Modules\Renderer.ps1` owns double buffers, layout, resize, and changed-cell console rendering.
- `Modules\Input.ps1` owns non-blocking raw key mapping and action dispatch helpers.
- `Modules\HTTP.ps1` owns the optional localhost `HttpListener` UI and `/search` JSON endpoint.
- `Modules\Persistence.ps1` owns settings, JSON stores, and binary `index_*.bin` cache files.
- `Modules\Preview.ps1` owns text, hex, folder, and image metadata preview.

## USN And Fallback

The app includes inline P/Invoke for `CreateFile` and `DeviceIoControl` with `FSCTL_ENUM_USN_DATA`, `FSCTL_QUERY_USN_JOURNAL`, and `FSCTL_READ_USN_JOURNAL` constants. On fixed NTFS drives it first attempts the USN boundary. If raw journal access is denied, unsupported, or incomplete for safe path resolution, the status bar records the exact drive status and the app continues with recursive PowerShell indexing plus `FileSystemWatcher` where supported.

Run PowerShell 7 as Administrator to improve the chance of USN journal access. Non-NTFS, removable, network, and denied volumes use fallback indexing.

## Keybindings

Text input edits the search. Supported keys include Backspace, Ctrl+Backspace, Delete, arrows, PageUp/PageDown, Home/End, Enter, Ctrl+Enter, Ctrl+C, Ctrl+Shift+C, Ctrl+P, Tab, F1, F2, F3, F4, F5, Shift+F5, F6, F7, F8, F9, F10, F11, F12, Ctrl+S, Ctrl+B, Ctrl+F, Ctrl+D, Ctrl+Q/Escape, Ctrl+Z, Ctrl+A, Ctrl+R, Ctrl+G, Ctrl+N, Ctrl+W, Ctrl+Tab, Ctrl+Shift+Tab, Alt+1..9, Space, Shift+Arrow, Ctrl+H, and Ctrl+T.

Terminal hosts differ in how they report Ctrl+Shift and Alt combinations. Unsupported or ambiguous combinations are reported in the status bar instead of crashing.

## Search Syntax

Search supports implicit AND, `OR` or `|`, `NOT` or `!`, quoted phrases, `*` and `?` wildcards, regex mode with `F4`, and case-sensitive mode with `F3`.

Modifiers:

- `path:`, `name:`, `ext:`
- `size:` with `>10mb`, `<500kb`, or `1gb..2gb`
- `dm:`, `dc:`, `da:` with `today`, `yesterday`, `thisweek`, `thismonth`, `YYYY-MM-DD`, or `YYYY-MM-DD..YYYY-MM-DD`
- `attrib:` with `H`, `S`, `R`, `D`, `A`
- `type:` with `audio`, `video`, `image`, `doc`, `code`, `exe`, `archive`
- `dupe:name`, `empty:true`, `parent:`, `root:`, `depth:`, `childcount:`, `runcount:`

Examples:

```text
type:code ext:ps1 size:>10kb
"Program Files" | type:exe
!attrib:S dm:thisweek
root:C depth:<4
dupe:name
```

## Settings And Cache Paths

All app data lives under `%APPDATA%\PSEverything`:

- `settings.json`
- `bookmarks.json`
- `filters.json`
- `history.json`
- `runcounts.json`
- `tabs.json`
- `index_C.bin` style per-drive binary index caches

Corrupt JSON or binary cache files are renamed with `.corrupt.<timestamp>` and defaults are recreated.

## HTTP Search

Press `Ctrl+H` to toggle the local HTTP server. It serves:

- `/` simple HTML search page with vanilla JavaScript
- `/search?q=query` JSON array shaped as `{name,path,size,dateModified}`

Default port is `8765`, configurable in `settings.json`.

## Limitations And Troubleshooting

- USN access depends on NTFS, privileges, and Windows policy. If unavailable, fallback indexing continues and the status bar names the reason.
- Full 1-million-file performance depends on disk speed, USN access, terminal host, and PowerShell object overhead. Use `-SelfTest` for correctness checks; do not treat it as a large-scale benchmark.
- Some terminals do not distinguish Ctrl+C from copy shortcuts or Ctrl+Shift+C from Ctrl+C when `TreatControlCAsInput` is enabled.
- `F2` rename uses a console prompt when inline cell editing cannot be represented consistently by the host.
- The app restores cursor visibility, title, Ctrl+C behavior, and ANSI reset in a `finally` block on exit.

## Troubleshooting Commands

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\PSEverything.ps1 -SelfTest
Get-ChildItem "$env:APPDATA\PSEverything"
Remove-Item "$env:APPDATA\PSEverything\index_*.bin" -Force
```
