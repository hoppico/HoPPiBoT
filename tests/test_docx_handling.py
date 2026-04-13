import unittest
import asyncio
import tempfile
import os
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
    def __init__(self, file_content=b'PK fake docx'):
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


class TestDOCXReplyHandling(unittest.TestCase):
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

    def test_reply_to_docx_with_extracted_text(self):
        user_id = 9999
        # Prepare replied-to message containing a DOCX document
        doc = SimpleNamespace(file_id='file123', file_name='doc.docx', mime_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', caption='DOCX original caption')
        replied_msg = SimpleNamespace(chat_id=user_id, message_id=1, document=doc, caption='DOCX original caption', text=None)

        # Current message is a reply with the user's prompt
        message = DummyMessage(chat_id=user_id, message_id=2, text='Please summarize this DOCX', reply_to_message=replied_msg)

        bot = BotStub()

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.extract_text_from_docx', return_value=("This is the extracted DOCX text.", True)) as mock_extract:
                with patch('src.llm.chat') as mock_chat:
                    mock_chat.return_value = 'ok'
                    self.run_handle(message, bot)

                    # Ensure llm.chat was called and the extracted text was included
                    self.assertTrue(mock_chat.called)
                    msgs = mock_chat.call_args[0][0]
                    last = msgs[-1]
                    self.assertIn('Please summarize this DOCX', last['content'])
                    self.assertIn('DOCX extracted text', last['content'])
                    self.assertIn('This is the extracted DOCX text.', last['content'])

    def test_reply_to_docx_with_embedded_images(self):
        user_id = 1111
        doc = SimpleNamespace(file_id='file999', file_name='images.docx', mime_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', caption='Images DOCX')
        replied_msg = SimpleNamespace(chat_id=user_id, message_id=10, document=doc, caption='Images DOCX', text=None)

        message = DummyMessage(chat_id=user_id, message_id=11, text='Read the embedded images and tell me what this contains', reply_to_message=replied_msg)

        bot = BotStub()

        # Create dummy image files to be "returned" by the extractor
        img1 = os.path.join(self.tmpdir, 'e1.jpg')
        img2 = os.path.join(self.tmpdir, 'e2.png')
        with open(img1, 'wb') as f:
            f.write(b'img1')
        with open(img2, 'wb') as f:
            f.write(b'img2')

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.extract_text_from_docx', return_value=("", False)):
                with patch('src.telegram_comm.extract_images_from_docx', return_value=[img1, img2]) as mock_extract_images:
                    with patch('src.llm.chat') as mock_chat:
                        mock_chat.return_value = 'ok'
                        self.run_handle(message, bot)

                        self.assertTrue(mock_extract_images.called)
                        self.assertTrue(mock_chat.called)
                        msgs = mock_chat.call_args[0][0]
                        last = msgs[-1]
                        # images should be attached to the final user message
                        self.assertIn('images', last)
                        self.assertEqual(last['images'], [img1, img2])
                        self.assertIn('Embedded images from DOCX attached', last['content'])


if __name__ == '__main__':
    unittest.main()
