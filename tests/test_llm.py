import unittest
from unittest.mock import patch

# Minimal stubs for third-party modules imported by `src` at import time.
import sys
import types
_m = types.ModuleType('dotenv')
_m.load_dotenv = lambda: None
sys.modules.setdefault('dotenv', _m)
_m = types.ModuleType('groq')
class Groq:
    def __init__(self, api_key=None):
        pass
_m.Groq = Groq
sys.modules.setdefault('groq', _m)
_m = types.ModuleType('tavily')
class TavilyClient:
    def __init__(self, api_key=None):
        pass
_m.TavilyClient = TavilyClient
sys.modules.setdefault('tavily', _m)
_m = types.ModuleType('ollama')
def _ollama_chat(*args, **kwargs):
    return {'message': {'content': 'stub'}}
_m.chat = _ollama_chat
class FakeClient:
    def __init__(self, host=None, headers=None):
        self.host = host
        self.headers = headers
    def chat(self, model=None, messages=None):
        return {'message': {'content': 'stub'}}
_m.Client = FakeClient
sys.modules.setdefault('ollama', _m)

from src import llm


class TestLLM(unittest.TestCase):
    def test_get_web_search_when_unconfigured(self):
        # When Tavily is not configured the function should return a
        # short 'unavailable' placeholder rather than raising.
        res = llm.get_web_search("search something")
        self.assertIn("Search unavailable", res)

    def test_chat_returns_content_and_raises(self):
        # Successful call returns the assistant content
        with patch('src.llm.ollama.chat') as mock_chat:
            mock_chat.return_value = {'message': {'content': 'hello there'}}
            out = llm.chat([{'role': 'system', 'content': 'x'}])
            self.assertEqual(out, 'hello there')

        # If the underlying client raises, the wrapper should re-raise
        with patch('src.llm.ollama.chat', side_effect=Exception('boom')):
            with self.assertRaises(Exception):
                llm.chat([{'role': 'system', 'content': 'x'}])

    def test_chat_respects_engine_selection(self):
        # Ensure the selected model id changes based on the ENGINE env var.
        import os
        import importlib
        import src
        orig_model = os.environ.get('LLM_MODEL')
        try:
            os.environ['LLM_MODEL'] = 'gemma4:e4b'
            importlib.reload(src.config)
            importlib.reload(src.llm)
            with patch('src.llm.ollama.chat') as mock_chat:
                mock_chat.return_value = {'message': {'content': 'x'}}
                src.llm.chat([{'role': 'system', 'content': 'x'}])
                _, kwargs = mock_chat.call_args
                self.assertEqual(kwargs.get('model'), 'gemma4:e4b')

            os.environ['LLM_MODEL'] = 'gemini-3-flash-preview:cloud'
            importlib.reload(src.config)
            importlib.reload(src.llm)
            with patch('src.llm.ollama.chat') as mock_chat:
                mock_chat.return_value = {'message': {'content': 'y'}}
                src.llm.chat([{'role': 'system', 'content': 'x'}])
                _, kwargs = mock_chat.call_args
                self.assertEqual(kwargs.get('model'), 'gemini-3-flash-preview:cloud')
        finally:
            # Restore original environment and reload modules to avoid side-effects
            if orig_model is None:
                os.environ.pop('LLM_MODEL', None)
            else:
                os.environ['LLM_MODEL'] = orig_model
            importlib.reload(src.config)
            importlib.reload(src.llm)

    def test_local_engine_injects_style_instruction(self):
        import os
        import importlib
        import src
        orig_model = os.environ.get('LLM_MODEL')
        try:
            os.environ['LLM_MODEL'] = 'gemma4:e4b'
            importlib.reload(src.config)
            importlib.reload(src.llm)
            with patch('src.llm.ollama.chat') as mock_chat:
                mock_chat.return_value = {'message': {'content': 'ok'}}
                user_msgs = [
                    {'role': 'system', 'content': 'existing system prompt'},
                    {'role': 'user', 'content': 'Hello'}
                ]
                src.llm.chat(user_msgs)
                _, kwargs = mock_chat.call_args
                passed_msgs = kwargs.get('messages')
                # Confirm we inserted an extra Telegram HTML instruction that
                # explicitly constrains the final answer to accepted tags.
                matching_system_msgs = [m for m in passed_msgs if m.get('role') == 'system']
                self.assertTrue(any('strictly based on the accepted tags' in m.get('content', '') for m in matching_system_msgs))
                self.assertTrue(any('<blockquote expandable>' in m.get('content', '') for m in matching_system_msgs))
        finally:
            if orig_model is None:
                os.environ.pop('LLM_MODEL', None)
            else:
                os.environ['LLM_MODEL'] = orig_model
            importlib.reload(src.config)
            importlib.reload(src.llm)

    def test_style_instruction_injected_for_all_models(self):
        import os
        import importlib
        import src
        orig_model = os.environ.get('LLM_MODEL')
        try:
            for model in ('gemma4:e4b', 'gemini-3-flash-preview:cloud'):
                os.environ['LLM_MODEL'] = model
                importlib.reload(src.config)
                importlib.reload(src.llm)
                with patch('src.llm.ollama.chat') as mock_chat:
                    mock_chat.return_value = {'message': {'content': 'ok'}}
                    user_msgs = [
                        {'role': 'system', 'content': 'existing system prompt'},
                        {'role': 'user', 'content': 'Hello'}
                    ]
                    src.llm.chat(user_msgs)
                    _, kwargs = mock_chat.call_args
                    passed_msgs = kwargs.get('messages')
                    matching_system_msgs = [m for m in passed_msgs if m.get('role') == 'system']
                    self.assertTrue(any('strictly based on the accepted tags' in m.get('content', '') for m in matching_system_msgs))
        finally:
            if orig_model is None:
                os.environ.pop('LLM_MODEL', None)
            else:
                os.environ['LLM_MODEL'] = orig_model
            importlib.reload(src.config)
            importlib.reload(src.llm)

    def test_chat_alternative_engine_uses_client_and_env_header(self):
        import os
        import importlib
        import src
        orig_account = os.environ.get('OLLAMA_ACCOUNT')
        orig_key = os.environ.get('OLLAMA_ALTERNATIVE_API_KEY')
        try:
            os.environ['OLLAMA_ACCOUNT'] = 'alternative'
            os.environ['OLLAMA_ALTERNATIVE_API_KEY'] = 'ALT-SECRET'
            importlib.reload(src.config)
            importlib.reload(src.llm)
            with patch('src.llm.Client') as mock_Client:
                mock_instance = mock_Client.return_value
                mock_instance.chat.return_value = {'message': {'content': 'alt-response'}}
                out = src.llm.chat([{'role': 'system', 'content': 'x'}])
                self.assertEqual(out, 'alt-response')
                mock_Client.assert_called_once()
                _, kwargs = mock_Client.call_args
                self.assertEqual(kwargs.get('host'), 'https://api.ollama.com')
                self.assertIn('Authorization', kwargs.get('headers', {}))
                self.assertEqual(kwargs.get('headers', {}).get('Authorization'), 'Bearer ALT-SECRET')
        finally:
            if orig_account is None:
                os.environ.pop('OLLAMA_ACCOUNT', None)
            else:
                os.environ['OLLAMA_ACCOUNT'] = orig_account
            if orig_key is None:
                os.environ.pop('OLLAMA_ALTERNATIVE_API_KEY', None)
            else:
                os.environ['OLLAMA_ALTERNATIVE_API_KEY'] = orig_key
            importlib.reload(src.config)
            importlib.reload(src.llm)
