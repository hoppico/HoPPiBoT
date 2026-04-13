import unittest
import tempfile
import os
import shutil
import datetime
from types import SimpleNamespace
import asyncio
from unittest.mock import patch

from src import telegram_comm, config


class DummyMessage:
    def __init__(self, chat_id, message_id):
        self.chat_id = chat_id
        self.message_id = message_id
        self.replies = []

    async def reply_text(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        return SimpleNamespace(message_id=self.message_id + 100)


class TestMemfreeCommand(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        try:
            shutil.rmtree(self.tmpdir)
        except Exception:
            pass

    def run_memfree(self, message, args):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None, args=args)
        return asyncio.run(telegram_comm.admin_memfree(update, context))

    def test_memfree_deletes_matching_files(self):
        # Create a user folder with mixed files
        user_id = '99999'
        user_dir = os.path.join(self.tmpdir, f'user_{user_id}')
        os.makedirs(user_dir, exist_ok=True)
        files = ['a.ogg', 'b.ogg', 'c.txt', 'd.OGG']
        for f in files:
            with open(os.path.join(user_dir, f), 'w') as fh:
                fh.write('data')

        # Patch the BASE_CHAT_DIR in the telegram_comm module so handler uses our tmpdir
        with patch('src.telegram_comm.config.BASE_CHAT_DIR', self.tmpdir):
            msg = DummyMessage(chat_id=config.ADMIN_USER_ID, message_id=1)
            self.run_memfree(msg, [user_id, 'ogg'])

            # Ensure only .ogg files were deleted
            remaining = os.listdir(user_dir)
            self.assertIn('c.txt', remaining)
            self.assertNotIn('a.ogg', remaining)
            self.assertNotIn('b.ogg', remaining)
            self.assertNotIn('d.OGG', remaining)

            # Admin should have been informed of number deleted (2 or 3 depending on case-insensitivity)
            sent = '\n'.join(msg.replies)
            self.assertIn('Deleted', sent)


if __name__ == '__main__':
    unittest.main()
