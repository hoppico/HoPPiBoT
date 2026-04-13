import unittest
import os
import json
from types import SimpleNamespace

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
        self.replies.append(f"DOCUMENT:{filename}")
        return SimpleNamespace(message_id=self.message_id + 101)


class TestVersionInfoInAdminLog(unittest.TestCase):
    def setUp(self):
        # Path to src/version.data
        self.version_path = os.path.join(os.path.dirname(telegram_comm.__file__), 'version.data')
        # Back up existing file if present
        self._bak = None
        if os.path.exists(self.version_path):
            with open(self.version_path, 'rb') as f:
                self._bak = f.read()

    def tearDown(self):
        # Restore backup or remove created file
        if self._bak is None:
            try:
                os.remove(self.version_path)
            except Exception:
                pass
        else:
            with open(self.version_path, 'wb') as f:
                f.write(self._bak)

    def run_adminlog(self, message):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None)
        return __import__('asyncio').run(telegram_comm.admin_log(update, context))

    def test_adminlog_includes_version(self):
        # Write a test version file
        data = {"version": "2.3.4", "date": "2026-04-13"}
        with open(self.version_path, 'w', encoding='utf-8') as f:
            json.dump(data, f)

        msg = DummyMessage(chat_id=config.ADMIN_USER_ID, message_id=10)
        self.run_adminlog(msg)

        sent = '\n'.join(msg.replies)
        self.assertIn('Version', sent)
        self.assertIn('2.3.4', sent)


if __name__ == '__main__':
    unittest.main()
