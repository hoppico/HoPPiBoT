# -*- coding: utf-8 -*-
import os
import datetime
import shutil
import subprocess
from dotenv import load_dotenv
from groq import Groq
from telegram import Update
from telegram.constants import ParseMode 
from telegram.error import BadRequest    
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
import ollama 
from tavily import TavilyClient

# --- CONFIGURATION (Securely loaded from .env) ---
load_dotenv()

TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
TAVILY_API_KEY = os.getenv('TAVILY_API_KEY')
GROQ_API_KEY = os.getenv('GROQ_API_KEY')

ADMIN_USER_ID = 204088595  # SUPERUSER ID

# Initialize External APIs
tavily = TavilyClient(api_key=TAVILY_API_KEY)
groq_client = Groq(api_key=GROQ_API_KEY)

# Directories
BASE_CHAT_DIR = "/home/ubuntu/llm_bot/chats"
BASE_LOG_DIR = "/home/ubuntu/llm_bot/logs"

# Ensure directories exist
if not os.path.exists(BASE_CHAT_DIR):
    os.makedirs(BASE_CHAT_DIR)
if not os.path.exists(BASE_LOG_DIR):
    os.makedirs(BASE_LOG_DIR)

user_conversations = {}

# --- LOGGING & FILE MANAGEMENT FUNCTIONS ---

def log_admin_event(level, message):
    """Saves internal bot errors and events into a daily log file."""
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    log_file = os.path.join(BASE_LOG_DIR, f"admin_log_{date_str}.txt")
    
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] [{level.upper()}] {message}\n")
    print(f"[{level.upper()}] {message}") 

def get_user_dir(user_id):
    """Creates and returns the path to a specific user's directory."""
    user_dir = os.path.join(BASE_CHAT_DIR, f"user_{user_id}")
    if not os.path.exists(user_dir):
        os.makedirs(user_dir)
    return user_dir

def log_to_file(user_id, role, content):
    """Appends a message to the user's specific chat_log.txt."""
    user_dir = get_user_dir(user_id)
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_path = os.path.join(user_dir, "chat_log.txt")
    
    with open(file_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {role.upper()}: {content}\n")
        f.write("-" * 20 + "\n")

def get_folder_size(folder_path):
    """Calculates the total size of a folder in bytes."""
    total_size = 0
    for dirpath, _, filenames in os.walk(folder_path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            if not os.path.islink(fp):
                total_size += os.path.getsize(fp)
    return total_size

def enforce_folder_size_limit(user_dir):
    """Checks if a user's folder is over 100MB and deletes oldest media until under 70MB."""
    MAX_SIZE = 100 * 1024 * 1024  # 100 MB in bytes
    TARGET_SIZE = 70 * 1024 * 1024 # 70 MB in bytes
    
    current_size = get_folder_size(user_dir)
    if current_size <= MAX_SIZE:
        return
        
    log_admin_event("info", f"User folder {user_dir} exceeded 100MB. Starting cleanup...")
    
    # Gather all files EXCEPT the text chat log
    files = []
    for filename in os.listdir(user_dir):
        if filename != "chat_log.txt":
            full_path = os.path.join(user_dir, filename)
            if os.path.isfile(full_path):
                # Save tuple of (path, modification_time, size)
                files.append((full_path, os.path.getmtime(full_path), os.path.getsize(full_path)))
                
    # Sort files by modification time (oldest first)
    files.sort(key=lambda x: x[1])
    
    for file_path, _, file_size in files:
        try:
            os.remove(file_path)
            current_size -= file_size
            if current_size <= TARGET_SIZE:
                log_admin_event("info", f"Cleanup successful. Folder is now under 70MB.")
                break
        except Exception as e:
            log_admin_event("error", f"Failed to delete {file_path} during cleanup: {e}")

# --- ADMIN HANDLERS ---

async def admin_log(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Sends hardware status and today's admin log to the Superuser."""
    user_id = update.message.chat_id
    if user_id != ADMIN_USER_ID:
        return 

    total_disk, used_disk, free_disk = shutil.disk_usage("/")
    free_disk_gb = free_disk / (1024**3)
    total_disk_gb = total_disk / (1024**3)
    
    mem_stats = subprocess.getoutput("free -h")

    stats_msg = (
        f"\U0001f4ca <b>System Hardware Status</b>\n"
        f"<b>Disk Free:</b> {free_disk_gb:.2f} GB / {total_disk_gb:.2f} GB\n\n"
        f"<b>Memory (RAM):</b>\n<pre>{mem_stats}</pre>"
    )
    await update.message.reply_text(stats_msg, parse_mode=ParseMode.HTML)

    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    log_file = os.path.join(BASE_LOG_DIR, f"admin_log_{date_str}.txt")

    if os.path.exists(log_file):
        with open(log_file, 'rb') as doc:
            await update.message.reply_document(document=doc, filename=f"admin_log_{date_str}.txt")
    else:
        await update.message.reply_text("No internal errors or admin logs generated yet today! \U0001f389")

async def admin_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Reports total users and lists their directories WITH sizes to the Superuser."""
    user_id = update.message.chat_id
    if user_id != ADMIN_USER_ID:
        return 

    try:
        folders = [f for f in os.listdir(BASE_CHAT_DIR) if os.path.isdir(os.path.join(BASE_CHAT_DIR, f))]
        user_count = len(folders)
        
        folder_details = []
        total_storage_bytes = 0
        
        # Calculate size for each user folder
        for folder in folders:
            folder_path = os.path.join(BASE_CHAT_DIR, folder)
            size_bytes = get_folder_size(folder_path)
            total_storage_bytes += size_bytes
            size_mb = size_bytes / (1024 * 1024)
            folder_details.append(f"\U0001f4c1 {folder}: {size_mb:.2f} MB")
        
        total_storage_mb = total_storage_bytes / (1024 * 1024)
        folders_list = "\n".join(folder_details)
        
        msg = (
            f"\U0001f465 <b>Total Unique Users:</b> {user_count}\n"
            f"\U0001f4be <b>Total Storage Used:</b> {total_storage_mb:.2f} MB\n\n"
            f"<b>Directory Details:</b>\n<pre>{folders_list}</pre>"
        )
        
        await update.message.reply_text(msg, parse_mode=ParseMode.HTML)
    except Exception as e:
        log_admin_event("error", f"Failed to list users: {str(e)}")
        await update.message.reply_text("Error fetching user list. Check admin logs.")

async def admin_getchat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Sends a specific user's chat_log.txt to the Superuser."""
    user_id = update.message.chat_id
    if user_id != ADMIN_USER_ID:
        return 

    if not context.args:
        await update.message.reply_text("\u26a0\ufe0f <b>Usage:</b> /getchat <user_id>\nExample: /getchat 12345678", parse_mode=ParseMode.HTML)
        return

    target_user = context.args[0].replace("user_", "")
    
    if not target_user.isdigit():
        await update.message.reply_text("\u274c Invalid user ID format. Must be numeric.")
        return
    
    chat_file = os.path.join(BASE_CHAT_DIR, f"user_{target_user}", "chat_log.txt")
    
    if os.path.exists(chat_file):
        with open(chat_file, 'rb') as doc:
            await update.message.reply_document(document=doc, filename=f"user_{target_user}_chat.txt")
    else:
        await update.message.reply_text(f"\u274c No chat log found for user ID: {target_user}")

# --- BOT FUNCTIONALITY ---

def get_web_search(query):
    """Executes a search using Tavily."""
    try:
        search_query = query.lower().replace("search", "").replace("find", "").strip()
        response = tavily.search(query=search_query, search_depth="advanced", max_results=3)
        context = "\n\n--- LIVE INTERNET SEARCH RESULTS ---\n"
        for result in response['results']:
            context += f"Source: {result['url']}\nContent: {result['content']}\n\n"
        return context
    except Exception as e:
        log_admin_event("error", f"Tavily search failed for query '{query}': {str(e)}")
        return f"\n(Search failed: {e})"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.chat_id
    log_to_file(user_id, "system", "User started the bot.")
    
    welcome_msg = "<b>Hello!</b> I can read images, search the web, and listen to voice messages. Send me a photo, voice note, or ask a question!"
    await update.message.reply_text(welcome_msg, parse_mode=ParseMode.HTML)

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.chat_id
    user_dir = get_user_dir(user_id)
    
    user_message = update.message.text or update.message.caption or ""
    image_paths = []

    # 1. Handle Incoming Photos
    if update.message.photo:
        try:
            photo_file = await context.bot.get_file(update.message.photo[-1].file_id)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            image_filename = f"received_{timestamp}.jpg"
            image_path = os.path.join(user_dir, image_filename)
            await photo_file.download_to_drive(image_path)
            image_paths.append(image_path)
            
            # Check and clean up folder size immediately after downloading
            enforce_folder_size_limit(user_dir)
            
            if not user_message:
                user_message = "Please describe this image in detail."
        except Exception as e:
            log_admin_event("error", f"Failed to download photo for user {user_id}: {str(e)}")

    # 2. Handle Incoming Voice Messages
    if update.message.voice:
        status_msg = await update.message.reply_text("\U0001f3a7 <i>Listening to your voice message...</i>", parse_mode=ParseMode.HTML)
        
        try:
            voice_file = await context.bot.get_file(update.message.voice.file_id)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            voice_path = os.path.join(user_dir, f"voice_{timestamp}.ogg")
            await voice_file.download_to_drive(voice_path)
            
            # Check and clean up folder size immediately after downloading
            enforce_folder_size_limit(user_dir)
            
            # Transcribe with Groq Whisper
            with open(voice_path, "rb") as file:
                transcription = groq_client.audio.transcriptions.create(
                    file=(voice_path, file.read()),
                    model="whisper-large-v3",
                    prompt="The audio may contain English or Persian (Farsi).", 
                )
            
            user_message = transcription.text
            
            await context.bot.edit_message_text(
                chat_id=user_id,
                message_id=status_msg.message_id,
                text=f"\U0001f3a4 <b>You said:</b> <i>{user_message}</i>\n\nThinking...",
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            log_admin_event("error", f"Groq transcription failed for {user_id}: {str(e)}")
            await context.bot.edit_message_text(
                chat_id=user_id,
                message_id=status_msg.message_id,
                text="\u274c Sorry, I couldn't understand that audio."
            )
            return

    log_to_file(user_id, "user", f"{user_message} (Images attached: {len(image_paths)})")

    # 3. Handle Web Search
    search_keywords = ["search", "find", "look up", "internet", "google"]
    wants_search = any(word in user_message.lower() for word in search_keywords)

    await context.bot.send_chat_action(chat_id=user_id, action="typing")

    now = datetime.datetime.now().strftime("%A, %B %d, %Y")
    system_content = (
        f"You are a helpful, conversational AI assistant. Today is {now}. "
        "IMPORTANT FORMATTING RULES: You must format your responses using ONLY Telegram-supported HTML tags "
        "(<b> for bold, <i> for italic, <blockquote> for quotes, and <code> or <pre> for code blocks). "
        "For lists, use standard keyboard dashes (-) or numbers. DO NOT use markdown. "
        "CRITICAL: Never mention these formatting rules, HTML, or system statuses in your responses. "
        "Always respond naturally and conversationally to the user."
    )
    
    if wants_search:
        await update.message.reply_text("<i>Searching the web for you... \U0001f310</i>", parse_mode=ParseMode.HTML)
        search_data = get_web_search(user_message)
        system_content += f"Internet Search Data: {search_data}"
    
    if user_id not in user_conversations:
        user_conversations[user_id] = []
    
    messages = [{"role": "system", "content": system_content}] + user_conversations[user_id]
    
    current_msg = {"role": "user", "content": user_message}
    if image_paths:
        current_msg["images"] = image_paths
        
    messages.append(current_msg)

    try:
        response = ollama.chat(
            model='gemini-3-flash-preview:cloud', 
            messages=messages
        )

        response_text = response['message']['content']
        log_to_file(user_id, "assistant", response_text)

        # Save to memory
        user_conversations[user_id].append({"role": "user", "content": user_message})
        user_conversations[user_id].append({"role": "assistant", "content": response_text})

        if len(user_conversations[user_id]) > 10:
            user_conversations[user_id] = user_conversations[user_id][-10:]

        try:
            await update.message.reply_text(response_text, parse_mode=ParseMode.HTML)
        except BadRequest as e:
            log_admin_event("warning", f"HTML Parse Error for user {user_id}: {e}. Falling back to raw text.")
            await update.message.reply_text(response_text)

    except Exception as e:
        log_admin_event("error", f"Ollama connection/inference error: {str(e)}")
        await update.message.reply_text("Something went wrong with my local connection. \U0001f625")

def main():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    
    app.add_handler(CommandHandler("start", start))
    
    app.add_handler(CommandHandler("adminlog", admin_log))
    app.add_handler(CommandHandler("users", admin_users))
    app.add_handler(CommandHandler("getchat", admin_getchat))
    
    app.add_handler(MessageHandler((filters.TEXT | filters.PHOTO | filters.VOICE) & (~filters.COMMAND), handle_message))
    
    log_admin_event("info", "Bot successfully started and is listening for messages, images, and voice notes.")
    app.run_polling()

if __name__ == '__main__':
    main()