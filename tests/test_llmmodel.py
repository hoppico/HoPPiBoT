import unittest
import asyncio
import os
from types import SimpleNamespace
from unittest.mock import patch

from src import telegram_comm, config

class DummyMessage:
    def __init__(self, chat_id, message_id, text=None, caption=None):
        self.chat_id = chat_id
        self.message_id = message_id
        self.text = text
        self.caption = caption
        self.document = None
        self.reply_to_message = None
        self.photo = None
        self.voice = None
        self.replies = []

    async def reply_text(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        return SimpleNamespace(message_id=self.message_id + 100)

class TestLLMModelCommand(unittest.TestCase):
    def run_handler(self, message, args):
        update = SimpleNamespace(message=message, edited_message=None)
        context = SimpleNamespace(bot=None, args=args)
        return asyncio.run(telegram_comm.admin_llmmodel(update, context))

    def test_llmmodel_updates_env_and_restarts(self):
        env_path = os.path.normpath(os.path.join(os.path.dirname(telegram_comm.__file__), '..', '.env'))
        # Backup existing .env if present
        orig = None
        if os.path.exists(env_path):
            with open(env_path, 'r', encoding='utf-8') as f:
                orig = f.read()

        try:
            # Create a sample .env with an existing LLM_MODEL
            with open(env_path, 'w', encoding='utf-8') as f:
                f.write('SOME_VAR=1\nLLM_MODEL=old-model:1\nOTHER=2\n')

            user_id = config.ADMIN_USER_ID
            # Use current example model string (updated per llmbot-0035)
            message = DummyMessage(chat_id=user_id, message_id=10, text='/llmmodel gemini-3-flash-preview:cloud')

            with patch('src.telegram_comm.subprocess.Popen') as mock_popen, patch('src.llm.ollama.chat') as mock_chat:
                # Simulate a successful validation inference
                mock_chat.return_value = {'message': {'content': 'ok'}}

                # Run the handler
                self.run_handler(message, ['gemini-3-flash-preview:cloud'])

                # Confirm .env now contains the new model line
                with open(env_path, 'r', encoding='utf-8') as f:
                    contents = f.read()
                self.assertIn('LLM_MODEL=gemini-3-flash-preview:cloud', contents)

                # Confirm the admin was informed with only the updated line
                self.assertTrue(any('LLM_MODEL=gemini-3-flash-preview:cloud' in r for r in message.replies), f"Replies: {message.replies}")

                # Confirm validation inference was attempted
                self.assertTrue(mock_chat.called)

                # Confirm restart was attempted
                self.assertTrue(mock_popen.called)
        finally:
            # Restore original .env
            if orig is None:
                try:
                    os.remove(env_path)
                except Exception:
                    pass
            else:
                with open(env_path, 'w', encoding='utf-8') as f:
                    f.write(orig)

if __name__ == '__main__':
    unittest.main()
