# PSEverything

PSEverything is now Python-first: a terminal-only Windows file search TUI inspired by voidtools Everything. It uses a Textual interface with a real searchable table, action buttons, background indexing, query filtering, preview, persistence, bookmarks, drive selection, safe Recycle Bin deletion, and optional localhost HTTP search.

## Launch

```powershell
python -m pip install -r .\requirements.txt
python .\PSEverything.py
python .\PSEverything.py --self-test
python .\PSEverything.py --drive C
python .\PSEverything.py --drive D
python .\PSEverything.py --all-drives
python .\PSEverything.py --root "F:\study\projects"
```

Version: `0.2.0-python`.

## Files

- `PSEverything.py` is the primary Python app and owns startup, shutdown, app state, Textual rendering, indexing, search, persistence, HTTP, preview, Recycle Bin delete, and `--self-test`.
- `PSEverything.ps1` and `Modules\*.ps1` are the earlier PowerShell implementation kept for reference and compatibility.
- `Modules\Indexer.ps1` owns drive discovery, USN P/Invoke boundary, fallback recursive indexing, watcher updates, and shared index writes.
- `Modules\Search.ps1` owns tokenization, AST evaluation, wildcard/regex cache, modifiers, duplicate mode, relevance, sorting, and result caps.
- `Modules\Renderer.ps1` owns double buffers, layout, resize, and changed-cell console rendering.
- `Modules\Input.ps1` owns non-blocking raw key mapping and action dispatch helpers.
- `Modules\HTTP.ps1` owns the optional localhost `HttpListener` UI and `/search` JSON endpoint.
- `Modules\Persistence.ps1` owns settings, JSON stores, and binary `index_*.bin` cache files.
- `Modules\Preview.ps1` owns text, hex, folder, and image metadata preview.

## Indexing And Biggest-First Mode

The Python app indexes in a background thread using `os.walk`, with per-directory error handling and live batch publication while the scan is still running. On Windows, the default launch scans all of `C:\` and shows results ranked from biggest to smallest immediately as batches arrive. File sizes are displayed with explicit units such as `4.20 GB`, `812.50 MB`, `92.00 KB`, or `512 B`.

Choose another drive with `--drive D`, pass multiple `--drive` values, or use `--all-drives` to scan every currently mounted Windows drive. Use `--root PATH` for a specific folder.

## Keybindings

Text input edits the search immediately. The interface is optimized for low-friction navigation and simple buttons:

- `F1` opens the in-app navigation cheat sheet.
- `Up/Down` always moves the selected file row in the results table.
- `PageUp/PageDown`, `Home`, and `End` jump through results.
- `Enter` opens the selected file or folder.
- `Delete` opens a confirmation dialog and sends the selected file/folder to the Windows Recycle Bin.
- `Ctrl+L` clears the query.
- `F9` cycles common filters: All, Audio, Video, Images, Docs, Code, Exes, Archives, Bookmarks, Recent.
- `Tab` moves focus between the search box, table, buttons, and preview.
- `F3` toggles case, `F4` toggles regex, `F6` cycles sort starting from biggest-to-smallest, `F11` toggles preview.
- `Ctrl+S` bookmarks, `Ctrl+B` shows bookmarks, `Ctrl+P` scopes to the selected parent, `Ctrl+F` searches the selected full path.
- `Ctrl+H` toggles HTTP, `Ctrl+T` toggles theme, `Esc` or `Ctrl+Q` quits.

Visible buttons are available for the main workflows: Open, Parent, Copy Path, Delete, Filter, Drives, Sort, HTTP, and Help.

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

All Python app data lives under `%APPDATA%\PSEverythingPy`:

- `settings.json`
- `bookmarks.json`
- `filters.json`
- `history.json`
- `runcounts.json`
- `tabs.json`
- `index.jsonl` cached index snapshot

Corrupt JSON files are renamed with `.corrupt.<timestamp>` and defaults are recreated.

## HTTP Search

Press `Ctrl+H` to toggle the local HTTP server. It serves:

- `/` simple HTML search page with vanilla JavaScript
- `/search?q=query` JSON array shaped as `{name,path,size,dateModified}`

Default port is `8876`, configurable in `settings.json`.

## Limitations And Troubleshooting

- The Python app does not use the Everything service, Everything.exe, or external indexers. It uses Textual for the terminal interface.
- Large-drive startup speed depends on filesystem size and disk speed. Results appear while the scan is still running; use `--drive` or `--root` to scope indexing when needed.
- Some terminals report function/control keys differently. Unsupported keys are shown in the status bar.
- Delete is intentionally Recycle Bin only. If Windows cannot recycle an item, the app reports the error instead of permanently deleting it.

## Troubleshooting Commands

```powershell
python .\PSEverything.py --self-test
Get-ChildItem "$env:APPDATA\PSEverythingPy"
Remove-Item "$env:APPDATA\PSEverythingPy\index.jsonl" -Force
```
