import unittest
import asyncio
import tempfile
import os
from types import SimpleNamespace
from unittest.mock import patch

import tests  # ensure tests package __init__ runs and installs stubs
from src import telegram_comm, speech, config


class DummyMessage:
    def __init__(self, chat_id, message_id, text):
        self.chat_id = chat_id
        self.message_id = message_id
        self.text = text
        self.replies = []

    async def reply_text(self, text, parse_mode=None):
        self.replies.append(text)
        return SimpleNamespace(message_id=self.message_id)


class DummyQuery:
    def __init__(self, user_id, data, text):
        self.from_user = SimpleNamespace(id=user_id)
        self.data = data
        self.message = DummyMessage(user_id, 1, text)
        self.answered = False

    async def answer(self, text=None, show_alert=False):
        self.answered = True


class BotStub:
    def __init__(self):
        self.sent_voice = []
        self.sent_messages = []
        self.deleted = []

    async def send_voice(self, chat_id, voice):
        # read the file-like object's content
        data = voice.read()
        self.sent_voice.append((chat_id, data))
        return SimpleNamespace(message_id=123)

    async def send_message(self, chat_id, text, reply_to_message_id=None):
        self.sent_messages.append((chat_id, text))
        return SimpleNamespace(message_id=456)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return True


class TestTelegramTTSCallback(unittest.TestCase):
    def test_admin_tts_callback_synthesizes_and_sends_voice(self):
        admin_id = 424242
        # Ensure ADMIN_USER_ID is set to a different value so the test
        # verifies non-admin users can invoke TTS (TTS is public now).
        orig_admin = config.ADMIN_USER_ID
        config.ADMIN_USER_ID = orig_admin + 1

        update = SimpleNamespace(callback_query=DummyQuery(admin_id, 'tts', 'Hello, how are you'))
        bot = BotStub()
        context = SimpleNamespace(bot=bot)

        # Provide a temp directory for get_user_dir
        tmpdir = tempfile.mkdtemp()
        try:
            # Patch get_user_dir to return our tempdir and patch TTS to write a file
            def fake_synthesize(text, path):
                with open(path, 'wb') as f:
                    f.write(b'fakeogg')

            with patch('src.telegram_comm.get_user_dir', return_value=tmpdir):
                    def immediate_submit(fn, *a, on_done=None, on_error=None):
                        # Run heavy job synchronously in tests
                        res = fn(*a)
                        if on_done:
                            try:
                                loop = asyncio.get_running_loop()
                                loop.create_task(on_done(res))
                            except RuntimeError:
                                pass
                        return None

                    with patch('src.speech.synthesize_text_to_ogg', new=fake_synthesize):
                        with patch('src.telegram_comm.tasks.submit', new=immediate_submit):
                            asyncio.run(telegram_comm.admin_button_callback(update, context))

            # Ensure the temporary 'Generating...' reply was posted
            self.assertTrue(update.callback_query.message.replies)
            self.assertIn('Generating speech', update.callback_query.message.replies[0])
            self.assertIn('detected language', update.callback_query.message.replies[0])

            # Ensure bot sent a voice and temporary message was deleted
            self.assertTrue(bot.sent_voice)
            chat_id, data = bot.sent_voice[0]
            self.assertEqual(chat_id, admin_id)
            self.assertEqual(data, b'fakeogg')
            # deletion attempted for the temporary message
            self.assertTrue(bot.deleted)
        finally:
            config.ADMIN_USER_ID = orig_admin
            try:
                # cleanup generated file(s)
                for f in os.listdir(tmpdir):
                    os.unlink(os.path.join(tmpdir, f))
                os.rmdir(tmpdir)
            except Exception:
                pass
