import unittest
import tempfile
import os
import shutil
import asyncio

import sys
import types as _types

# Minimal import-time stubs used across test files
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

from src import periodic_tests
from src import logging_utils


class DummyBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, parse_mode=None):
        self.sent.append((chat_id, text, parse_mode))
        return True


class DummyJobApp:
    def __init__(self, bot):
        self.bot = bot


class DummyJob:
    def __init__(self, app):
        self.application = app


class TestPeriodicTests(unittest.TestCase):
    def test_run_tests_once_failing(self):
        tmpdir = tempfile.mkdtemp()
        try:
            tests_dir = os.path.join(tmpdir, 'tests')
            os.makedirs(tests_dir, exist_ok=True)
            # Create a failing tests/run_tests.py that exits non-zero
            runner = os.path.join(tests_dir, 'run_tests.py')
            with open(runner, 'w', encoding='utf-8') as f:
                f.write('import sys\nprint("failing")\nsys.exit(1)')

            rc, out = asyncio.run(periodic_tests.run_tests_once(project_root=tmpdir))
            self.assertNotEqual(rc, 0)
            self.assertIn('failing', out)
        finally:
            shutil.rmtree(tmpdir)

    def test_run_tests_once_passing(self):
        tmpdir = tempfile.mkdtemp()
        try:
            tests_dir = os.path.join(tmpdir, 'tests')
            os.makedirs(tests_dir, exist_ok=True)
            # Create a passing tests/run_tests.py that exits zero
            runner = os.path.join(tests_dir, 'run_tests.py')
            with open(runner, 'w', encoding='utf-8') as f:
                f.write('import sys\nprint("ok")\nsys.exit(0)')

            rc, out = asyncio.run(periodic_tests.run_tests_once(project_root=tmpdir))
            self.assertEqual(rc, 0)
            self.assertIn('ok', out)
        finally:
            shutil.rmtree(tmpdir)

    def test_process_test_result_sends_admin_message(self):
        tmpdir = tempfile.mkdtemp()
        try:
            logging_utils.BASE_LOG_DIR = os.path.join(tmpdir, 'logs')
            os.makedirs(logging_utils.BASE_LOG_DIR, exist_ok=True)

            bot = DummyBot()
            app = DummyJobApp(bot)
            job = DummyJob(app)

            # Simulate a failing test output
            out = 'test_foo (tests.test_mod.TestCase) ... FAIL\nFAILED (failures=1)'
            asyncio.run(periodic_tests.process_test_result(1, out, job=job))

            # Bot should have received a message to the admin
            self.assertTrue(len(bot.sent) >= 1)
            chat_id, text, pm = bot.sent[0]
            # Ensure admin id used and message contains marker
            from src.config import ADMIN_USER_ID
            self.assertEqual(chat_id, ADMIN_USER_ID)
            self.assertIn('Periodic unit tests FAILED', text)
        finally:
            shutil.rmtree(tmpdir)
