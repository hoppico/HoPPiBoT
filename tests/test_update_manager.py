import unittest
import tempfile
import os
import shutil
import asyncio
import io
import zipfile

# Import-time stubs (duplicate-safe when tests/__init__.py is present)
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


class TestUpdateManagerZip(unittest.TestCase):
    """Valid zip updates replace files and create a versioned backup."""
    def test_zip_update_replaces_files_and_creates_backup(self):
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

            # Add docs and tests folders to the current layout
            docs_dir = os.path.join(tmpdir, 'docs')
            os.makedirs(docs_dir, exist_ok=True)
            old_doc = os.path.join(docs_dir, 'old_doc.md')
            with open(old_doc, 'w', encoding='utf-8') as f:
                f.write('old documentation')

            tests_dir = os.path.join(tmpdir, 'tests')
            os.makedirs(tests_dir, exist_ok=True)
            old_test = os.path.join(tests_dir, 'old_test.py')
            with open(old_test, 'w', encoding='utf-8') as f:
                f.write('print("old test")')

            # Build a zip bytes with new bot.py and src/module.py contents
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('bot.py', 'print("new main")\n')
                zf.writestr('src/module.py', 'print("new module")\n')
                zf.writestr('docs/new_doc.md', '# new doc')
                zf.writestr('tests/new_test.py', 'print("new test")')
            zip_bytes = bio.getvalue()

            # Create a src/version.data so the update manager can include
            # the current version in the backup filename. Use a distinctive
            # version so the test can assert the version is present.
            version_file = os.path.join(srcdir, 'version.data')
            with open(version_file, 'w', encoding='utf-8') as vf:
                vf.write('{"version": "1.1.3", "date": "2026-04-13"}')

            # Prepare Dummy bot/context and document with .zip filename
            dummy_bot = DummyBot(zip_bytes)
            context = DummyContext(dummy_bot)
            document = SimpleNamespace(file_id='dummy', file_name='update.zip')

            # Ensure logging writes to tmpdir to avoid permission issues
            logging_utils.BASE_LOG_DIR = os.path.join(tmpdir, 'logs')
            os.makedirs(logging_utils.BASE_LOG_DIR, exist_ok=True)

            backup_filename = asyncio.run(update_manager.perform_update(document, context, current_script))

            # Ensure the returned backup filename includes the version we wrote
            self.assertIn('1.1.3', backup_filename)

            # Backup should be inside Older_versions
            backup_path = os.path.join(tmpdir, 'Older_versions', backup_filename)
            self.assertTrue(os.path.exists(backup_path))

            # Check files were replaced
            with open(current_script, 'r', encoding='utf-8') as f:
                self.assertIn('new main', f.read())
            with open(os.path.join(tmpdir, 'src', 'module.py'), 'r', encoding='utf-8') as f:
                self.assertIn('new module', f.read())

            # Check docs and tests were replaced and backup contains old files
            with zipfile.ZipFile(backup_path, 'r') as zf:
                members = zf.namelist()
                self.assertIn('docs/old_doc.md', members)
                self.assertIn('tests/old_test.py', members)

            with open(os.path.join(tmpdir, 'docs', 'new_doc.md'), 'r', encoding='utf-8') as f:
                self.assertIn('new doc', f.read())
            with open(os.path.join(tmpdir, 'tests', 'new_test.py'), 'r', encoding='utf-8') as f:
                self.assertIn('new test', f.read())

        finally:
            shutil.rmtree(tmpdir)


class TestUpdateManagerZipInvalid(unittest.TestCase):
    """Invalid archives (missing required entries) should raise RuntimeError."""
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


class TestUpdateManagerSafetyCheck(unittest.TestCase):
    """When run_tests=True the manager should abort on failing preflight tests."""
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


if __name__ == '__main__':
    unittest.main()
