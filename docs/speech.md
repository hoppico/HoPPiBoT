# src/speech.py — Speech-to-Text Helper

Purpose
- Thin wrapper around the configured Groq client to transcribe audio files (voice notes) uploaded by users.

Public Functions
- `transcribe_audio(voice_path: str) -> str`:
  - Reads the audio file at `voice_path` and sends it to `groq_client.audio.transcriptions.create(...)` with model `whisper-large-v3`.
  - Returns the `transcription.text` result.
  - Raises `RuntimeError` if `groq_client` is not configured (i.e. no API key present).
  - On exceptions from the client, logs the error via `log_admin_event` and re-raises to the caller so user-facing handlers can inform the user.

Implementation Notes
- The function currently reads the entire audio file into memory (calls `f.read()`). This is simple and acceptable for short Telegram voice notes; if you expect very large uploads, consider streaming.
- The module intentionally raises when `groq_client` is not configured so the higher-level handler in `src/telegram_comm.py` can reply with an appropriate user-facing message.

Testing
- Tests should patch or replace `speech.groq_client` with a fake object exposing `.audio.transcriptions.create(...)` returning an object with a `text` attribute.
- There is a unit test in `tests/test_speech.py` demonstrating a minimal mocked client.

Maintenance and Hardening
- Consider adding a configurable timeout and retry logic around the transcription call.
- Consider supporting automatic audio conversion (e.g., ensuring OGG -> WAV) if your Groq runtime prefers a specific format.

Text-to-Speech (TTS)
- `synthesize_text_to_ogg(text: str, out_path: str) -> None`:
  - Synthesizes the provided `text` into an OGG file saved at `out_path` using Groq TTS.
  - Raises `RuntimeError` if `groq_client` is not configured. On other errors the exception is logged and re-raised.
  - Uses Groq's `audio.speech.create(...)` endpoint with current Orpheus model IDs.
  - This helper is used by `src/telegram_comm` to implement the "🔊 Speak" inline button under assistant replies (now available to all users).

Current Groq TTS behavior
- Groq's current text-to-speech docs use Orpheus models, not the old PlayAI models. The default model is now `canopylabs/orpheus-v1-english` with default voice `troy`.
- If the environment still contains older model names such as `playai-tts`, `playai-tts-arabic`, or the older OpenAI-style alias `tts-1`, the helper normalizes them to current Orpheus model IDs before making the request.
- If the environment still uses the old default voice `alloy`, the helper normalizes it to `troy`.

Response format and Telegram compatibility
- Groq Orpheus currently returns `wav` output. Telegram voice notes require OGG/OPUS (or MP3/M4A).
- The helper therefore synthesizes WAV first, then converts the result to Telegram-compatible OGG/OPUS before returning.
- Conversion is done with the `ffmpeg` binary from the active Python environment (preferred) or from `PATH`.

Input length handling
- Groq Orpheus currently limits each input to 200 characters.
- Long assistant messages are split into chunks that satisfy that limit, synthesized chunk-by-chunk, concatenated as WAV, and then converted to a single OGG file.

Configuration
- `GROQ_TTS_MODEL` controls the preferred TTS model. Default: `canopylabs/orpheus-v1-english`.
- `GROQ_TTS_VOICE` controls the preferred Orpheus voice. Default: `troy`.

Improved error logging
- TTS failures and other unexpected exceptions are logged using `src.logging_utils.log_exception(...)`.
- The logger writes the calling file, function, and line number, includes the full traceback, and appends the information to the daily admin log.
- This is especially useful for diagnosing model deprecations, invalid voices, missing `ffmpeg`, and audio conversion failures.

Testing
- Patch `speech.groq_client.audio.speech.create(...)` for unit tests.
- Current tests cover:
  - missing Groq client
  - successful WAV generation plus OGG conversion
  - normalization of deprecated model/voice settings
  - text chunking for the Orpheus 200-character limit
