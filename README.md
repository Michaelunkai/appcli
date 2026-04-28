# PSEverything

PSEverything is a Windows-first Textual file explorer and search TUI built to feel closer to a serious terminal utility than a demo. It launches into a live scan of `C:\` by default, keeps publishing results while indexing, and starts in biggest-files-first mode so the table is immediately useful.

## Run

```powershell
python -m pip install -r .\requirements.txt
python .\PSEverything.py
```

Other entrypoints:

```powershell
python .\PSEverything.py --self-test
python .\PSEverything.py --drive D
python .\PSEverything.py --all-drives
python .\PSEverything.py --root "F:\study\projects"
```

## Package Layout

- `PSEverything.py`: CLI launcher and `--self-test`
- `pseverything/models.py`: typed records, settings, and formatting helpers
- `pseverything/indexer.py`: live threaded scanning, batch publication, root discovery, and scan errors
- `pseverything/search.py`: query parsing, modifiers, filters, ranking, and sorting
- `pseverything/store.py`: `%APPDATA%\PSEverything` persistence and safe corrupt-file quarantine
- `pseverything/fileops.py`: open, reveal, copy, recycle delete, and rename
- `pseverything/http.py`: optional localhost HTML and JSON search server
- `pseverything/ui.py`: Textual app, modal screens, responsive table, preview pane, and bindings
- `pseverything/selftest.py`: deterministic non-interactive verification
- `tests/`: unittest coverage, including Textual headless checks

## Controls

- `Up/Down`, `PageUp/PageDown`, `Home`, `End`: navigate the results table
- `Enter`: open selected file or folder
- `Ctrl+Enter`: reveal the selected item in Explorer
- `Ctrl+P`: open the selected parent folder
- `Ctrl+C`: copy selected path(s)
- `Space`: toggle row selection
- `Ctrl+A`: select all visible rows
- `Delete`: confirm recycle-bin delete
- `F2`: rename selected item
- `Ctrl+F`: focus search
- `Esc`: return from search to results, then press again to quit
- `F1`: help
- `F5`: reindex
- `Shift+F5`: clear cache and rebuild
- `F6`: cycle sort
- `F9`: cycle quick filters
- `F10`: pick drive or root
- `F11`: toggle preview
- `F12`: export visible rows to CSV
- `Ctrl+H`: toggle the localhost HTTP endpoint

## Search Syntax

Search matches filenames by default and supports:

- quoted phrases
- `*` and `?` wildcards
- `OR` or `|`
- `NOT` or `!`
- modifiers like `path:`, `name:`, `ext:`, `type:`, `size:`, `dm:`, `dc:`, `da:`, `attrib:`, `empty:`, `dupe:`, `parent:`, `root:`, `depth:`, `childcount:`, `runcount:`, `bookmark:`

Examples:

```text
size:>1gb
type:code ext:py
"Program Files" | type:exe
!attrib:S dm:thisweek
root:C:\ depth:<4
dupe:name
```

## Persistence

Runtime data lives under `%APPDATA%\PSEverything`. Corrupt JSON files are renamed with a `.corrupt.<timestamp>` suffix and ignored safely.

## Verification

```powershell
python .\PSEverything.py --self-test
python -m unittest discover -s tests -v
```
