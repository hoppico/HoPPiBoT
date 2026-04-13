import unittest
import tempfile
import os
from types import SimpleNamespace

# Minimal stubs to avoid requiring external packages during import
import sys
import types as _types
_m = _types.ModuleType('dotenv')
_m.load_dotenv = lambda: None
sys.modules.setdefault('dotenv', _m)
_m = _types.ModuleType('groq')
class Groq:
    def __init__(self, api_key=None):
        pass
_m.Groq = Groq
sys.modules.setdefault('groq', _m)
_m = _types.ModuleType('tavily')
class TavilyClient:
    def __init__(self, api_key=None):
        pass
_m.TavilyClient = TavilyClient
sys.modules.setdefault('tavily', _m)
_m = _types.ModuleType('ollama')
def _ollama_chat(*args, **kwargs):
    return {'message': {'content': 'stub'}}
_m.chat = _ollama_chat
sys.modules.setdefault('ollama', _m)

from src import speech


class TestSpeech(unittest.TestCase):
    def test_transcribe_raises_when_no_client(self):
        orig = speech.groq_client
        speech.groq_client = None
        try:
            with self.assertRaises(RuntimeError):
                speech.transcribe_audio('nonexistent.ogg')
        finally:
            speech.groq_client = orig

    def test_transcribe_returns_text_with_mocked_client(self):
        tmp = tempfile.NamedTemporaryFile(delete=False)
        try:
            tmp.write(b'fake audio content')
            tmp.close()
            orig = speech.groq_client
            speech.groq_client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(text='recognized'))))
            try:
                res = speech.transcribe_audio(tmp.name)
                self.assertEqual(res, 'recognized')
            finally:
                speech.groq_client = orig
        finally:
            os.unlink(tmp.name)
