import unittest
import tempfile
import os
import shutil
import asyncio
import io
import zipfile

# Import-time stubs (same as other tests to avoid optional deps)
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


class TestUpdateManagerSafetyCheck(unittest.TestCase):
    def test_safety_check_fails_aborts_update(self):
        tmpdir = tempfile.mkdtemp()
        try:
            # Current project layout
            current_script = os.path.join(tmpdir, 'bot.py')
            with open(current_script, 'w', encoding='utf-8') as f:
                f.write('old main')

            srcdir = os.path.join(tmpdir, 'src')
            os.makedirs(srcdir, exist_ok=True)
            version_file = os.path.join(srcdir, 'version.data')
            with open(version_file, 'w', encoding='utf-8') as vf:
                vf.write('{"version": "1.2.0", "date": "2026-04-14"}')

            # Build a zip with a failing tests/run_tests.py
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('bot.py', 'print("new main")\n')
                zf.writestr('src/module.py', 'print("new module")\n')
                # failing test runner
                zf.writestr('tests/run_tests.py', 'import sys\nprint("failing")\nsys.exit(1)')
            zip_bytes = bio.getvalue()

            dummy_bot = DummyBot(zip_bytes)
            context = DummyContext(dummy_bot)
            document = SimpleNamespace(file_id='dummy', file_name='update.zip')

            logging_utils.BASE_LOG_DIR = os.path.join(tmpdir, 'logs')
            os.makedirs(logging_utils.BASE_LOG_DIR, exist_ok=True)

            with self.assertRaises(RuntimeError):
                asyncio.run(update_manager.perform_update(document, context, current_script, run_tests=True))

            # Ensure original script was not overwritten
            with open(current_script, 'r', encoding='utf-8') as f:
                data = f.read()
            self.assertIn('old main', data)

        finally:
            shutil.rmtree(tmpdir)

    def test_safety_check_passes_allows_update(self):
        tmpdir = tempfile.mkdtemp()
        try:
            # Current project layout
            current_script = os.path.join(tmpdir, 'bot.py')
            with open(current_script, 'w', encoding='utf-8') as f:
                f.write('old main')

            srcdir = os.path.join(tmpdir, 'src')
            os.makedirs(srcdir, exist_ok=True)
            version_file = os.path.join(srcdir, 'version.data')
            with open(version_file, 'w', encoding='utf-8') as vf:
                vf.write('{"version": "1.2.1", "date": "2026-04-14"}')

            # Build a zip with a passing tests/run_tests.py
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('bot.py', 'print("new main")\n')
                zf.writestr('src/module.py', 'print("new module")\n')
                # passing test runner
                zf.writestr('tests/run_tests.py', 'import sys\nprint("ok")\nsys.exit(0)')
            zip_bytes = bio.getvalue()

            dummy_bot = DummyBot(zip_bytes)
            context = DummyContext(dummy_bot)
            document = SimpleNamespace(file_id='dummy', file_name='update.zip')

            logging_utils.BASE_LOG_DIR = os.path.join(tmpdir, 'logs')
            os.makedirs(logging_utils.BASE_LOG_DIR, exist_ok=True)

            backup_filename = asyncio.run(update_manager.perform_update(document, context, current_script, run_tests=True))

            # Confirm update applied
            with open(current_script, 'r', encoding='utf-8') as f:
                self.assertIn('new main', f.read())

            # Backup created
            backup_path = os.path.join(tmpdir, 'Older_versions', backup_filename)
            self.assertTrue(os.path.exists(backup_path))

        finally:
            shutil.rmtree(tmpdir)
