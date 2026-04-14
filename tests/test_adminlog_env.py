import unittest
import os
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


class TestAdminLogEnvVars(unittest.TestCase):
    def setUp(self):
        self.env_path = os.path.normpath(os.path.join(os.path.dirname(telegram_comm.__file__), '..', '.env'))
        self._bak = None
        if os.path.exists(self.env_path):
            with open(self.env_path, 'rb') as f:
                self._bak = f.read()

    def tearDown(self):
        if self._bak is None:
            try:
                os.remove(self.env_path)
            except Exception:
                pass
        else:
            with open(self.env_path, 'wb') as f:
                f.write(self._bak)

    def run_adminlog(self, message):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None)
        return __import__('asyncio').run(telegram_comm.admin_log(update, context))

    def test_adminlog_includes_env_vars(self):
        # Create a simple .env with LLM_MODEL and OLLAMA_ACCOUNT set
        with open(self.env_path, 'w', encoding='utf-8') as f:
            f.write('LLM_MODEL=gemma4:e4b\nOLLAMA_ACCOUNT=main\n')

        msg = DummyMessage(chat_id=config.ADMIN_USER_ID, message_id=10)
        self.run_adminlog(msg)

        sent = '\n'.join(msg.replies)
        self.assertIn('LLM Model', sent)
        self.assertIn('gemma4', sent)
        self.assertIn('OLLAMA_ACCOUNT', sent)
        self.assertIn('main', sent)


if __name__ == '__main__':
    unittest.main()
