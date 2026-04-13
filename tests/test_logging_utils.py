import unittest
import tempfile
import os
import shutil
from unittest.mock import patch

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


class TestLoggingUtils(unittest.TestCase):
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

    def test_get_user_dir_and_log_to_file(self):
        user_id = 12345
        user_dir = logging_utils.get_user_dir(user_id)
        self.assertTrue(os.path.isdir(user_dir))

        logging_utils.log_to_file(user_id, 'user', 'hello world')
        chat_log = os.path.join(user_dir, 'chat_log.txt')
        self.assertTrue(os.path.exists(chat_log))
        with open(chat_log, 'r', encoding='utf-8') as f:
            content = f.read()
        self.assertIn('USER', content)
        self.assertIn('hello world', content)

    def test_get_folder_size(self):
        user_id = 54321
        user_dir = logging_utils.get_user_dir(user_id)
        fpath = os.path.join(user_dir, 'file.bin')
        with open(fpath, 'wb') as f:
            f.write(b'a' * 1024)
        size = logging_utils.get_folder_size(user_dir)
        self.assertGreaterEqual(size, 1024)

    def test_enforce_folder_size_limit_deletes_files(self):
        user_id = 99999
        user_dir = logging_utils.get_user_dir(user_id)
        f1 = os.path.join(user_dir, 'a.bin')
        f2 = os.path.join(user_dir, 'b.bin')
        chat = os.path.join(user_dir, 'chat_log.txt')
        open(f1, 'wb').close()
        open(f2, 'wb').close()
        open(chat, 'w', encoding='utf-8').close()

        # Simulate a folder that reports as slightly over the MAX_SIZE and
        # two large files so the cleanup routine will attempt removal.
        with patch('src.logging_utils.get_folder_size', return_value=101 * 1024 * 1024):
            with patch('src.logging_utils.os.remove') as mock_remove:
                with patch('src.logging_utils.os.path.getmtime', side_effect=[1, 2]):
                    with patch('src.logging_utils.os.path.getsize', side_effect=[40 * 1024 * 1024, 40 * 1024 * 1024]):
                        logging_utils.enforce_folder_size_limit(user_dir)

                # Ensure remove was called at least once and that chat_log.txt
                # was not removed (it should be preserved).
                self.assertTrue(mock_remove.called)
                removed_paths = [call.args[0] for call in mock_remove.call_args_list]
                self.assertNotIn(chat, removed_paths)
