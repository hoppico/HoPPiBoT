"""Configuration and shared clients for the llm_bot project.

This module centralizes environment variable loading, default values, and
the creation of API client instances used across the package. Import this
module to access configured constants and ready-to-use client objects.
"""

import os
from dotenv import load_dotenv
from groq import Groq
from tavily import TavilyClient

# Load .env into the process environment (if present). This keeps the
# rest of the code free of direct dotenv calls.
load_dotenv()

# Environment / API keys (read-only constants used by the app)
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
TAVILY_API_KEY = os.getenv('TAVILY_API_KEY')
GROQ_API_KEY = os.getenv('GROQ_API_KEY')
GROQ_TTS_MODEL = os.getenv('GROQ_TTS_MODEL', 'canopylabs/orpheus-v1-english')
GROQ_TTS_VOICE = os.getenv('GROQ_TTS_VOICE', 'troy')

# Optional per-language overrides (useful when you have a Persian-capable
# Groq/Orpheus model). If unset the default model/voice will be used.
# Optional per-language overrides (useful when you have a Persian-capable
# Groq/Orpheus model). Default to a known Persian-capable Orpheus model
# if the environment variable is not set so admins don't see a warning
# when Persian text is detected.
GROQ_TTS_MODEL_FA = os.getenv('GROQ_TTS_MODEL_FA', 'canopylabs/orpheus-v1-persian')
# Voice can be left unset; the synthesizer will fall back to the default
# GROQ_TTS_VOICE when a per-language voice is not provided.
GROQ_TTS_VOICE_FA = os.getenv('GROQ_TTS_VOICE_FA')

# Edge-TTS voice defaults. These correspond to Microsoft Edge / Azure
# neural voice names and can be overridden via environment variables.
# Pick conservative defaults for Persian, British English and Portuguese (PT).
EDGE_TTS_VOICE_FA = os.getenv('EDGE_TTS_VOICE_FA', 'fa-IR-FaridNeural')
EDGE_TTS_VOICE_EN = os.getenv('EDGE_TTS_VOICE_EN', 'en-GB-LibbyNeural')
EDGE_TTS_VOICE_PT = os.getenv('EDGE_TTS_VOICE_PT', 'pt-PT-DuarteNeural')

# ADMIN_USER_ID can be configured via env; default is maintained for local
# development. We coerce to int but fall back to the hard-coded value on error.
try:
    ADMIN_USER_ID = int(os.getenv('ADMIN_USER_ID', '204088595'))
except ValueError:
    ADMIN_USER_ID = 204088595

# Base directories for per-user chat data and internal logs. These are
# created at import time so other modules can assume their existence.
BASE_CHAT_DIR = os.getenv("BASE_CHAT_DIR", "./chats")
BASE_LOG_DIR = os.getenv("BASE_LOG_DIR", "./logs")

# Ensure directories exist (idempotent)
os.makedirs(BASE_CHAT_DIR, exist_ok=True)
os.makedirs(BASE_LOG_DIR, exist_ok=True)

# API client instances. These are set to None when no API key is provided so
# calling code can gracefully degrade (for example, skip live web searches).
# Creating the clients here avoids repeating initialization across modules.
tavily = TavilyClient(api_key=TAVILY_API_KEY) if TAVILY_API_KEY else None
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Which LLM engine to use. Read from the environment variable `ENGINE` which
# can be either 'local' or 'ollama'. Default to 'ollama' to preserve the
# previous behavior which targeted the cloud preview model by default.
OLLAMA_ACCOUNT = os.getenv('OLLAMA_ACCOUNT', 'main').lower() # main or alternative
LLM_MODEL = os.getenv('LLM_MODEL', 'gemini-3-flash-preview:cloud').lower()
# LLM engine selector: used by higher-level code to adjust behavior when
# an explicit local engine is in use (for example, to apply HTML
# sanitization rules when a local model is generating output). Valid
# values are typically 'ollama' or 'local'. Keep this separate from
# `LLM_MODEL` which controls the model identifier used for inference.
LLM_ENGINE = os.getenv('ENGINE', 'ollama').lower()
