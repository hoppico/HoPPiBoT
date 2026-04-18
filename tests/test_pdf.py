"""Combined PDF-related tests: handler integration, timeouts and security checks.

This file consolidates tests that exercised PDF handling into one module
to reduce the number of small test files and improve discoverability.
"""
import unittest
import asyncio
import tempfile
import os
import shutil
import time
from types import SimpleNamespace
from unittest.mock import patch

import tests  # ensure test stubs are installed
from src import telegram_comm
from src import tasks as tasks_module
from src import pdf_utils


def _return_value(value):
    return value


def _sleep_long(delay_seconds):
    time.sleep(delay_seconds)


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


class TestPDFReplyHandling(unittest.TestCase):
    """Integration-style tests for replying to PDF documents."""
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

    def test_reply_to_pdf_with_extracted_text(self):
        user_id = 9999
        # Prepare replied-to message containing a PDF document
        doc = SimpleNamespace(file_id='file123', file_name='doc.pdf', mime_type='application/pdf', caption='PDF original caption')
        replied_msg = SimpleNamespace(chat_id=user_id, message_id=1, document=doc, caption='PDF original caption', text=None)

        # Current message is a reply with the user's prompt
        message = DummyMessage(chat_id=user_id, message_id=2, text='Please summarize this PDF', reply_to_message=replied_msg)

        bot = BotStub()

        def immediate_low_priority(fn, *a, timeout=None, niceness=None, on_done=None, on_error=None, on_timeout=None):
            try:
                res = fn(*a)
                if on_done:
                    asyncio.get_running_loop().create_task(
                        on_done({"status": "ok", "result": res, "duration_seconds": 0.01})
                    )
            except Exception as exc:
                if on_error:
                    asyncio.get_running_loop().create_task(
                        on_error({"status": "error", "error": str(exc), "duration_seconds": 0.01})
                    )
            return None

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.extract_text_from_pdf_inline', return_value=("This is the extracted PDF text.", True)) as mock_extract:
                with patch('src.llm.chat') as mock_chat:
                    mock_chat.return_value = 'ok'
                    with patch('src.telegram_comm.tasks.submit_low_priority_process', new=immediate_low_priority):
                        self.run_handle(message, bot)

                    # Ensure llm.chat was called and the extracted text was included
                    self.assertTrue(mock_chat.called)
                    msgs = mock_chat.call_args[0][0]
                    self.assertGreaterEqual(len(msgs), 1)
                    last = msgs[-1]
                    self.assertIn('Please summarize this PDF', last['content'])
                    self.assertIn('PDF extracted text', last['content'])
                    self.assertIn('This is the extracted PDF text.', last['content'])

    def test_reply_to_pdf_with_page_images(self):
        user_id = 1111
        doc = SimpleNamespace(file_id='file999', file_name='scanned.pdf', mime_type='application/pdf', caption='Scanned PDF')
        replied_msg = SimpleNamespace(chat_id=user_id, message_id=10, document=doc, caption='Scanned PDF', text=None)

        message = DummyMessage(chat_id=user_id, message_id=11, text='Read the images and tell me what this contains', reply_to_message=replied_msg)

        bot = BotStub()

        # Create dummy image files to be "returned" by the renderer
        img1 = os.path.join(self.tmpdir, 'p1.jpg')
        img2 = os.path.join(self.tmpdir, 'p2.jpg')
        with open(img1, 'wb') as f:
            f.write(b'jpg1')
        with open(img2, 'wb') as f:
            f.write(b'jpg2')

        def immediate_low_priority(fn, *a, timeout=None, niceness=None, on_done=None, on_error=None, on_timeout=None):
            res = fn(*a)
            if on_done:
                asyncio.get_running_loop().create_task(
                    on_done({"status": "ok", "result": res, "duration_seconds": 0.01})
                )
            return None

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.extract_text_from_pdf_inline', return_value=("", False)):
                with patch('src.telegram_comm.render_pdf_pages_to_images_inline', return_value=[img1, img2]) as mock_render:
                    with patch('src.llm.chat') as mock_chat:
                        mock_chat.return_value = 'ok'
                        with patch('src.telegram_comm.tasks.submit_low_priority_process', new=immediate_low_priority):
                            self.run_handle(message, bot)
                        self.assertTrue(mock_render.called)
                        self.assertTrue(mock_chat.called)
                        msgs = mock_chat.call_args[0][0]
                        last = msgs[-1]
                        # images should be attached to the final user message
                        self.assertIn('images', last)
                        self.assertEqual(last['images'], [img1, img2])
                        self.assertIn('Attached PDF pages included as images', last['content'])
                        # The original document caption should be included in the prompt
                        self.assertIn(doc.caption, last['content'])

                        # Temporary JPGs generated for the PDF should be removed
                        # after the bot replied to the user's prompt.
                        self.assertFalse(os.path.exists(img1), msg=f"Expected {img1} to be removed")
                        self.assertFalse(os.path.exists(img2), msg=f"Expected {img2} to be removed")

    def test_pdf_timeout_notifies_user(self):
        user_id = 2121
        doc = SimpleNamespace(file_id='timeout-file', file_name='large.pdf', mime_type='application/pdf', caption='Large PDF')
        message = DummyMessage(chat_id=user_id, message_id=21, caption='Please summarize', document=doc)
        bot = BotStub()

        def timeout_low_priority(fn, *a, timeout=None, niceness=None, on_done=None, on_error=None, on_timeout=None):
            if on_timeout:
                asyncio.get_running_loop().create_task(
                    on_timeout({"status": "timeout", "duration_seconds": 120.0, "timeout_seconds": 120})
                )
            return None

        with patch('src.telegram_comm.get_user_dir', return_value=self.tmpdir):
            with patch('src.telegram_comm.tasks.submit_low_priority_process', new=timeout_low_priority):
                self.run_handle(message, bot)

        self.assertTrue(
            any('background processing budget' in reply for reply in message.replies),
            msg=f'Expected timeout notification in replies, got: {message.replies}',
        )


class TestPDFTimeouts(unittest.TestCase):
    """Unit checks for configured PDF timeout constants."""
    def test_timeouts_at_least_60_seconds(self):
        self.assertGreaterEqual(pdf_utils.PDF_EXTRACT_MAX_SECONDS, 60)
        self.assertGreaterEqual(pdf_utils.PDF_RENDER_MAX_SECONDS, 60)


class TestLowPriorityProcessRunner(unittest.TestCase):
    def test_run_low_priority_process_returns_child_result(self):
        result = tasks_module.run_low_priority_process(_return_value, "ok", timeout=2, niceness=1)

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['result'], 'ok')
        self.assertIn('duration_seconds', result)

    def test_run_low_priority_process_times_out(self):
        result = tasks_module.run_low_priority_process(_sleep_long, 2.0, timeout=1, niceness=1)

        self.assertEqual(result['status'], 'timeout')
        self.assertGreaterEqual(result['duration_seconds'], 1.0)


class TestPDFUtilsSecurity(unittest.TestCase):
    """Security checks for the PDF helper (magic header and size limits)."""
    def test_magic_header_rejected(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, 'not_a_pdf.bin')
        with open(p, 'wb') as f:
            f.write(b'NOTPDFDATA')
        with self.assertRaises(ValueError):
            pdf_utils.extract_text_from_pdf(p)

    def test_oversized_rejected(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, 'big.pdf')
        # Create a small PDF-like file but then lower the max allowed size
        with open(p, 'wb') as f:
            f.write(b'%PDF-1.4\n' + b'0' * 200)
        # Force the module to reject small files by overriding the constant
        orig = pdf_utils.PDF_MAX_BYTES
        try:
            pdf_utils.PDF_MAX_BYTES = 10
            with self.assertRaises(ValueError):
                pdf_utils.extract_text_from_pdf(p)
        finally:
            pdf_utils.PDF_MAX_BYTES = orig


if __name__ == '__main__':
    unittest.main()
