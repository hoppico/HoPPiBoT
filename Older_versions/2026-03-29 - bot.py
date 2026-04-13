import os
import datetime
from telegram import Update
from telegram.constants import ParseMode # <-- Added for formatting
from telegram.error import BadRequest    # <-- Added for the failsafe
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
import ollama 
from tavily import TavilyClient

# --- CONFIGURATION ---
TELEGRAM_TOKEN = '8656970373:AAEaE3quQd_sRIa6YLpxjtLcYKxlKFMtiSw' # Replace with NEW token
TAVILY_API_KEY = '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' # Replace with NEW key

# Base directory for all chats
BASE_CHAT_DIR = "/home/ubuntu/llm_bot/chats"

tavily = TavilyClient(api_key=TAVILY_API_KEY)

user_conversations = {}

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
        return f"\n(Search failed: {e})"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.chat_id
    log_to_file(user_id, "system", "User started the bot.")
    
    # We can use HTML manually here too
    welcome_msg = "<b>Hello!</b> I can now read images and search the web. Send me a photo or ask a question!"
    await update.message.reply_text(welcome_msg, parse_mode=ParseMode.HTML)

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.chat_id
    user_dir = get_user_dir(user_id)
    
    # 1. Handle Text vs. Caption
    user_message = update.message.text or update.message.caption or ""
    image_paths = []

    # 2. Handle Incoming Photos
    if update.message.photo:
        photo_file = await context.bot.get_file(update.message.photo[-1].file_id)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        image_filename = f"received_{timestamp}.jpg"
        image_path = os.path.join(user_dir, image_filename)
        await photo_file.download_to_drive(image_path)
        image_paths.append(image_path)
        
        if not user_message:
            user_message = "Please describe this image in detail."

    log_to_file(user_id, "user", f"{user_message} (Images attached: {len(image_paths)})")

    # 3. Handle Web Search Trigger
    search_keywords = ["search", "find", "look up", "internet", "google"]
    wants_search = any(word in user_message.lower() for word in search_keywords)

    await context.bot.send_chat_action(chat_id=user_id, action="typing")

    # --- UPDATED SYSTEM PROMPT FOR FORMATTING ---
    now = datetime.datetime.now().strftime("%A, %B %d, %Y")
    system_content = (
        f"You are a helpful AI. Today is {now}. "
        "IMPORTANT FORMATTING RULES: You must format your responses using ONLY Telegram-supported HTML tags. "
        "Use <b> for bold, <i> for italic, <blockquote> for quotes, and <code> or <pre> for code blocks. "
        "For lists, use standard keyboard dashes (-) or numbers. DO NOT use markdown like **bold** or *italic*."
    )
    
    if wants_search:
        await update.message.reply_text("<i>Searching the web for you... ??</i>", parse_mode=ParseMode.HTML)
        search_data = get_web_search(user_message)
        system_content += f"Internet Search Data: {search_data}"
    
    if user_id not in user_conversations:
        user_conversations[user_id] = []
    
    # Update system message
    messages = [{"role": "system", "content": system_content}] + user_conversations[user_id]
    
    # 4. Build the payload for Ollama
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

        # --- THE FAILSAFE SEND MECHANISM ---
        try:
            # First, try to send with HTML formatting
            await update.message.reply_text(response_text, parse_mode=ParseMode.HTML)
        except BadRequest as e:
            # If the LLM messed up the HTML tags, catch the error and send as raw text
            print(f"HTML Parse Error: {e}. Falling back to raw text.")
            await update.message.reply_text(response_text)

    except Exception as e:
        print(f"Error: {e}")
        await update.message.reply_text("Something went wrong with my local connection. ??")

def main():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT | filters.PHOTO & (~filters.COMMAND), handle_message))
    
    print("Bot is running. Listening for Text and Images...")
    app.run_polling()

if __name__ == '__main__':
    main()