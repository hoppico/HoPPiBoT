"""Speech-to-text helpers.

This module provides transcription helpers (currently using the configured
Groq client) and a text-to-speech implementation that uses the
`edge-tts` package (Microsoft Edge online TTS) for synthesis. The
edge-tts path synthesizes WAV files and we convert them to OGG/OPUS via
`ffmpeg` so they can be sent as Telegram voice notes.

Key points:
- Transcription: remains Groq (`groq_client`) using Whisper models.
- TTS: uses `edge-tts` (see EDGE_TTS_VOICE_* env vars in `src/config.py`).
- The synthesizer chunks long inputs, synthesizes WAV chunks, concatenates
    them, and converts the final WAV to OGG/OPUS for Telegram compatibility.
"""

import io
import os
import tempfile
import uuid
import wave
import logging
import re
import sys
import shutil
import subprocess
from typing import Optional, Tuple, List
import groq
from .logging_utils import log_admin_event, log_exception
from .config import (
    groq_client,
    GROQ_TTS_MODEL,
    GROQ_TTS_VOICE,
    GROQ_TTS_MODEL_FA,
    GROQ_TTS_VOICE_FA,
    EDGE_TTS_VOICE_FA,
    EDGE_TTS_VOICE_EN,
    EDGE_TTS_VOICE_PT,
)
import asyncio


ORPHEUS_ENGLISH_MODEL = "canopylabs/orpheus-v1-english"
ORPHEUS_ARABIC_MODEL = "canopylabs/orpheus-arabic-saudi"
DEFAULT_TTS_MODEL = ORPHEUS_ENGLISH_MODEL
DEFAULT_TTS_VOICE_BY_MODEL = {
    ORPHEUS_ENGLISH_MODEL: "troy",
    ORPHEUS_ARABIC_MODEL: "abdullah",
}
MODEL_ALIASES = {
    "tts-1": ORPHEUS_ENGLISH_MODEL,
    "playai-tts": ORPHEUS_ENGLISH_MODEL,
    "playai-tts-arabic": ORPHEUS_ARABIC_MODEL,
}
VOICE_ALIASES = {
    "alloy": "troy",
}
ORPHEUS_INPUT_LIMIT = 200


def transcribe_audio(voice_path: str) -> str:
    """Transcribe the given audio file using the configured Groq client.

    The function returns the raw text produced by the model. If the Groq
    client is not configured we raise `RuntimeError` so the higher-level
    handler can reply appropriately to the user.
    """
    if not groq_client:
        # Immediately fail if no client is available; callers should catch
        # this and provide a user-facing error message or a fallback.
        raise RuntimeError("Groq client not configured")

    try:
        # Read the entire audio file into memory and send to Groq's API.
        # This is simple and acceptable for short voice notes. If you expect
        # very large files, consider streaming or chunking.
        with open(voice_path, "rb") as f:
            transcription = groq_client.audio.transcriptions.create(
                file=(voice_path, f.read()),
                model="whisper-large-v3",
                prompt="The audio may contain English or Persian (Farsi).",
            )

        return transcription.text

    except Exception as e:
        # Log the failure so admins can inspect the cause; re-raise so the
        # caller can surface an appropriate error to the end user.
        log_admin_event("error", f"Groq transcription failed for {voice_path}: {e}")
        raise


def _normalize_tts_settings(model: str, voice: str) -> tuple[str, str]:
    """Normalize legacy TTS model/voice values to current Groq Orpheus values."""
    requested_model = (model or "").strip()
    requested_voice = (voice or "").strip()

    resolved_model = MODEL_ALIASES.get(requested_model, requested_model or DEFAULT_TTS_MODEL)
    if requested_model and resolved_model != requested_model:
        log_admin_event(
            "warning",
            f"TTS model {requested_model} is deprecated or unsupported; using {resolved_model} instead.",
        )

    default_voice = DEFAULT_TTS_VOICE_BY_MODEL.get(resolved_model, "troy")
    if not requested_voice:
        resolved_voice = default_voice
    else:
        resolved_voice = VOICE_ALIASES.get(requested_voice, requested_voice)
        if resolved_voice != requested_voice:
            log_admin_event(
                "warning",
                f"TTS voice {requested_voice} is deprecated or unsupported; using {resolved_voice} instead.",
            )

    # If the selected model is Arabic but the caller left the old/default English
    # voice in place, switch to a valid Arabic voice automatically.
    if resolved_model == ORPHEUS_ARABIC_MODEL and resolved_voice == "troy":
        resolved_voice = DEFAULT_TTS_VOICE_BY_MODEL[ORPHEUS_ARABIC_MODEL]

    return resolved_model, resolved_voice


def _chunk_tts_text(text: str, limit: int = ORPHEUS_INPUT_LIMIT) -> list[str]:
    """Split text into chunks that satisfy Orpheus' 200-char input limit."""
    normalized = " ".join((text or "").split())
    if not normalized:
        return []

    chunks = []
    current = []
    current_len = 0

    for word in normalized.split(" "):
        if len(word) > limit:
            if current:
                chunks.append(" ".join(current))
                current = []
                current_len = 0
            for start in range(0, len(word), limit):
                chunks.append(word[start:start + limit])
            continue

        added_len = len(word) if not current else len(word) + 1
        if current_len + added_len > limit:
            chunks.append(" ".join(current))
            current = [word]
            current_len = len(word)
        else:
            current.append(word)
            current_len += added_len

    if current:
        chunks.append(" ".join(current))

    return chunks


def _detect_language(text: str) -> Optional[str]:
    """Detects language with priority: Persian (fa) > English (en) > Portuguese (pt).

    Rules:
    - If the text contains Persian-specific characters, return 'fa'.
    - Else if the text is mostly ASCII and contains English stopwords, return 'en'.
    - Else if the text contains Portuguese-specific words/diacritics, return 'pt'.
    - Fallback: None.

    This function favors precision for the three target languages rather
    than attempting to be a general-purpose detector.
    """
    if not text or not text.strip():
        return None

    # Persian and Arabic share many codepoints; we specifically check for
    # Persian-only letters and common Persian words to bias towards Persian
    # when possible.
    persian_chars = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
    persian_common = re.compile(r"\b(سلام|خوب|هستم|میتوانم|لطفاً|ممنون|خواهش)\b", re.IGNORECASE)

    # English heuristics
    english_stopwords = re.compile(r"\b(the|and|is|in|for|to|of|you|we|are|this)\b", re.IGNORECASE)
    ascii_letters = re.compile(r"[A-Za-z]")

    # Portuguese heuristics (Portugal): common words and diacritics
    portuguese_re = re.compile(r"\b(que|não|mais|por|com|para|seu|é)\b", re.IGNORECASE)
    portuguese_diacritics = re.compile(r"[áàãâéêíóôõúç]", re.IGNORECASE)

    # Priority 1: Persian if Persian script characters are present and
    # we detect common Persian words or a reasonable ratio of non-ASCII
    # characters.
    if persian_chars.search(text):
        # If we find clear Persian words, accept fa immediately.
        if persian_common.search(text):
            return 'fa'
        # Otherwise, if Persian/Arabic script dominates the text, assume fa.
        non_ascii = len(re.findall(r"[^\x00-\x7F]", text))
        ascii = len(re.findall(r"[A-Za-z0-9]", text))
        if non_ascii > ascii:
            return 'fa'

    # Priority 2: English when text is mostly ASCII and contains English stopwords
    if ascii_letters.search(text) and english_stopwords.search(text):
        # Ensure ASCII proportion is high to avoid false positives on short mixed strings
        ascii_count = len(re.findall(r"[A-Za-z0-9]", text))
        non_ascii_count = len(re.findall(r"[^\x00-\x7F]", text))
        if ascii_count >= max(3, non_ascii_count * 2):
            return 'en'

    # Priority 3: Portuguese if diacritics or Portuguese words present
    if portuguese_re.search(text) or portuguese_diacritics.search(text):
        return 'pt'

    return None


def detect_language(text: str) -> str | None:
    """Public alias to the internal detector for other modules to call."""
    return _detect_language(text)


def _find_ffmpeg_executable() -> str:
    """Find an ffmpeg binary, preferring the one next to the active Python."""
    candidates = [
        os.path.join(os.path.dirname(sys.executable), "ffmpeg"),
        shutil.which("ffmpeg"),
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError(
        "ffmpeg executable not found. Checked the active Python environment bin directory and PATH."
    )


def _write_binary_response_to_file(response, out_path: str) -> None:
    """Persist a Groq binary response to disk across a few SDK result shapes."""
    if hasattr(response, "write_to_file"):
        response.write_to_file(out_path)
        return

    payload = getattr(response, "audio", None) or getattr(response, "content", None) or response
    if isinstance(payload, bytes):
        with open(out_path, "wb") as f:
            f.write(payload)
        return

    if hasattr(payload, "read"):
        with open(out_path, "wb") as f:
            f.write(payload.read())
        return

    raise RuntimeError("Unexpected TTS result from groq client")


def _edge_synthesize_to_wav(text: str, wav_path: str, voice: str) -> None:
    """Synthesize `text` to a WAV file using the `edge-tts` package.

    Uses `edge_tts.Communicate.save()` which selects output format by
    filename extension. Raises RuntimeError if `edge-tts` is not
    installed.
    """
    try:
        # Import robustly so tests can inject a fake `edge_tts` object into
        # `sys.modules` (possibly as a simple namespace). Prefer importlib
        # to allow test-time substitution where `edge_tts` is not a real
        # package on disk.
        import importlib
        edge_tts_mod = importlib.import_module('edge_tts')
        Communicate = getattr(edge_tts_mod, 'Communicate', None)
        exceptions_mod = getattr(edge_tts_mod, 'exceptions', None)
        NoAudioReceived = getattr(exceptions_mod, 'NoAudioReceived', None) if exceptions_mod is not None else None

        # Fallback to explicit imports if attributes were not found
        if Communicate is None:
            from edge_tts import Communicate
            Communicate = Communicate
        if NoAudioReceived is None:
            try:
                from edge_tts.exceptions import NoAudioReceived
            except Exception:
                NoAudioReceived = None
    except Exception as e:
        raise RuntimeError("edge-tts package is required for TTS; install with `pip install edge-tts`") from e

    async def _do(use_voice: str):
        comm = Communicate(text, voice=use_voice)
        await comm.save(wav_path)

    # Primary attempt; let caller control which voice string is passed in.
    try:
        asyncio.run(_do(voice))
        return
    except NoAudioReceived as e:
        # Try an English fallback voice before giving up. This commonly
        # handles unsupported or region-restricted voices on the service.
        log_admin_event(
            "warning",
            f"edge-tts produced no audio with voice {voice}: {e}. Retrying with fallback {EDGE_TTS_VOICE_EN}",
        )
        # Remove any partially written file
        try:
            if os.path.exists(wav_path):
                os.remove(wav_path)
        except Exception:
            pass

        # If a list of available voices can be determined, try other
        # voices of the same language before giving up on the English
        # fallback.
        available = _list_edge_voices()
        tried = {voice}

        # helper to try a candidate voice and return True on success
        def _try_voice(candidate: str) -> bool:
            if not candidate or candidate in tried:
                return False
            tried.add(candidate)
            try:
                asyncio.run(_do(candidate))
                return True
            except Exception as _:
                try:
                    if os.path.exists(wav_path):
                        os.remove(wav_path)
                except Exception:
                    pass
                return False

        # Prefer other available voices of the same language
        for cand in sorted(available):
            if cand.startswith(voice.split('-')[0]) and cand not in tried:
                if _try_voice(cand):
                    return

        # Try configured English fallback
        if _try_voice(EDGE_TTS_VOICE_EN):
            return

        # Final failure: surface original error type
        log_exception("edge-tts fallback failed", e)
        raise
    except Exception as e:
        # Other errors (network, runtime) should propagate after logging
        log_exception("edge-tts synthesis error", e)
        raise


def _list_edge_voices() -> set:
    """Return a set of available edge-tts voice names.

    Attempt the CLI `edge-tts --list-voices` first (most reliable).
    If that's not available, try to introspect the installed package.
    Returns an empty set when detection is not possible.
    """
    voices = set()

    cli = shutil.which("edge-tts")
    if cli:
        try:
            proc = subprocess.run([cli, "--list-voices"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True, timeout=15)
            lines = proc.stdout.splitlines()
            # Find the separator line consisting of dashes and skip headers
            start = 0
            for i, line in enumerate(lines):
                if line.strip() and set(line.strip()) <= set("- ") and len(line.strip()) > 2:
                    start = i + 1
                    break
            for line in lines[start:]:
                line = line.strip()
                if not line:
                    continue
                m = re.match(r"^([^\s]+)", line)
                if m:
                    voices.add(m.group(1))
        except Exception:
            # best-effort; ignore CLI failures
            pass

    # Fallback: try to inspect the package for a voices listing API
    if not voices:
        try:
            import edge_tts
            if hasattr(edge_tts, "voices"):
                mod = edge_tts.voices
                if hasattr(mod, "list_voices"):
                    try:
                        vlist = mod.list_voices()
                        for v in vlist:
                            if isinstance(v, dict) and "Name" in v:
                                voices.add(v["Name"])
                            elif isinstance(v, str):
                                voices.add(v)
                    except Exception:
                        pass
        except Exception:
            pass

    return voices


def _synthesize_chunk_to_wav(text: str, wav_path: str, model: str, voice: str) -> None:
    """Compatibility wrapper: model param ignored, voice used for edge-tts."""
    _edge_synthesize_to_wav(text, wav_path, voice)


def _run_ffmpeg(command_args: list[str], failure_context: str) -> None:
    """Run ffmpeg and surface stderr when conversion fails."""
    ffmpeg_path = _find_ffmpeg_executable()
    completed = subprocess.run(
        [ffmpeg_path, "-y", *command_args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed during {failure_context}: {completed.stderr.strip() or completed.stdout.strip()}"
        )


def _combine_wav_files(wav_paths: list[str], combined_wav_path: str) -> None:
    """Concatenate one or more WAV files into a single WAV file."""
    if len(wav_paths) == 1:
        shutil.copyfile(wav_paths[0], combined_wav_path)
        return

    list_file = os.path.join(os.path.dirname(combined_wav_path), "wav_concat.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for wav_path in wav_paths:
            escaped = wav_path.replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")

    _run_ffmpeg(
        [
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            list_file,
            "-c:a",
            "pcm_s16le",
            combined_wav_path,
        ],
        "WAV concatenation",
    )


def _convert_wav_to_ogg(wav_path: str, ogg_path: str) -> None:
    """Convert WAV audio into Telegram-compatible OGG/OPUS."""
    _run_ffmpeg(
        [
            "-i",
            wav_path,
            "-vn",
            "-c:a",
            "libopus",
            "-b:a",
            "48k",
            "-ar",
            "48000",
            "-application",
            "voip",
            ogg_path,
        ],
        "WAV to OGG conversion",
    )


def synthesize_text_to_ogg(text: str, out_path: str) -> None:
    """Synthesize `text` into an OGG audio file at `out_path` using edge-tts.

    The function selects an `edge-tts` voice based on language detection
    (Persian, English (GB), Portuguese (PT)) and falls back to the
    English voice. It writes intermediate WAV chunks then converts them
    to OGG/OPUS for Telegram compatibility using ffmpeg.
    """
    # Choose an Edge TTS voice based on detected language
    detected_lang = _detect_language(text)
    if detected_lang == 'fa':
        edge_voice = EDGE_TTS_VOICE_FA
        log_admin_event("info", f"TTS input detected as Persian; using edge-tts voice {edge_voice}")
    elif detected_lang == 'pt':
        edge_voice = EDGE_TTS_VOICE_PT
    else:
        edge_voice = EDGE_TTS_VOICE_EN

    chunks = _chunk_tts_text(text)
    if not chunks:
        raise RuntimeError("No text available to synthesize")

    if len(chunks) > 1:
        log_admin_event("info", f"Splitting TTS input into {len(chunks)} chunks for edge-tts synthesis.")

    output_dir = os.path.dirname(os.path.abspath(out_path)) or os.getcwd()
    os.makedirs(output_dir, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory(dir=output_dir) as tmpdir:
            wav_chunks = []
            for index, chunk in enumerate(chunks):
                chunk_wav = os.path.join(tmpdir, f"chunk_{index:03d}.wav")
                # model argument kept for signature compatibility; ignored by edge-tts
                _synthesize_chunk_to_wav(chunk, chunk_wav, None, edge_voice)
                wav_chunks.append(chunk_wav)

            combined_wav = os.path.join(tmpdir, "combined.wav")
            _combine_wav_files(wav_chunks, combined_wav)
            _convert_wav_to_ogg(combined_wav, out_path)
    except Exception as e:
        log_exception("edge-tts synthesis failed in synthesize_text_to_ogg", e)
        raise
