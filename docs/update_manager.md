# src/update_manager.py — Safe ZIP-based Update Manager

Purpose
- Perform atomic, auditable updates of the running bot by accepting a ZIP archive uploaded via Telegram. The module creates a full zip backup of the current `bot.py` and `src/` tree, extracts the uploaded archive into a temporary directory for validation, and then moves the new files into place (reducing the chance of partially-applied updates).

Public Functions
- `perform_update(document, context, current_script_path: str) -> str` (async):
  - Downloads the uploaded `.zip` file to a temporary path.
  - Validates that the uploaded archive contains a top-level `bot.py` and a `src/` directory; raises `RuntimeError` otherwise.
  - Creates an `Older_versions/` directory next to `current_script_path` and writes a timestamped backup zip (now named `YYYY-MM-DD-HH-MM-SS-bot_backup_<version>.zip` when `src/version.data` is present) that contains the current `bot.py`, the entire `src/` tree, and, when present, the `docs/` and `tests/` directories. Backing up docs and tests preserves maintenance artifacts and CI configuration.
  - Validates extracted paths (ZipSlip protection) and archive integrity, then extracts the uploaded archive into a temporary directory. After sanity checks the new files are moved into place and the update is performed. This reduces the chance of partially-applied updates.
  - Before replacing the live files, the update manager can execute a test runner found in the extracted archive. To avoid surprise CI runs during simple hot-swaps, this preflight test-run is only performed when the caller explicitly requests it (for example by invoking the admin command as `/update test` or by uploading a zip with the caption `/update test`). The manager runs a standardized command: `python -m unittest discover -v` inside the extracted tree so verbose failure details are always captured. If the test run fails the update is aborted and the concise failure details are reported to the configured admin account.
    - When a preflight test-run is requested the manager now sends a concise report to the configured admin account:
      - If all tests pass the bot sends a short summary (number of tests run and passed).
      - If there are failures or errors the bot sends the failing test names and their associated detail blocks (for example the `FAIL:`/`ERROR:` headers and any following traceback) along with a concise summary (total, passed, failures, errors). Messages are HTML-escaped and truncated to a safe length to avoid Telegram limits. This reduces noise and helps admins focus on the failing tests.
  - Cleans up temporary files and returns the backup filename on success.
  - Before installing the extracted files the manager now removes the
    existing contents of any top-level directories present in the
    uploaded archive (for example `src/`, `docs/`, `tests/`). This
    prevents old files from lingering when an archive replaces an
    entire directory tree. A timestamped backup is created prior to
    performing these removals so rollback remains possible on failure.

Design Rationale & Safety
- ZIP-only updates: The project now accepts only `.zip` archives for updates. This makes it simple to replace multiple files atomically and to ensure the running layout (`bot.py` + `src/`) is replaced consistently.
- Backups: The code creates a timestamped zip backup in `Older_versions/` so an operator can manually restore the previous state if necessary.
- Zip path safety: Uploaded archive members are validated before extraction. The update manager rejects absolute member names and any paths containing parent-directory references (`..`), which prevents path traversal (ZipSlip) attacks.
- Required contents: The uploaded zip must include a top-level `bot.py` and a `src/` directory. This validation prevents accidental partial updates.

Limitations & Suggestions
 - Extraction is no longer performed in-place. The current implementation extracts to a temporary directory first, validates integrity and member names, creates a zip backup of the current tree, and then moves files into place. If installation fails the code attempts a rollback by restoring the backup. This reduces the chance of partial updates.
- The backup may include `__pycache__` and `.pyc` files. If you want smaller backups, filter those files out when creating the backup archive.
- No automatic integrity/checksum verification of the uploaded archive is performed; consider adding an optional digital signature or checksum verification step for production deployments.
- Disk space: Backing up and extracting large archives requires available disk space; monitor free space before starting the operation.

Testing Notes
- Unit tests should simulate downloads using a `DummyContext`/`DummyBot` that returns a fake `file` object with a `download_to_drive()` coroutine (see `tests/test_update_manager.py`).
- Tests should cover valid archives, missing required entries (`bot.py` or `src/`), and unsafe archives containing `../` entries to verify ZipSlip detection.
