#!/usr/bin/env python3
"""Create an update.zip containing the main bot files.

This script packages the current project files required for a deployable
update into a single archive called `update.zip` placed next to this script.

By default the following entries are included (if present):
- bot.py
- src/ (recursive)
- docs/ (recursive)
- tests/ (recursive)

Usage:
    python3 deploy.py
    python3 deploy.py --output my_update.zip

The main entrypoint is `create_update_zip()` which can be used from tests
or other scripts.
"""
from __future__ import annotations

import argparse
import logging
import os
import zipfile
from typing import Iterable, List


DEFAULT_INCLUDE = ["bot.py", "src", "docs", "tests"]


def create_update_zip(output_filename: str = "update.zip",
                      include_paths: Iterable[str] | None = None,
                      root: str | None = None) -> str:
    """Create a zip archive containing the chosen project paths.

    Args:
        output_filename: Name of the zip file to create (placed inside
            `root`, which defaults to the directory containing this script).
        include_paths: Iterable of paths (relative to `root`) to include.
        root: Base directory to resolve include_paths against. If None the
            directory containing this file is used.

    Returns:
        The absolute path to the created zip file.
    """
    if root is None:
        # Use the directory of this script as the project root so the
        # produced archive has top-level entries like `bot.py`, `src/`, etc.
        root = os.path.abspath(os.path.dirname(__file__))

    if include_paths is None:
        include_paths = DEFAULT_INCLUDE

    output_path = os.path.join(root, output_filename)

    logging.debug("Creating update zip at %s", output_path)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in include_paths:
            full = os.path.join(root, path)
            if os.path.isfile(full):
                arcname = os.path.relpath(full, start=root)
                zf.write(full, arcname)
                logging.debug("Added file: %s", arcname)
            elif os.path.isdir(full):
                for dirpath, _, filenames in os.walk(full):
                    for fname in filenames:
                        fpath = os.path.join(dirpath, fname)
                        arcname = os.path.relpath(fpath, start=root)
                        zf.write(fpath, arcname)
                logging.debug("Added directory: %s/", path)
            else:
                logging.warning("Path not found, skipping: %s", full)

    logging.info("Update archive created: %s", output_path)
    return output_path


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create update.zip for the bot")
    parser.add_argument("--output", "-o", default="update.zip",
                        help="Output zip filename (created next to this script)")
    parser.add_argument("--include", "-i", nargs="*",
                        help="List of top-level files/dirs to include (defaults to bot.py, src, docs, tests)")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s: %(message)s")

    include = args.include if args.include else None
    try:
        create_update_zip(output_filename=args.output, include_paths=include)
        return 0
    except Exception as exc:  # pragma: no cover - top-level script error path
        logging.exception("Failed to create update archive: %s", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
