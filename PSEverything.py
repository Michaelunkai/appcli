#!/usr/bin/env python3
from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path

from pseverything import PSEverythingApp, run_self_test
from pseverything.indexer import available_windows_drives, roots_from_drive_args


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PSEverything TUI")
    parser.add_argument("--root", action="append", help="Root to index. Can be passed multiple times.")
    parser.add_argument("--drive", action="append", help="Windows drive to index, for example C or D:. Can be passed multiple times.")
    parser.add_argument("--all-drives", action="store_true", help="Index every currently mounted Windows drive.")
    parser.add_argument("--self-test", action="store_true", help="Run non-interactive verification.")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    signal.signal(signal.SIGINT, lambda *_args: sys.exit(0))
    roots = [Path(item).resolve() for item in args.root] if args.root else []
    roots.extend(roots_from_drive_args(args.drive))
    if args.all_drives:
        roots.extend(available_windows_drives())
    roots = list(dict.fromkeys(roots))
    PSEverythingApp(roots or None).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
