import unittest
import tempfile
import os
import shutil
import datetime
from types import SimpleNamespace
from unittest.mock import patch

import tests  # ensure stubs
from src import telegram_comm, config


class DummyMessage:
    def __init__(self, chat_id, message_id):
        self.chat_id = chat_id
        self.message_id = message_id
        self.replies = []

    async def reply_text(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        return SimpleNamespace(message_id=self.message_id + 100)

    async def reply_document(self, document=None, filename=None):
        # For tests we just record that a document would be sent
        self.replies.append(f"DOCUMENT:{filename}")
        return SimpleNamespace(message_id=self.message_id + 101)


class TestAdminLogTail(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        try:
            shutil.rmtree(self.tmpdir)
        except Exception:
            pass

    def run_adminlog(self, message):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None)
        return __import__('asyncio').run(telegram_comm.admin_log(update, context))

    def test_adminlog_includes_tail_of_latest_log(self):
        user_id = config.ADMIN_USER_ID
        msg = DummyMessage(chat_id=user_id, message_id=1)

        # Create two log files; the later one should be picked
        old = os.path.join(self.tmpdir, 'admin_log_2026-01-01.txt')
        new = os.path.join(self.tmpdir, 'admin_log_2026-04-12.txt')
        with open(old, 'w', encoding='utf-8') as f:
            f.write('\n'.join([f'old-{i}' for i in range(10)]))
        with open(new, 'w', encoding='utf-8') as f:
            f.write('\n'.join([f'new-{i}' for i in range(10)]))

        # Ensure new has newer mtime
        os.utime(new, (datetime.datetime.now().timestamp(), datetime.datetime.now().timestamp()))

        with patch('src.telegram_comm.config.BASE_LOG_DIR', self.tmpdir):
            self.run_adminlog(msg)

            # The reply should include the 'Recent admin log (tail)' section
            sent = '\n'.join(msg.replies)
            self.assertIn('Recent admin log (tail)', sent)
            # Tail should contain the last 5 lines of the 'new' file
            self.assertIn('new-5', sent)
            self.assertIn('new-9', sent)


if __name__ == '__main__':
    unittest.main()
