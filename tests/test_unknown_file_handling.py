import unittest
import asyncio
import tempfile
import shutil
from types import SimpleNamespace
from unittest.mock import patch

import tests  # ensure test stubs are installed
from src import telegram_comm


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


class DummyFile:
    def __init__(self, file_id, content=b''):
        self.file_id = file_id
        self._content = content

    async def download_to_drive(self, path):
        with open(path, 'wb') as f:
            f.write(self._content)


class BotStub:
    def __init__(self, file_content=b''):
        self._file_content = file_content
        self.deleted = []
        self.chat_actions = []

    async def get_file(self, file_id):
        return DummyFile(file_id, content=self._file_content)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return True

    async def send_chat_action(self, chat_id, action):
        self.chat_actions.append((chat_id, action))
        return True


class TestUnknownFileHandling(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        try:
            shutil.rmtree(self.tmpdir)
        except Exception:
            pass

    def run_handle(self, message, bot):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=bot)
        return asyncio.run(telegram_comm.handle_message(update, context))

    def test_unknown_document_type_is_rejected_and_llm_not_called(self):
        user_id = 4242
        doc = SimpleNamespace(file_id='file321', file_name='mystery.zip', mime_type='application/zip')
        message = DummyMessage(chat_id=user_id, message_id=10, document=doc)

        bot = BotStub()

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.llm.chat') as mock_chat:
                self.run_handle(message, bot)

                # LLM must not be called for unknown file formats
                self.assertFalse(mock_chat.called)

                # The user should receive an informative reply about supported formats
                replies = message.replies
                self.assertTrue(any('Unknown file format' in r or 'Unknown file' in r for r in replies), f"Unexpected replies: {replies}")


if __name__ == '__main__':
    unittest.main()
