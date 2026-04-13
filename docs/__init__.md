# src/__init__.py — Package marker

Purpose
- `src/__init__.py` exists so the `src` directory is a Python package and its modules can be imported as `from src import ...`.

Notes
- This file is intentionally minimal. Avoid adding side-effecting code here because importing `src` happens during test discovery and in many places in the codebase.
