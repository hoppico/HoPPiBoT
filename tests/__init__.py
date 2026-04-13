import sys
import types

# Provide minimal stubs for third-party modules (dotenv, groq, tavily, ollama)
# so unit tests can import `src.*` modules without requiring those packages.
mod = types.ModuleType('dotenv')
mod.load_dotenv = lambda: None
sys.modules['dotenv'] = mod

mod = types.ModuleType('groq')
class Groq:
	def __init__(self, api_key=None):
		pass
mod.Groq = Groq
sys.modules['groq'] = mod

mod = types.ModuleType('tavily')
class TavilyClient:
	def __init__(self, api_key=None):
		pass
mod.TavilyClient = TavilyClient
sys.modules['tavily'] = mod

mod = types.ModuleType('ollama')
def _ollama_chat(*args, **kwargs):
	return {'message': {'content': 'stub'}}
mod.chat = _ollama_chat
sys.modules['ollama'] = mod

# Minimal stubs for python-telegram-bot to allow importing telegram_comm in tests
mod = types.ModuleType('telegram')
class Update: pass
class InlineKeyboardMarkup:
	def __init__(self, buttons):
		self.inline_keyboard = buttons
class InlineKeyboardButton:
	def __init__(self, text=None, callback_data=None):
		self.text = text
		self.callback_data = callback_data
mod.Update = Update
mod.InlineKeyboardMarkup = InlineKeyboardMarkup
mod.InlineKeyboardButton = InlineKeyboardButton
sys.modules['telegram'] = mod

const_mod = types.ModuleType('telegram.constants')
const_mod.ParseMode = type('PM', (), {'HTML': 'HTML', 'MARKDOWN': 'MARKDOWN'})
sys.modules['telegram.constants'] = const_mod

err_mod = types.ModuleType('telegram.error')
class BadRequest(Exception):
	pass
err_mod.BadRequest = BadRequest
sys.modules['telegram.error'] = err_mod

ext = types.ModuleType('telegram.ext')
class CommandHandler:
	def __init__(self, name, cb):
		self.name = name
		self.cb = cb
class MessageHandler:
	def __init__(self, filt, cb):
		self.filt = filt
		self.cb = cb
class CallbackQueryHandler:
	def __init__(self, cb, pattern=None):
		self.cb = cb
		self.pattern = pattern
class ContextTypes:
	DEFAULT_TYPE = object

class _Filters:
	class UpdateType:
		MESSAGE = 1
		EDITED_MESSAGE = 2
	class Document:
		@staticmethod
		def Category(x):
			return None
	TEXT = object()
	PHOTO = object()
	VOICE = object()
	COMMAND = object()

ext.CommandHandler = CommandHandler
ext.MessageHandler = MessageHandler
ext.CallbackQueryHandler = CallbackQueryHandler
ext.ContextTypes = ContextTypes
ext.filters = _Filters
sys.modules['telegram.ext'] = ext
