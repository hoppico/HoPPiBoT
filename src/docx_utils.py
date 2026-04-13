"""DOCX utilities: text extraction and embedded image extraction.

This module provides two helpers:

- `extract_text_from_docx(path) -> (text, has_text)` - extract paragraph
  and table text from a .docx file. If `python-docx` is unavailable the
  function raises ImportError.
- `extract_images_from_docx(path, out_dir) -> List[str]` - extract any
  embedded media files from the DOCX ZIP (`word/media/`) and write them
  to `out_dir`, returning the list of output file paths.

These functions are used by the Telegram layer to attach docx contents
to the LLM prompt similarly to how PDFs are handled.
"""
from __future__ import annotations

import os
import datetime
import logging
import zipfile
from typing import List, Tuple

try:
    import docx  # python-docx
except Exception:
    docx = None


def _ensure_docx():
    if docx is None:
        raise ImportError("python-docx is required for DOCX processing. Install with: pip install python-docx")


def extract_text_from_docx(docx_path: str) -> Tuple[str, bool]:
    """Extract textual content from a DOCX file.

    Returns (text, has_text) where `has_text` is True when the extracted
    text length exceeds a small threshold.
    """
    _ensure_docx()

    try:
        d = docx.Document(docx_path)
        parts: List[str] = []

        for p in d.paragraphs:
            if p.text and p.text.strip():
                parts.append(p.text.strip())

        # Include table contents if present
        for table in d.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell.text and cell.text.strip():
                        parts.append(cell.text.strip())

        full_text = "\n\n".join(parts).strip()
        has_text = len(full_text) > 50
        return full_text, has_text
    except Exception as e:
        logging.exception("DOCX text extraction failed for %s: %s", docx_path, e)
        return "", False


def extract_images_from_docx(docx_path: str, out_dir: str) -> List[str]:
    """Extract embedded media files from the DOCX package into `out_dir`.

    Returns a list of written file paths. If no embedded media exists an
    empty list is returned.
    """
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    out_paths: List[str] = []
    try:
        with zipfile.ZipFile(docx_path, 'r') as z:
            media_files = [n for n in z.namelist() if n.startswith('word/media/')]
            if not media_files:
                return []

            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            for i, name in enumerate(media_files, start=1):
                basename = os.path.basename(name)
                out_name = f"docx_{timestamp}_img_{i}_{basename}"
                out_path = os.path.join(out_dir, out_name)
                with open(out_path, 'wb') as f:
                    f.write(z.read(name))
                out_paths.append(out_path)

    except Exception as e:
        logging.exception("Failed to extract images from DOCX %s: %s", docx_path, e)
        raise

    return out_paths
