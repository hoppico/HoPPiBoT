import unittest
import tempfile
import os
import shutil
import asyncio
import io
import zipfile

# Import-time stubs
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

from types import SimpleNamespace
from src import update_manager
from src import logging_utils


class DummyFile:
    def __init__(self, content: bytes):
        self._content = content

    async def download_to_drive(self, path: str):
        with open(path, 'wb') as f:
            f.write(self._content)


class DummyBot:
    def __init__(self, content: bytes):
        self._content = content

    async def get_file(self, file_id: str):
        return DummyFile(self._content)


class DummyContext:
    def __init__(self, bot):
        self.bot = bot


class TestUpdateManagerZipInvalid(unittest.TestCase):
    def test_zip_missing_bot_py_raises(self):
        tmpdir = tempfile.mkdtemp()
        try:
            # Create current project layout
            current_script = os.path.join(tmpdir, 'bot.py')
            with open(current_script, 'w', encoding='utf-8') as f:
                f.write('old main')

            srcdir = os.path.join(tmpdir, 'src')
            os.makedirs(srcdir, exist_ok=True)
            old_file = os.path.join(srcdir, 'module.py')
            with open(old_file, 'w', encoding='utf-8') as f:
                f.write('old module')

            # Build a zip bytes WITHOUT bot.py (only src/module.py)
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('src/module.py', 'print("new module")\n')
            zip_bytes = bio.getvalue()

            # Prepare Dummy bot/context and document with .zip filename
            dummy_bot = DummyBot(zip_bytes)
            context = DummyContext(dummy_bot)
            document = SimpleNamespace(file_id='dummy', file_name='update.zip')

            # Ensure logging writes to tmpdir to avoid permission issues
            logging_utils.BASE_LOG_DIR = os.path.join(tmpdir, 'logs')
            os.makedirs(logging_utils.BASE_LOG_DIR, exist_ok=True)

            with self.assertRaises(RuntimeError):
                asyncio.run(update_manager.perform_update(document, context, current_script))

        finally:
            shutil.rmtree(tmpdir)

    def test_zip_missing_src_raises(self):
        tmpdir = tempfile.mkdtemp()
        try:
            current_script = os.path.join(tmpdir, 'bot.py')
            with open(current_script, 'w', encoding='utf-8') as f:
                f.write('old main')

            # Build a zip bytes WITHOUT src/ (only bot.py)
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('bot.py', 'print("new main")\n')
            zip_bytes = bio.getvalue()

            dummy_bot = DummyBot(zip_bytes)
            context = DummyContext(dummy_bot)
            document = SimpleNamespace(file_id='dummy', file_name='update.zip')

            logging_utils.BASE_LOG_DIR = os.path.join(tmpdir, 'logs')
            os.makedirs(logging_utils.BASE_LOG_DIR, exist_ok=True)

            with self.assertRaises(RuntimeError):
                asyncio.run(update_manager.perform_update(document, context, current_script))

        finally:
            shutil.rmtree(tmpdir)
