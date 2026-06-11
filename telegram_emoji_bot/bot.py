import os
import json
import logging
import re
import http.server
import threading
import urllib.parse
from dotenv import load_dotenv
import telebot

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Load environment variables
load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
    logger.error("Please set your TELEGRAM_BOT_TOKEN in the .env file!")
    print("\n[ERROR] TELEGRAM_BOT_TOKEN is not set in the .env file.")
    print("Please open the .env file and replace 'YOUR_BOT_TOKEN_HERE' with your real bot token from @BotFather.\n")

# Paths to data files
MAP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "emoji_map.json")
USER_STYLES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "user_styles.json")

# Helpers for user style preference persistence
def load_user_styles():
    if not os.path.exists(USER_STYLES_FILE):
        return {}
    try:
        with open(USER_STYLES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Error loading user styles: {e}")
        return {}

def save_user_styles(user_styles):
    try:
        with open(USER_STYLES_FILE, "w", encoding="utf-8") as f:
            json.dump(user_styles, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logger.error(f"Error saving user styles: {e}")
        return False

def get_user_style(user_id):
    user_styles = load_user_styles()
    return user_styles.get(str(user_id), "default")

def set_user_style(user_id, style_name):
    user_styles = load_user_styles()
    user_styles[str(user_id)] = style_name
    save_user_styles(user_styles)

# Helper to load emoji map containing all styles (with auto-migration)
def load_emoji_map():
    if not os.path.exists(MAP_FILE):
        # Create default empty map with "default" style
        default_map = {"default": {}}
        # Alphabet, numbers, and common symbols
        chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ0123456789!?@#+-="
        for char in chars:
            default_map["default"][char] = ""
        save_emoji_map(default_map)
        return default_map
    
    try:
        with open(MAP_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            
            # Migration check: if the loaded JSON is the old flat dict format, migrate it to the nested styles format
            is_old = False
            for k, v in data.items():
                if len(k) == 1 or not isinstance(v, dict):
                    is_old = True
                    break
            
            if is_old:
                logger.info("Migrating old emoji map format to styles-based structure...")
                new_data = {"default": data}
                save_emoji_map(new_data)
                return new_data
                
            return data
    except Exception as e:
        logger.error(f"Error loading emoji map: {e}")
        return {"default": {}}

# Helper to save emoji map
def save_emoji_map(emoji_map):
    try:
        with open(MAP_FILE, "w", encoding="utf-8") as f:
            json.dump(emoji_map, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logger.error(f"Error saving emoji map: {e}")
        return False

# Helper to translate text to raw message text and custom emoji entities
def translate_text_to_entities(text, emoji_map, max_emojis=85):
    entities = []
    result_chars = []
    
    # We count in UTF-16 code units matching Telegram entities offsets
    current_utf16_offset = 0
    emoji_count = 0
    is_truncated = False
    
    for char in text:
        char_upper = char.upper()
        if char_upper in emoji_map and emoji_map[char_upper]:
            if emoji_count >= max_emojis:
                is_truncated = True
                break
                
            val = emoji_map[char_upper]
            if isinstance(val, dict):
                emoji_id = val.get("id")
                fallback = val.get("fallback", char)
            else:
                emoji_id = val
                fallback = char
                
            # Calculate UTF-16 length of fallback
            fallback_utf16 = fallback.encode('utf-16-le')
            fallback_len = len(fallback_utf16) // 2
            
            # Create CustomEmoji entity
            entity = telebot.types.MessageEntity(
                type='custom_emoji',
                offset=current_utf16_offset,
                length=fallback_len,
                custom_emoji_id=emoji_id
            )
            entities.append(entity)
            emoji_count += 1
            
            result_chars.append(fallback)
            current_utf16_offset += fallback_len
        else:
            char_utf16_len = len(char.encode('utf-16-le')) // 2
            result_chars.append(char)
            current_utf16_offset += char_utf16_len
            
    final_text = "".join(result_chars)
    if is_truncated:
        warning = "\n\n⚠️ *(Превышен лимит 85 эмодзи)*"
        final_text += warning
        
    return final_text, entities

# --- WEB APP HTTP SERVER & API HANDLERS ---
class WebAppRequestHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Redirect server logs to our logger
        logger.info(f"HTTP Server: {format % args}")
        
    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        query = urllib.parse.parse_qs(parsed_url.query)
        
        if path == "/webapp.html" or path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            
            # Serve the webapp.html file
            html_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "webapp.html")
            if os.path.exists(html_file):
                with open(html_file, "r", encoding="utf-8") as f:
                    self.wfile.write(f.read().encode("utf-8"))
            else:
                self.wfile.write(b"HTML file webapp.html not found in static/ directory.")
                
        elif path == "/api/get_mapping":
            user_id = query.get("user_id", [None])[0]
            if not user_id:
                self.send_error(400, "Missing user_id")
                return
                
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            
            emoji_map_all = load_emoji_map()
            style = get_user_style(user_id)
            
            response_data = {
                "active_style": style,
                "styles": list(emoji_map_all.keys()),
                "mappings": emoji_map_all
            }
            self.wfile.write(json.dumps(response_data, ensure_ascii=False).encode("utf-8"))
        else:
            self.send_error(404, "File not found")
            
    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        
        if path == "/api/save_mapping":
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                data = json.loads(post_data.decode('utf-8'))
                user_id = data.get("user_id")
                emoji_map_all = data.get("mappings")
                active_style = data.get("active_style")
                
                if not user_id or not emoji_map_all or not active_style:
                    self.send_error(400, "Invalid payload")
                    return
                
                save_emoji_map(emoji_map_all)
                set_user_style(user_id, active_style)
                
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                
                self.wfile.write(json.dumps({"status": "success"}).encode("utf-8"))
            except Exception as e:
                logger.error(f"Error saving mapping in API: {e}")
                self.send_error(500, str(e))
        else:
            self.send_error(404, "Not found")
            
    def do_OPTIONS(self):
        # Support CORS preflight
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

HTTP_PORT = 8080

def start_http_server():
    global HTTP_PORT
    for p in range(8080, 8100):
        try:
            server_address = ('', p)
            httpd = http.server.HTTPServer(server_address, WebAppRequestHandler)
            HTTP_PORT = p
            logger.info(f"Starting local Web App HTTP server on port {HTTP_PORT}...")
            httpd.serve_forever()
            break
        except Exception as e:
            logger.warning(f"Port {p} is occupied, trying next...")

# Start background server thread (disabled for now)
# server_thread = threading.Thread(target=start_http_server, daemon=True)
# server_thread.start()

# Initialize Bot
bot = telebot.TeleBot(BOT_TOKEN) if BOT_TOKEN and BOT_TOKEN != "YOUR_BOT_TOKEN_HERE" else None

# User state storage for interactive ID retrieval
waiting_for_emoji_users = {}

if bot:
    @bot.message_handler(commands=['start'])
    def send_welcome(message):
        welcome_text = (
            "👋 **Привет! Я премиальный бот для создания текстов из Премиум Эмодзи.**\n\n"
            "Я поддерживаю **инлайн-режим**, **несколько стилей шрифтов**, а также перевод букв, цифр и символов!\n\n"
            "💡 **Как начать:**\n"
            "1️⃣ Задайте привязки для вашего текущего стиля с помощью команды `/add`:\n"
            "   • Одиночно: `/add A 🅰️`\n"
            "   • Списком: `/add А 🅰️ Б 🅱️ 1 🧮 ! ❗️`\n"
            "2️⃣ Используйте `/style` для выбора или создания нового стиля шрифта.\n"
            "3️⃣ Отправьте мне любой текст, и я заменю его на настроенные эмодзи.\n\n"
            "🚀 **Инлайн-режим (в любом чате):**\n"
            "Просто введите в поле ввода `@имя_бота <ваш текст>`, и вы сможете отправить перевод прямо туда!"
        )
        bot.reply_to(message, welcome_text, parse_mode="Markdown")

    @bot.message_handler(commands=['help'])
    def send_help(message):
        help_text = (
            "📖 **Инструкция по использованию бота**\n\n"
            "🤖 **Ограничение Telegram:** Отправлять кастомные эмодзи могут только боты, "
            "владельцы которых имеют подписку **Telegram Premium**.\n\n"
            "🎨 **Управление стилями шрифтов (Fonts):**\n"
            "• `/style` — Выбрать активный стиль шрифта с помощью кнопок.\n"
            "• `/add_style <название>` — Создать новый пустой стиль (шрифт).\n"
            "• `/del_style <название>` — Удалить стиль шрифта.\n\n"
            "📥 **Привязка букв, цифр и символов:**\n"
            "Вы можете привязать эмодзи к буквам/цифрам в текущем стиле прямо из чата:\n"
            "`/add <СИМВОЛ> <КАСТОМНЫЙ_ЭМОДЗИ> [<СИМВОЛ_2> <ЭМОДЗИ_2> ...]`\n"
            "Пример: `/add А 🅰️ Б 🅱️ 1 1️⃣ ? ❓`\n\n"
            "📊 **Статус и список:**\n"
            "Отправьте `/list`, чтобы увидеть список настроенных символов в текущем стиле.\n\n"
            "🚀 **Инлайн-режим:**\n"
            "Вы можете использовать бота в других чатах. Введите `@имя_этого_бота <текст>` в поле ввода, "
            "подождите секунду и нажмите на предложенный вариант перевода. Текст переведется с использованием вашего выбранного стиля."
        )
        bot.reply_to(message, help_text, parse_mode="Markdown")

    # Command to show style menu
    @bot.message_handler(commands=['style'])
    def style_menu(message):
        emoji_map_all = load_emoji_map()
        user_id = message.from_user.id
        current_style = get_user_style(user_id)
        
        markup = telebot.types.InlineKeyboardMarkup()
        for style_name in sorted(emoji_map_all.keys()):
            # Indicate active style
            prefix = "⭐ " if style_name == current_style else ""
            markup.add(telebot.types.InlineKeyboardButton(text=f"{prefix}{style_name}", callback_data=f"change_style:{style_name}"))
            
        bot.reply_to(
            message,
            f"🎨 **Выбор стиля шрифта**\n\n"
            f"Ваш текущий стиль: `{current_style}`\n"
            f"Выберите стиль из списка ниже для перевода и настройки:",
            reply_markup=markup,
            parse_mode="Markdown"
        )

    # Callback handler for style buttons
    @bot.callback_query_handler(func=lambda call: call.data.startswith('change_style:'))
    def callback_change_style(call):
        style_name = call.data.split(':', 1)[1]
        user_id = call.from_user.id
        
        emoji_map_all = load_emoji_map()
        if style_name not in emoji_map_all:
            bot.answer_callback_query(call.id, "⚠️ Этот стиль больше не существует.")
            return
            
        set_user_style(user_id, style_name)
        bot.answer_callback_query(call.id, f"Стиль изменен на: {style_name}")
        
        # Update style list markup
        markup = telebot.types.InlineKeyboardMarkup()
        for s in sorted(emoji_map_all.keys()):
            prefix = "⭐ " if s == style_name else ""
            markup.add(telebot.types.InlineKeyboardButton(text=f"{prefix}{s}", callback_data=f"change_style:{s}"))
            
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text=f"✅ **Стиль успешно изменен!**\n\nТекущий стиль: `{style_name}`",
            reply_markup=markup,
            parse_mode="Markdown"
        )

    # Command to add new style
    @bot.message_handler(commands=['add_style'])
    def add_style(message):
        args = message.text.split()
        if len(args) < 2:
            bot.reply_to(message, "⚠️ Укажите название стиля. Пример: `/add_style neon`", parse_mode="Markdown")
            return
            
        style_name = args[1].lower()
        if not re.match(r'^[a-z0-9_-]+$', style_name):
            bot.reply_to(message, "⚠️ Название стиля может содержать только английские буквы, цифры и знаки `-` или `_`.")
            return
            
        emoji_map_all = load_emoji_map()
        if style_name in emoji_map_all:
            bot.reply_to(message, f"⚠️ Стиль `{style_name}` уже существует!")
            return
            
        # Clone keys from default style
        default_keys = list(emoji_map_all.get("default", {}).keys())
        if not default_keys:
            default_keys = list("ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ0123456789!?@#+-=")
            
        emoji_map_all[style_name] = {k: "" for k in default_keys}
        if save_emoji_map(emoji_map_all):
            bot.reply_to(message, f"✅ Создан новый стиль: `{style_name}`. Теперь вы можете выбрать его в `/style` и настроить.")
        else:
            bot.reply_to(message, "❌ Не удалось сохранить новый стиль во внутренний файл.")

    # Command to delete style
    @bot.message_handler(commands=['del_style'])
    def delete_style(message):
        args = message.text.split()
        if len(args) < 2:
            bot.reply_to(message, "⚠️ Укажите название стиля. Пример: `/del_style neon`", parse_mode="Markdown")
            return
            
        style_name = args[1].lower()
        if style_name == "default":
            bot.reply_to(message, "⚠️ Нельзя удалить стиль `default`.")
            return
            
        emoji_map_all = load_emoji_map()
        if style_name not in emoji_map_all:
            bot.reply_to(message, f"⚠️ Стиль `{style_name}` не найден.")
            return
            
        del emoji_map_all[style_name]
        if save_emoji_map(emoji_map_all):
            bot.reply_to(message, f"✅ Стиль `{style_name}` удален.")
        else:
            bot.reply_to(message, "❌ Не удалось сохранить изменения.")

    @bot.message_handler(commands=['list'])
    def list_mappings(message):
        emoji_map_all = load_emoji_map()
        user_id = message.from_user.id
        style = get_user_style(user_id)
        
        if style not in emoji_map_all:
            style = "default"
        emoji_map = emoji_map_all.get(style, {})

        mapped = []
        unmapped = []
        
        for char, val in sorted(emoji_map.items()):
            if val:
                if isinstance(val, dict):
                    emoji_id = val.get("id")
                    fallback_char = val.get("fallback", "⭐")
                else:
                    emoji_id = val
                    fallback_char = "⭐"
                mapped.append(f"{char}: <tg-emoji emoji-id=\"{emoji_id}\">{fallback_char}</tg-emoji> `(ID: {emoji_id})`")
            else:
                unmapped.append(char)
        
        response = f"📊 **Настройка символов (Стиль: `{style}`):**\n\n"
        
        if mapped:
            response += "✅ **Настроенные символы:**\n" + "\n".join(mapped) + "\n\n"
        else:
            response += "❌ В этом стиле пока нет настроенных символов.\n\n"
            
        if unmapped:
            response += f"⏳ **Ненастроенные ({len(unmapped)} шт):**\n`{' '.join(unmapped)}`"
        else:
            response += "🎉 Все символы настроены!"
            
        bot.reply_to(message, response, parse_mode="HTML")

    @bot.message_handler(commands=['add'])
    def add_mapping(message):
        if not message.entities:
            bot.reply_to(
                message, 
                "⚠️ Неверный формат! Используйте:\n`/add <БУКВА/ЦИФРА> <КАСТОМНЫЙ_ЭМОДЗИ>`\n\nМожно добавить сразу несколько:\n`/add А 🅰️ Б 🅱️ 1 1️⃣`",
                parse_mode="Markdown"
            )
            return

        # Filter custom emoji entities
        custom_emojis = [e for e in message.entities if e.type == 'custom_emoji']
        if not custom_emojis:
            bot.reply_to(
                message,
                "⚠️ Кастомные эмодзи не обнаружены. Убедитесь, что вы отправляете именно кастомные/премиум эмодзи, а не стандартные."
            )
            return

        added_mappings = []
        last_end = 0
        
        # Helper to slice text using UTF-16 code units matching Telegram entities offsets
        def get_utf16_slice(text, start, end):
            utf16_bytes = text.encode('utf-16-le')
            return utf16_bytes[start * 2 : end * 2].decode('utf-16-le')
        
        for entity in custom_emojis:
            prefix_text = get_utf16_slice(message.text, last_end, entity.offset).strip()
            if prefix_text:
                tokens = prefix_text.split()
                if len(tokens) > 1 and tokens[0].startswith('/'):
                    letter_token = tokens[-1].upper()
                elif len(tokens) == 1 and not tokens[0].startswith('/'):
                    letter_token = tokens[0].upper()
                else:
                    letter_token = None
                
                if letter_token and len(letter_token) == 1:
                    fallback_char = get_utf16_slice(message.text, entity.offset, entity.offset + entity.length)
                    added_mappings.append((letter_token, entity.custom_emoji_id, fallback_char))
            
            last_end = entity.offset + entity.length

        if not added_mappings:
            bot.reply_to(
                message,
                "⚠️ Не удалось сопоставить символы с эмодзи. Пример:\n`/add А 🅰️ Б 🅱️`",
                parse_mode="Markdown"
            )
            return

        # Load mapping for user's selected style
        emoji_map_all = load_emoji_map()
        user_id = message.from_user.id
        style = get_user_style(user_id)
        if style not in emoji_map_all:
            style = "default"
        emoji_map = emoji_map_all[style]

        RU_ALPHABET = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
        EN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        DIGITS = "0123456789"
        sequences = [RU_ALPHABET, EN_ALPHABET, DIGITS]
        
        auto_filled_count = 0

        for char, emoji_id, fallback_char in added_mappings:
            emoji_map[char] = {
                "id": emoji_id,
                "fallback": fallback_char
            }
            
            # Find if this character belongs to one of the sequential alphabets
            for seq in sequences:
                if char in seq:
                    idx = seq.index(char)
                    try:
                        base_id = int(emoji_id)
                        # Auto-fill the rest of the sequence sequentially
                        for next_idx in range(idx + 1, len(seq)):
                            next_char = seq[next_idx]
                            next_id = str(base_id + (next_idx - idx))
                            emoji_map[next_char] = {
                                "id": next_id,
                                "fallback": next_char
                            }
                            auto_filled_count += 1
                    except ValueError:
                        pass
                    break
            
        emoji_map_all[style] = emoji_map
        if save_emoji_map(emoji_map_all):
            reply_lines = []
            for char, emoji_id, fallback_char in added_mappings:
                reply_lines.append(f"• `{char}` ➔ <tg-emoji emoji-id=\"{emoji_id}\">{fallback_char}</tg-emoji> `(ID: {emoji_id})`")
            
            reply_text = (
                f"✅ **[Стиль: `{style}`] Успешно привязано символов: {len(added_mappings)}!**\n\n"
                + "\n".join(reply_lines)
            )
            if auto_filled_count > 0:
                reply_text += f"\n\n💡 <i>Автоматически сгенерированы и привязаны последующие символы в алфавитном порядке: {auto_filled_count} шт.</i>"
                
            bot.reply_to(message, reply_text, parse_mode="HTML")
        else:
            bot.reply_to(message, "❌ Не удалось сохранить изменения.")

    @bot.message_handler(commands=['del'])
    def delete_mapping(message):
        args = message.text.split()
        if len(args) < 2:
            bot.reply_to(message, "⚠️ Используйте: `/del <СИМВОЛ>`\nПример: `/del A`", parse_mode="Markdown")
            return

        char = args[1].upper()
        if len(char) != 1:
            bot.reply_to(message, "⚠️ Укажите ровно один символ.")
            return

        emoji_map_all = load_emoji_map()
        user_id = message.from_user.id
        style = get_user_style(user_id)
        if style not in emoji_map_all:
            style = "default"
        emoji_map = emoji_map_all[style]

        if char in emoji_map:
            emoji_map[char] = ""
            emoji_map_all[style] = emoji_map
            if save_emoji_map(emoji_map_all):
                bot.reply_to(message, f"✅ [Стиль: `{style}`] Привязка для символа `{char}` успешно удалена.", parse_mode="Markdown")
            else:
                bot.reply_to(message, "❌ Не удалось сохранить изменения.")
        else:
            bot.reply_to(message, f"❓ Символ `{char}` не найден в текущем стиле.")

    @bot.message_handler(commands=['get_ids'])
    def get_emoji_ids(message):
        custom_emojis = []
        if message.entities:
            for entity in message.entities:
                if entity.type == 'custom_emoji':
                    offset = entity.offset
                    length = entity.length
                    char = message.text[offset:offset+length]
                    custom_emojis.append((char, entity.custom_emoji_id))

        if custom_emojis:
            response = "🔍 **Найденные кастомные эмодзи и их ID:**\n\n"
            for char, emoji_id in custom_emojis:
                response += f"<tg-emoji emoji-id=\"{emoji_id}\">{char}</tg-emoji> — ID: `{emoji_id}`\n"
            bot.reply_to(message, response, parse_mode="HTML")
        else:
            waiting_for_emoji_users[message.from_user.id] = True
            bot.reply_to(
                message, 
                "⏳ Отправьте мне сообщение, содержащее только кастомные эмодзи, и я пришлю вам их ID."
            )

    # Inline query handler
    @bot.inline_handler(lambda query: len(query.query) > 0)
    def query_text(inline_query):
        try:
            text = inline_query.query
            user_id = inline_query.from_user.id
            logger.info(f"Received inline query: '{text}' from user {user_id}")
            
            emoji_map_all = load_emoji_map()
            style = get_user_style(user_id)
            if style not in emoji_map_all:
                style = "default"
            emoji_map = emoji_map_all.get(style, {})
            
            final_text, entities = translate_text_to_entities(text, emoji_map, max_emojis=85)
            
            # Generate a unique ID for this query result to bypass client-side caching
            import hashlib
            result_id = hashlib.md5(f"{inline_query.query}:{style}:{final_text}".encode('utf-8')).hexdigest()
            logger.info(f"Translated query result_id: {result_id}, text: '{final_text}', entities count: {len(entities)}")
            
            # Offer translated result
            r = telebot.types.InlineQueryResultArticle(
                id=result_id,
                title=f"Перевести в эмодзи (Стиль: {style})",
                description=f"Результат: {text[:30]}...",
                input_message_content=telebot.types.InputTextMessageContent(
                    message_text=final_text,
                    entities=entities
                )
            )
            # Disable caching and make it personal to ensure correct styling rendering
            logger.info(f"Answering inline query {inline_query.id}")
            bot.answer_inline_query(inline_query.id, [r], cache_time=0, is_personal=True)
            logger.info("Successfully answered inline query.")
        except Exception as e:
            logger.error(f"Inline query error: {e}")

    @bot.message_handler(func=lambda msg: True)
    def handle_text_or_emojis(message):
        user_id = message.from_user.id
        
        # Check if user is waiting to get emoji IDs
        if waiting_for_emoji_users.get(user_id):
            waiting_for_emoji_users[user_id] = False # Reset state
            
            custom_emojis = []
            if message.entities:
                for entity in message.entities:
                    if entity.type == 'custom_emoji':
                        offset = entity.offset
                        length = entity.length
                        char = message.text[offset:offset+length]
                        custom_emojis.append((char, entity.custom_emoji_id))
            
            if custom_emojis:
                response = "🔍 **Вот ID ваших кастомных эмодзи:**\n\n"
                for char, emoji_id in custom_emojis:
                    response += f"<tg-emoji emoji-id=\"{emoji_id}\">{char}</tg-emoji> — ID: `{emoji_id}`\n"
                bot.reply_to(message, response, parse_mode="HTML")
            else:
                bot.reply_to(message, "⚠️ В вашем сообщении не найдено кастомных эмодзи. Возвращаюсь в обычный режим.")
            return

        # Regular translation mode
        text = message.text
        
        emoji_map_all = load_emoji_map()
        style = get_user_style(user_id)
        if style not in emoji_map_all:
            style = "default"
        emoji_map = emoji_map_all.get(style, {})
        
        # Helper to split text smartly by sentences/lines based on number of generated emojis to respect Telegram limitations
        def split_text_smart(text, max_emojis=85):
            import re
            
            def count_emojis(subtext):
                return sum(1 for c in subtext if c.upper() in emoji_map and emoji_map[c.upper()])
            
            # Split by punctuation followed by space, or by newline (preserving the newline)
            raw_sentences = re.split(r'(?<=[.!?])\s+|(?<=\n)', text)
            
            chunks = []
            current_chunk = ""
            current_emoji_count = 0
            
            for sentence in raw_sentences:
                if not sentence:
                    continue
                    
                sentence_emoji_count = count_emojis(sentence)
                if sentence_emoji_count <= max_emojis:
                    needs_space = len(current_chunk) > 0 and not current_chunk.endswith('\n') and not sentence.startswith('\n')
                    
                    if current_emoji_count + sentence_emoji_count <= max_emojis:
                        if needs_space:
                            current_chunk += " " + sentence
                        else:
                            current_chunk += sentence
                        current_emoji_count += sentence_emoji_count
                    else:
                        if current_chunk:
                            chunks.append(current_chunk)
                        current_chunk = sentence
                        current_emoji_count = sentence_emoji_count
                else:
                    # Sentence is too long, split by words
                    if current_chunk:
                        chunks.append(current_chunk)
                        current_chunk = ""
                        current_emoji_count = 0
                        
                    words = sentence.split(' ')
                    for word in words:
                        word_emoji_count = count_emojis(word)
                        needs_space = len(current_chunk) > 0 and not current_chunk.endswith('\n')
                        
                        if word_emoji_count <= max_emojis:
                            if current_emoji_count + word_emoji_count <= max_emojis:
                                if needs_space:
                                    current_chunk += " " + word
                                else:
                                    current_chunk += word
                                current_emoji_count += word_emoji_count
                            else:
                                if current_chunk:
                                    chunks.append(current_chunk)
                                current_chunk = word
                                current_emoji_count = word_emoji_count
                        else:
                            # Word itself is too long! Split by characters
                            if current_chunk:
                                chunks.append(current_chunk)
                                current_chunk = ""
                                current_emoji_count = 0
                            
                            temp_word = ""
                            temp_emoji_count = 0
                            for char in word:
                                char_emoji_count = count_emojis(char)
                                if temp_emoji_count + char_emoji_count <= max_emojis:
                                    temp_word += char
                                    temp_emoji_count += char_emoji_count
                                else:
                                    chunks.append(temp_word)
                                    temp_word = char
                                    temp_emoji_count = char_emoji_count
                            if temp_word:
                                current_chunk = temp_word
                                current_emoji_count = temp_emoji_count
                                
            if current_chunk:
                chunks.append(current_chunk)
                
            return chunks

        chunks = split_text_smart(text)
        
        for chunk in chunks:
            final_text, entities = translate_text_to_entities(chunk, emoji_map)
            
            try:
                bot.send_message(message.chat.id, final_text, entities=entities)
            except Exception as e:
                logger.error(f"Failed to send translated message chunk: {e}")
                bot.reply_to(message, f"❌ Произошла ошибка при отправке сообщения. Убедитесь, что у создателя бота есть подписка Telegram Premium.\nДетали ошибки: `{e}`", parse_mode="Markdown")
                break

if __name__ == "__main__":
    if bot:
        print("Bot is starting polling...")
        logger.info("Bot started polling successfully.")
        bot.infinity_polling()
    else:
        print("[ERROR] Bot could not start. Please configure .env first.")
