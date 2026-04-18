import unittest
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import tests  # import test stubs
from src import telegram_comm, config


class DummyMessage:
    def __init__(self, chat_id, message_id, text=None):
        self.chat_id = chat_id
        self.message_id = message_id
        self.text = text
        self.replies = []

    async def reply_text(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        return SimpleNamespace(message_id=self.message_id + 100)


class TestAdminTestCommand(unittest.TestCase):
    def run_handler(self, message):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None)
        handler = telegram_comm.make_test_handler('/fake/current_script.py')
        return asyncio.run(handler(update, context))

    def test_successful_run_reports_counts(self):
        user_id = config.ADMIN_USER_ID
        msg = DummyMessage(chat_id=user_id, message_id=10)

        async def fake_create(*args, **kwargs):
            class Proc:
                def __init__(self):
                    self.returncode = 0

                async def communicate(self):
                    return (b"Ran 2 tests in 0.002s\n\nOK\n\nTEST SUMMARY\nTotal: 2\nPassed: 2\nFailures: 0\nErrors: 0\n", None)

            return Proc()

        with patch('src.telegram_comm.asyncio.create_subprocess_exec', side_effect=fake_create):
            self.run_handler(msg)
            self.assertTrue(any('Total: 2' in r or 'Passed: 2' in r or 'All tests passed' in r for r in msg.replies), msg.replies)

    def test_failed_run_lists_failed_test_names(self):
        user_id = config.ADMIN_USER_ID
        msg = DummyMessage(chat_id=user_id, message_id=11)

        async def fake_create2(*args, **kwargs):
            class Proc:
                def __init__(self):
                    self.returncode = 1

                async def communicate(self):
                    return (b"Ran 3 tests in 0.003s\n\nFAIL: test_example (tests.test_sample.ExampleTest)\nERROR: test_broken (tests.test_sample.ExampleTest)\n\nFAILED (failures=1, errors=1)\n\nTEST SUMMARY\nTotal: 3\nPassed: 1\nFailures: 1\nErrors: 1\n", None)

            return Proc()

        with patch('src.telegram_comm.asyncio.create_subprocess_exec', side_effect=fake_create2):
            self.run_handler(msg)
            # Ensure at least one failing test name is present in replies
            self.assertTrue(any('test_example' in r or 'test_broken' in r for r in msg.replies), msg.replies)


if __name__ == '__main__':
    unittest.main()
