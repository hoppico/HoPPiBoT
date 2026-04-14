# src/config.py — Configuration and Shared Clients

Purpose
- Centralize environment loading, default values, directory creation, and construction of thin client instances used by the rest of the codebase.

Exposed Constants & Objects
- `TELEGRAM_TOKEN` (str|None): Telegram bot token read from the environment.
- `TAVILY_API_KEY` (str|None): API key for Tavily web search.
- `GROQ_API_KEY` (str|None): API key for Groq transcription.
- `GROQ_TTS_MODEL` (str): Preferred Groq text-to-speech model. Defaults to `canopylabs/orpheus-v1-english`.
- `GROQ_TTS_VOICE` (str): Preferred Groq TTS voice. Defaults to `troy`.
- `ADMIN_USER_ID` (int): Telegram user ID allowed to run admin commands (defaults to 204088595 if not set or invalid).
- `BASE_CHAT_DIR` (str): Directory used to store per-user data (default `./chats`).
- `BASE_LOG_DIR` (str): Directory used for internal/admin logs (default `./logs`).
- `tavily` (TavilyClient | None): Instance of `TavilyClient` when `TAVILY_API_KEY` is present, otherwise `None`.
- `groq_client` (Groq | None): Instance of `Groq` when `GROQ_API_KEY` is present, otherwise `None`.
 - `LLM_MODEL` (str): The configured model identifier used for inference (for example `gemini-3-flash-preview:cloud` or a local model id).
 - `OLLAMA_ACCOUNT` (str): Which Ollama account to use; when set to `alternative` the wrapper may construct an alternative client.
 - `LLM_ENGINE` (str): The chosen LLM engine read from the `ENGINE` environment variable. Can be `local` or `ollama`. Defaults to `ollama`.

Behavior
- Calls `load_dotenv()` at import time so `.env` values are available in `os.environ` during local development.
- Ensures `BASE_CHAT_DIR` and `BASE_LOG_DIR` exist by calling `os.makedirs(..., exist_ok=True)` during import — other modules can safely assume these directories exist.
- Client constructors are performed at import time and set to `None` when keys are not present so the rest of the code can gracefully degrade.
- The TTS-related environment values are intentionally read at import time as simple constants. The speech layer normalizes older model aliases (for example `playai-tts`) to current Orpheus model IDs at runtime.

Notes / Maintenance
- Because this module performs I/O at import time (directory creation and client construction), keep it lightweight to avoid surprising side effects during test discovery. Tests often stub these objects.
- If you add additional clients or credentials, prefer lazy initialization or factory functions to reduce side effects during import and make testing easier.

Test Hints
- Tests should patch `os.environ` or assign values before importing `src.config` to control behavior.
- For unit tests stub out `TavilyClient`/`Groq` or run with stubs in `tests/__init__.py` (current approach in tests folder).
