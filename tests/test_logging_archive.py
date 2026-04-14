import unittest
import tempfile
import os
import shutil
import zipfile

# Provide minimal import-time stubs so tests can import `src.*` without
# installing third-party packages used by the application.
import sys
import types
_m = types.ModuleType('dotenv')
_m.load_dotenv = lambda: None
sys.modules.setdefault('dotenv', _m)
_m = types.ModuleType('groq')
class Groq:
    def __init__(self, api_key=None):
        pass
_m.Groq = Groq
sys.modules.setdefault('groq', _m)
_m = types.ModuleType('tavily')
class TavilyClient:
    def __init__(self, api_key=None):
        pass
_m.TavilyClient = TavilyClient
sys.modules.setdefault('tavily', _m)
_m = types.ModuleType('ollama')
def _ollama_chat(*args, **kwargs):
    return {'message': {'content': 'stub'}}
_m.chat = _ollama_chat
sys.modules.setdefault('ollama', _m)

from src import logging_utils


class TestLoggingArchive(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.chats_dir = os.path.join(self.tmpdir, 'chats')
        self.logs_dir = os.path.join(self.tmpdir, 'logs')
        os.makedirs(self.chats_dir, exist_ok=True)
        os.makedirs(self.logs_dir, exist_ok=True)

        # Patch module-level constants used inside logging_utils so tests
        # operate in a temporary directory rather than the real project
        logging_utils.BASE_CHAT_DIR = self.chats_dir
        logging_utils.BASE_LOG_DIR = self.logs_dir

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def test_chat_log_rotation_archives_to_zip(self):
        user_id = 11111
        user_dir = logging_utils.get_user_dir(user_id)
        chat_path = os.path.join(user_dir, 'chat_log.txt')

        # Create an oversized chat log (>500KB)
        size = 500 * 1024 + 100
        with open(chat_path, 'w', encoding='utf-8') as f:
            chunk = 'x' * 1024
            written = 0
            while written < size:
                f.write(chunk)
                written += len(chunk)

        # Trigger a log write which should rotate and archive the old file
        logging_utils.log_to_file(user_id, 'user', 'fresh message')

        # New chat_log.txt should exist and contain the new message
        self.assertTrue(os.path.exists(chat_path))
        with open(chat_path, 'r', encoding='utf-8') as f:
            content = f.read()
        self.assertIn('fresh message', content)

        # archive.zip should exist and contain at least one chat_log entry
        archive = os.path.join(user_dir, 'archive.zip')
        self.assertTrue(os.path.exists(archive))
        with zipfile.ZipFile(archive, 'r') as z:
            names = z.namelist()
        self.assertTrue(any(name.startswith('chat_log') for name in names))

        # Ensure there are no leftover dated chat_log files in the folder
        for fn in os.listdir(user_dir):
            if fn.startswith('chat_log-') and fn.endswith('.txt'):
                self.fail('Found dated chat_log file still present: ' + fn)
