# src/llm.py — LLM and Web-Search Wrapper

Purpose
- Encapsulate calls to the local LLM runtime (Ollama) and to the Tavily web-search client. Centralizing these calls keeps the rest of the codebase small and makes it easier to stub or swap runtimes.

Public Functions
- `get_web_search(query: str) -> str`:
  - If `tavily` is not configured, returns a short placeholder string indicating search is unavailable.
  - Otherwise, calls `tavily.search(...)` and converts returned results into a plain-text context block suitable for inclusion in an LLM system prompt.
  - Will log and return a short failure message if Tavily raises an exception.

- `chat(messages: list) -> str`:
  - Sends `messages` directly to `ollama.chat(...)` (the local LLM) and returns the assistant text from `response['message']['content']`.
  - On failure, logs an error and re-raises the exception so calling code can decide how to inform the user.

- Important Details
 - Important Details
 - Model selection is now configurable via the `LLM_MODEL` environment variable (exposed as `LLM_MODEL` in `src.config`).
 - Set `LLM_MODEL` to the desired Ollama model id (for example `gemma4:e4b` for a local-style model or `gemini-3-flash-preview:cloud` for the default cloud model).
 - The `OLLAMA_ACCOUNT` environment variable controls whether the wrapper
   uses the default `ollama.chat(...)` function or constructs an explicit
   `ollama.Client` to route requests through an alternate account. Set
   `OLLAMA_ACCOUNT=alternative` and provide `OLLAMA_ALTERNATIVE_API_KEY` to
   use the alternate client. The alternate client is created with
   `host='https://api.ollama.com'` and headers including
   `Authorization: Bearer <OLLAMA_ALTERNATIVE_API_KEY>`.
   The alternative client is created with `host='https://api.ollama.com'` and
   headers including `Authorization: Bearer <OLLAMA_ALTERNATIVE_API_KEY>`. This
   option is provided to route requests through an alternate Ollama account
   (for example, to bypass local or weekly usage limits).
- `get_web_search` normalizes the query a bit and limits results; it returns a text snippet that is appended to the system prompt used by `src/telegram_comm`.

Testing
- Unit tests should patch `src.llm.ollama.chat` and `src.llm.tavily` to verify behavior under success and failure conditions (see `tests/test_llm.py`).
 - Unit tests should patch `src.llm.ollama.chat`, `src.llm.Client` (for the
   `alternative` engine) and `src.llm.tavily` to verify behavior under success
   and failure conditions (see `tests/test_llm.py`).

Maintenance Recommendations
- If you move to a cloud LLM or a different local runtime, keep this thin wrapper and adapt the internals rather than changing callers.
- Consider adding rate-limiting and caching for web search results to avoid excessive external requests.
