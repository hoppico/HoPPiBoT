#!/usr/bin/env python3
"""Discover and run tests in this `tests/` directory and print a summary.

Run from project root with:

    python3 tests/run_tests.py

The script discovers `test*.py` files in the same folder and prints
counts for total/passed/failed/skipped tests.
 
 Note: several smaller test modules have been consolidated into
 combined files (for example `tests/test_update_manager.py`,
 `tests/test_pdf.py`, and `tests/test_logging.py`) to improve
 readability and reduce the number of tiny test files.
"""
import os
import sys
import unittest


def main():
    tests_dir = os.path.dirname(os.path.abspath(__file__))
    # Ensure the project root (parent of `tests/`) is on sys.path so
    # imports like `from src import ...` work when running this script
    # directly (e.g. `python3 tests/run_tests.py`).
    project_root = os.path.abspath(os.path.join(tests_dir, os.pardir))
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=tests_dir, pattern='test*.py')

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    total = result.testsRun
    failures = len(getattr(result, 'failures', []))
    errors = len(getattr(result, 'errors', []))
    skipped = len(getattr(result, 'skipped', []))

    passed = total - failures - errors - skipped

    print("\nTEST SUMMARY")
    print(f"Total: {total}")
    print(f"Passed: {passed}")
    print(f"Failures: {failures}")
    print(f"Errors: {errors}")
    print(f"Skipped: {skipped}")

    # Exit code indicates overall success
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == '__main__':
    main()
