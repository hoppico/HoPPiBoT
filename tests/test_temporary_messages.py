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
    def __init__(self, file_id, content=b'%PDF-1.4 fake'):
        self.file_id = file_id
        self._content = content

    async def download_to_drive(self, path):
        with open(path, 'wb') as f:
            f.write(self._content)


class BotStub:
    def __init__(self, file_content=b'%PDF-1.4 fake'):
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


class TestTemporaryMessages(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        telegram_comm.user_conversations.clear()
        telegram_comm.user_highest_msg_id.clear()

    def tearDown(self):
        try:
            shutil.rmtree(self.tmpdir)
        except Exception:
            pass

    def run_handle(self, message, bot):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=bot)
        return asyncio.run(telegram_comm.handle_message(update, context))

    def test_thinking_message_deleted_for_regular_message(self):
        user_id = 5555
        message = DummyMessage(chat_id=user_id, message_id=10, text='Hello')
        bot = BotStub()

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.llm.chat', return_value='ok') as mock_chat:
                self.run_handle(message, bot)

                # The temporary thinking message should have been deleted
                self.assertTrue(bot.deleted)
                self.assertIn((user_id, message.message_id + 100), bot.deleted)

    def test_assistant_response_html_is_sanitized_before_send(self):
        user_id = 5656
        message = DummyMessage(chat_id=user_id, message_id=12, text='Generate formatted text')
        bot = BotStub()

        malformed_response = '<b>Ready</b> <i-fail-safe closed</i>'

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.llm.chat', return_value=malformed_response):
                self.run_handle(message, bot)

        self.assertTrue(message.replies)
        self.assertIn('&lt;i-fail-safe closed&lt;/i&gt;', message.replies[-1])
        self.assertNotIn('<i-fail-safe closed</i>', message.replies[-1])

    def test_processing_document_status_deleted_for_replied_doc(self):
        user_id = 6666
        doc = SimpleNamespace(file_id='f1', file_name='doc.pdf', mime_type='application/pdf', caption='PDF')
        replied_msg = SimpleNamespace(chat_id=user_id, message_id=1, document=doc, caption='PDF original caption', text=None)
        message = DummyMessage(chat_id=user_id, message_id=11, text='Please summarize', reply_to_message=replied_msg)

        bot = BotStub()

        def immediate_low_priority(fn, *a, timeout=None, niceness=None, on_done=None, on_error=None, on_timeout=None):
            res = fn(*a)
            if on_done:
                asyncio.get_running_loop().create_task(
                    on_done({"status": "ok", "result": res, "duration_seconds": 0.01})
                )
            return None

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.extract_text_from_pdf_inline', return_value=("", False)):
                with patch('src.telegram_comm.render_pdf_pages_to_images_inline', return_value=[]) as mock_render:
                    with patch('src.llm.chat', return_value='ok'):
                        with patch('src.telegram_comm.tasks.submit_low_priority_process', new=immediate_low_priority):
                            self.run_handle(message, bot)

                            # The document-processing status message should have been deleted
                            self.assertTrue(bot.deleted)
                            self.assertIn((user_id, message.message_id + 100), bot.deleted)

    def test_no_processing_message_on_edit_without_reply_doc(self):
        """Editing a message that is NOT a reply to a document should not
        create the 'Processing the referenced document...' status message.
        """
        user_id = 7777
        edited_msg = DummyMessage(chat_id=user_id, message_id=20, text='Edited text')
        bot = BotStub()

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.llm.chat', return_value='ok'):
                update = SimpleNamespace(message=None, edited_message=edited_msg)
                context = SimpleNamespace(bot=bot)
                asyncio.run(telegram_comm.handle_message(update, context))

                # The specific 'Processing the referenced document...' string
                # must NOT appear among the replies made on edit-only updates.
                self.assertNotIn('⌛ Processing the referenced document...', edited_msg.replies)

    def test_edit_reply_doc_processing_status_appears_and_deleted(self):
        """When editing a message that is a reply to a document, the
        hourglass processing status should be sent and subsequently deleted
        by the sequential-nuke cleanup. This ensures the UI briefly shows
        progress then removes the helper message.
        """
        user_id = 8888
        doc = SimpleNamespace(file_id='f2', file_name='doc.pdf', mime_type='application/pdf', caption='PDF')
        replied_msg = SimpleNamespace(chat_id=user_id, message_id=1, document=doc, caption='PDF original caption', text=None)
        edited_msg = DummyMessage(chat_id=user_id, message_id=21, text='Edited prompt', reply_to_message=replied_msg)

        bot = BotStub()

        def immediate_low_priority(fn, *a, timeout=None, niceness=None, on_done=None, on_error=None, on_timeout=None):
            res = fn(*a)
            if on_done:
                asyncio.get_running_loop().create_task(
                    on_done({"status": "ok", "result": res, "duration_seconds": 0.01})
                )
            return None

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.extract_text_from_pdf_inline', return_value=("", False)):
                with patch('src.telegram_comm.render_pdf_pages_to_images_inline', return_value=[]):
                    with patch('src.llm.chat', return_value='ok'):
                        with patch('src.telegram_comm.tasks.submit_low_priority_process', new=immediate_low_priority):
                            # Ensure highest seen id is above the status msg id so
                            # the sequential-nuke will attempt to delete it.
                            telegram_comm.user_highest_msg_id[user_id] = edited_msg.message_id + 100

                            update = SimpleNamespace(message=None, edited_message=edited_msg)
                            context = SimpleNamespace(bot=bot)
                            asyncio.run(telegram_comm.handle_message(update, context))

                            # The hourglass processing status should have been sent
                            self.assertIn('⌛ Processing the referenced document...', edited_msg.replies)

                            # And the bot should have attempted to delete that temporary message
                            self.assertTrue(bot.deleted)
                            self.assertIn((user_id, edited_msg.message_id + 100), bot.deleted)


if __name__ == '__main__':
    unittest.main()
