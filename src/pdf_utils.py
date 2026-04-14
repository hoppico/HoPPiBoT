"""PDF utilities: text extraction and page->image rendering.

This module uses PyMuPDF (imported as `fitz`) when available. It
provides two small helpers used by the Telegram layer:

- `extract_text_from_pdf(path) -> (text, has_text)` -- tries to extract
  textual content from the PDF (without OCR) and returns a boolean
  indicating whether meaningful text was found.
- `render_pdf_pages_to_images(pdf_path, out_dir, zoom=2.0, image_format='png')`
  -- renders every PDF page to a separate high-quality image and
  returns a list of generated file paths.

If `PyMuPDF` is not installed the functions raise ImportError so callers
can surface a helpful message to operators.
"""
from __future__ import annotations

import os
import datetime
import logging
from typing import List, Tuple
import multiprocessing

try:
    import fitz  # PyMuPDF
except Exception:
    fitz = None


PDF_MAX_BYTES = int(os.getenv("PDF_MAX_BYTES", 50 * 1024 * 1024))  # 50 MB default
PDF_EXTRACT_MAX_SECONDS = int(os.getenv("PDF_EXTRACT_MAX_SECONDS", 60))
PDF_RENDER_MAX_SECONDS = int(os.getenv("PDF_RENDER_MAX_SECONDS", 60))
PDF_EXTRACT_MAX_MEM = int(os.getenv("PDF_EXTRACT_MAX_MEM", 256 * 1024 * 1024))  # 256 MB
PDF_RENDER_MAX_MEM = int(os.getenv("PDF_RENDER_MAX_MEM", 512 * 1024 * 1024))  # 512 MB


def _ensure_fitz():
    if fitz is None:
        raise ImportError("PyMuPDF (fitz) is required for PDF processing. Install with: pip install PyMuPDF")


def _validate_pdf_file(pdf_path: str) -> None:
    """Basic safety checks for uploaded PDF files.

    - Verifies the file exists and begins with the PDF magic header (`%PDF-`).
    - Rejects files that exceed `PDF_MAX_BYTES` to avoid huge uploads / zip-bomb like files.
    Raises `ValueError` on validation failures.
    """
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(pdf_path)

    # Quick size check
    size = os.path.getsize(pdf_path)
    if size > PDF_MAX_BYTES:
        raise ValueError(f"PDF file too large ({size} bytes) — rejected")

    # Magic header check
    try:
        with open(pdf_path, "rb") as f:
            header = f.read(5)
    except Exception as e:
        raise ValueError(f"Could not read PDF file header: {e}")

    if not (header and header.startswith(b"%PDF-")):
        raise ValueError("File does not appear to be a PDF (missing %PDF- header)")


def _set_resource_limits(max_mem_bytes: int, cpu_seconds: int = 10) -> None:
    """Apply POSIX resource limits in a child process (best-effort).

    If `resource` is not available the call is silently ignored so the
    functions remain portable for tests on non-POSIX platforms.
    """
    try:
        import resource

        # Set maximum address space (virtual memory)
        soft, hard = max_mem_bytes, max_mem_bytes
        resource.setrlimit(resource.RLIMIT_AS, (soft, hard))

        # Limit CPU time to avoid runaway renders
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    except Exception:
        # If resource isn't available or the limits fail, continue without
        # crashing — this is a best-effort hardening step.
        pass


def _extract_worker(pdf_path: str, q: multiprocessing.Queue) -> None:
    """Worker executed in a separate process to extract text safely."""
    try:
        _set_resource_limits(PDF_EXTRACT_MAX_MEM, cpu_seconds=PDF_EXTRACT_MAX_SECONDS)
        _ensure_fitz()

        doc = fitz.open(pdf_path)
        pages = []
        for page in doc:
            try:
                pages.append(page.get_text("text") or "")
            except Exception:
                logging.exception("Failed to extract text from a PDF page inside worker: %s", pdf_path)
        doc.close()
        full_text = "\n\n".join(pages).strip()
        has_text = len(full_text) > 50
        q.put({"status": "ok", "text": full_text, "has_text": has_text})
    except Exception as e:
        q.put({"status": "error", "error": str(e)})


def extract_text_from_pdf(pdf_path: str) -> Tuple[str, bool]:
    """Extract text from a PDF using a sandboxed worker process.

    Returns `(text, has_text)` on success. Raises an exception on failure.
    """
    _validate_pdf_file(pdf_path)

    q: multiprocessing.Queue = multiprocessing.Queue()
    p = multiprocessing.Process(target=_extract_worker, args=(pdf_path, q))
    p.start()
    p.join(PDF_EXTRACT_MAX_SECONDS)
    if p.is_alive():
        p.terminate()
        p.join()
        raise RuntimeError("PDF text extraction timed out")

    if q.empty():
        raise RuntimeError("PDF extraction worker produced no result")

    res = q.get()
    if res.get("status") != "ok":
        raise RuntimeError(f"PDF extraction failed: {res.get('error')}")

    return res.get("text", ""), bool(res.get("has_text", False))


def _render_worker(pdf_path: str, out_dir: str, zoom: float, image_format: str, q: multiprocessing.Queue) -> None:
    """Worker executed in a separate process to render PDF pages into images."""
    try:
        _set_resource_limits(PDF_RENDER_MAX_MEM, cpu_seconds=PDF_RENDER_MAX_SECONDS)
        _ensure_fitz()

        if not os.path.isdir(out_dir):
            os.makedirs(out_dir, exist_ok=True)

        doc = fitz.open(pdf_path)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_paths: List[str] = []
        for i, page in enumerate(doc, start=1):
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            filename = f"pdf_{timestamp}_page_{i}.{image_format}"
            out_path = os.path.join(out_dir, filename)
            pix.save(out_path)
            out_paths.append(out_path)
        doc.close()
        q.put({"status": "ok", "paths": out_paths})
    except Exception as e:
        logging.exception("Render worker failed for %s: %s", pdf_path, e)
        q.put({"status": "error", "error": str(e)})


def render_pdf_pages_to_images(pdf_path: str, out_dir: str, zoom: float = 2.0, image_format: str = "png") -> List[str]:
    """Render each PDF page to an image file in an isolated process.

    This function validates the PDF file, then spawns a worker process
    that applies resource limits before opening and rendering the PDF.
    A timeout is enforced to avoid long-running or malicious inputs.
    """
    _validate_pdf_file(pdf_path)

    q: multiprocessing.Queue = multiprocessing.Queue()
    p = multiprocessing.Process(target=_render_worker, args=(pdf_path, out_dir, zoom, image_format, q))
    p.start()
    p.join(PDF_RENDER_MAX_SECONDS)
    if p.is_alive():
        p.terminate()
        p.join()
        raise RuntimeError("PDF rendering timed out")

    if q.empty():
        raise RuntimeError("PDF render worker produced no result")

    res = q.get()
    if res.get("status") != "ok":
        raise RuntimeError(f"PDF rendering failed: {res.get('error')}")

    return list(res.get("paths", []))
