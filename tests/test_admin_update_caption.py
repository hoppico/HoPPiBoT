import unittest
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import tests  # import stubs
from src import telegram_comm, config


class DummyMessage:
    def __init__(self, chat_id, message_id, text=None, caption=None, document=None, reply_to_message=None):
        self.chat_id = chat_id
        self.message_id = message_id
        self.text = text
        self.caption = caption
        self.document = document
        self.reply_to_message = reply_to_message
        self.photo = None
        self.voice = None
        self.replies = []

    async def reply_text(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        return SimpleNamespace(message_id=self.message_id + 100)


class TestAdminUpdateCaption(unittest.TestCase):
    def run_handler(self, message):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None)
        handler = telegram_comm.make_update_handler('/fake/current_script.py')
        return asyncio.run(handler(update, context))

    def test_caption_update_triggers_update(self):
        user_id = config.ADMIN_USER_ID
        doc = SimpleNamespace(file_id='file_xyz', file_name='update.zip', mime_type='application/zip')
        message = DummyMessage(chat_id=user_id, message_id=10, document=doc, caption='/update')

        with patch('src.telegram_comm.update_manager.perform_update') as mock_perform:
            async def fake_perform(document, context, path, run_tests=False):
                return 'backup.zip'
            mock_perform.side_effect = fake_perform

            with patch('src.telegram_comm.subprocess.Popen') as mock_popen:
                self.run_handler(message)

                # Confirm the success reply was sent to the admin
                self.assertTrue(any('Update successful' in r for r in message.replies), f"Replies: {message.replies}")


if __name__ == '__main__':
    unittest.main()
