import os
import logging
import asyncio
import threading
import json
import aiohttp
import re
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

# Configure logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.DEBUG
)
logger = logging.getLogger(__name__)

# Flask App Setup
app = Flask(__name__)
app.secret_key = os.environ.get("SESSION_SECRET", "default_secret_key")
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

@app.route('/')
def home():
    return "ZonAtron Telegram Bot is running!"

@app.route('/health')
def health():
    return {"status": "healthy", "bot": "ZonAtron"}


# JSON file helpers
def load_data_from_json(filename):
    """Load data from JSON file"""
    try:
        if os.path.exists(filename):
            with open(filename, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {}
    except:
        return {}

def save_data_to_json(filename, data):
    """Save data to JSON file"""
    try:
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except:
        return False


# Bot Class
class UserBot:
    """Represents a user's bot instance"""
    def __init__(self, user_id, bot_token, bot_data):
        self.user_id = user_id
        self.bot_token = bot_token
        self.api_url = f"https://api.telegram.org/bot{bot_token}"
        self.running = False
        self.bot_data = bot_data
        self.main_bot = None  # type: ZonAtronBot | None

    async def send_message(self, chat_id, text, reply_markup=None):
        """Send message using user's bot token"""
        url = f"{self.api_url}/sendMessage"
        data = {'chat_id': chat_id, 'text': text}
        if reply_markup:
            data['reply_markup'] = json.dumps(reply_markup)

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=data) as response:
                    return response.status == 200
        except:
            return False

    async def get_updates(self, offset=None):
        """Get updates for user's bot"""
        url = f"{self.api_url}/getUpdates"
        params = {'timeout': 10}
        if offset:
            params['offset'] = offset

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params) as response:
                    if response.status == 200:
                        data = await response.json()
                        return data.get('result', [])
                    return []
        except:
            return []

    async def handle_user_bot_update(self, update):
        """Handle updates for user's bot"""
        try:
            if 'message' in update:
                message = update['message']
                chat_id = message['chat']['id']
                from_user = message.get('from', {})
                user_id = from_user.get('id')
                
                # Save user info to JSON
                self.save_bot_user_info(user_id, from_user)

                if 'text' in message:
                    text = message['text'].strip()

                    # Handle /start command
                    if text == '/start':
                        welcome_text = self.bot_data.get('welcome_text', 'سلام! ربات شما آماده است.')
                        
                        # Add "زون آترون" text instead of buttons
                        full_message = f"{welcome_text}\n\nزون آترون"
                        await self.send_message(chat_id, full_message)
                        
                    # Handle greetings
                    elif text.lower() in ['سلام', 'سلام علیکم', 'hi', 'hello']:
                        await self.send_message(chat_id, "سلام! چطور می‌تونم کمکتون کنم؟ 😊")
                        
                    # Handle custom buttons
                    else:
                        # Check custom buttons
                        buttons = self.bot_data.get('buttons', {})
                        for button_name, button_response in buttons.items():
                            if text.lower() == button_name.lower():
                                await self.send_message(chat_id, button_response)
                                return
                                
                        # Check conditions
                        conditions = self.bot_data.get('conditions', {})
                        for condition, response in conditions.items():
                            if condition.lower() in text.lower():
                                await self.send_message(chat_id, response)
                                return

        except Exception as e:
            logger.error(f"Error in user bot {self.user_id}: {e}")

    def save_bot_user_info(self, user_id, user_info):
        """Save bot user info to JSON"""
        try:
            data = load_data_from_json('bot_users.json')
            if str(self.user_id) not in data:
                data[str(self.user_id)] = {}
            
            data[str(self.user_id)][str(user_id)] = {
                'id': user_id,
                'username': user_info.get('username', ''),
                'first_name': user_info.get('first_name', ''),
                'last_name': user_info.get('last_name', '')
            }
            
            save_data_to_json('bot_users.json', data)
        except Exception as e:
            logger.error(f"Error saving bot user info: {e}")

    async def run_user_bot(self):
        """Run user's bot"""
        logger.info(f"Starting user bot for user {self.user_id}")
        self.running = True
        offset = None

        while self.running:
            try:
                updates = await self.get_updates(offset)
                for update in updates:
                    await self.handle_user_bot_update(update)
                    offset = update['update_id'] + 1
                await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"Error in user bot loop {self.user_id}: {e}")
                await asyncio.sleep(5)

        logger.info(f"User bot {self.user_id} stopped")


class ZonAtronBot:
    def __init__(self):
        # Get bot token from environment variable
        self.bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "default_token")
        self.api_url = f"https://api.telegram.org/bot{self.bot_token}"
        self.running = False

        # User states to track conversation flow
        self.user_states = {}  # user_id -> state
        self.user_bots = {}    # user_id -> UserBot instance
        self.user_bot_tasks = {}  # user_id -> asyncio task
        self.current_bot_selection = {}  # user_id -> selected bot index

        # Welcome message - FREE VERSION
        self.welcome_message = """🎉 زون آترون

ربات کاملاً رایگان 💎🙂

دستورات:
ساخت ربات جدید: /createnewbot
تنظیمات: /settings"""

    def is_bot_token(self, text):
        """Check if text looks like a bot token"""
        pattern = r'^\d+:[A-Za-z0-9_-]+$'
        return bool(re.match(pattern, text.strip()))

    async def get_bot_info(self, bot_token):
        """Get bot information from Telegram API"""
        url = f"https://api.telegram.org/bot{bot_token}/getMe"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data.get('ok'):
                            return data.get('result', {})
            return None
        except:
            return None

    async def send_message(self, chat_id, text, reply_markup=None):
        """Send a message to a chat with optional keyboard"""
        url = f"{self.api_url}/sendMessage"
        data = {
            'chat_id': chat_id,
            'text': text
        }

        if reply_markup:
            data['reply_markup'] = json.dumps(reply_markup)

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=data) as response:
                    if response.status == 200:
                        logger.info(f"Message sent successfully to chat {chat_id}")
                        return True
                    else:
                        logger.error(f"Failed to send message: {response.status}")
                        return False
        except Exception as e:
            logger.error(f"Error sending message: {e}")
            return False

    def get_user_bots(self, user_id):
        """Get list of user's bots"""
        tokens_data = load_data_from_json('tokens.json')
        user_bots = tokens_data.get(str(user_id), [])
        return user_bots

    async def show_user_bots_menu(self, chat_id, user_id):
        """Show user's existing bots for selection"""
        user_bots = self.get_user_bots(user_id)
        
        if not user_bots:
            await self.send_message(chat_id, "برای ساخت ربات لطفاً توکن ربات خود را که از قبل در @botfather ساخته اید را ارسال کنید:")
            self.user_states[user_id] = 'waiting_for_token'
            return

        text = "لطفاً یکی از موارد زیر را انتخاب کنید:\n\n"
        
        keyboard = {"inline_keyboard": []}
        
        for i, bot in enumerate(user_bots):
            bot_name = bot.get('bot_name', f'ربات {i+1}')
            text += f"ربات {i+1}: {bot_name}\n"
            keyboard["inline_keyboard"].append([
                {"text": f"ربات {i+1} شما ({bot_name})", "callback_data": f"select_bot_{i}"}
            ])
        
        # Add "Create new bot" button
        keyboard["inline_keyboard"].append([
            {"text": "ساخت ربات جدید", "callback_data": "create_new_bot"}
        ])
        
        await self.send_message(chat_id, text, keyboard)

    async def send_bot_management_menu(self, chat_id, user_id, bot_index):
        """Send bot management menu for selected bot"""
        user_bots = self.get_user_bots(user_id)
        if bot_index >= len(user_bots):
            await self.send_message(chat_id, "ربات انتخابی یافت نشد.")
            return

        bot = user_bots[bot_index]
        bot_name = bot.get('bot_name', 'نامشخص')
        
        text = f"تنظیمات ربات: {bot_name} 🎉\n\nربات کاملاً رایگان 💎🙂\n\nبرای مدیریت ربات خود از دکمه‌های زیر استفاده کنید:"

        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "🟢 شروع ربات", "callback_data": f"start_bot_{bot_index}"},
                    {"text": "🔴 خاموش ربات", "callback_data": f"stop_bot_{bot_index}"}
                ],
                [
                    {"text": "👋 خوشآمد", "callback_data": f"welcome_{bot_index}"},
                    {"text": "🔘 دکمه‌ها", "callback_data": f"buttons_{bot_index}"}
                ],
                [
                    {"text": "💬 شرط جواب", "callback_data": f"response_rules_{bot_index}"},
                    {"text": "👥 کاربران", "callback_data": f"users_{bot_index}"}
                ],
                [
                    {"text": "🛠️ ربات پشتیبانی", "callback_data": f"support_bot_{bot_index}"},
                    {"text": "👤 سازنده", "callback_data": f"creator_{bot_index}"}
                ],
                [
                    {"text": "🔙 بازگشت", "callback_data": "back_to_bot_list"}
                ]
            ]
        }

        await self.send_message(chat_id, text, keyboard)

    async def handle_callback_query(self, callback_query):
        """Handle inline keyboard button presses"""
        try:
            chat_id = callback_query['message']['chat']['id']
            user_id = callback_query['from']['id']
            callback_data = callback_query['data']

            if callback_data == "create_new_bot":
                await self.send_message(chat_id, "برای ساخت ربات لطفاً توکن ربات خود را که از قبل در @botfather ساخته اید را ارسال کنید:")
                self.user_states[user_id] = 'waiting_for_token'

            elif callback_data.startswith("select_bot_"):
                bot_index = int(callback_data.split("_")[2])
                self.current_bot_selection[user_id] = bot_index
                await self.send_bot_management_menu(chat_id, user_id, bot_index)

            elif callback_data == "back_to_bot_list":
                await self.show_user_bots_menu(chat_id, user_id)

            elif callback_data.startswith("start_bot_"):
                bot_index = int(callback_data.split("_")[2])
                await self.start_user_bot(chat_id, user_id, bot_index)

            elif callback_data.startswith("stop_bot_"):
                bot_index = int(callback_data.split("_")[2])
                await self.stop_user_bot(chat_id, user_id, bot_index)

            elif callback_data.startswith("welcome_"):
                bot_index = int(callback_data.split("_")[1])
                self.current_bot_selection[user_id] = bot_index
                text = """👋 خوشآمد
توضیحات: بعد از ارسال /start به ربات، ربات متن خوشآمد را ارسال میکند.
متن خوشآمد خود را زیر این پیام ارسال کنید:"""
                self.user_states[user_id] = 'waiting_for_welcome_text'
                await self.send_back_button(chat_id, text, bot_index)

            elif callback_data.startswith("buttons_"):
                bot_index = int(callback_data.split("_")[1])
                self.current_bot_selection[user_id] = bot_index
                text = "نام دکمه را انتخاب کنید:\n(مثلاً خرید)"
                self.user_states[user_id] = 'waiting_for_button_name'
                await self.send_back_button(chat_id, text, bot_index)

            elif callback_data.startswith("response_rules_"):
                bot_index = int(callback_data.split("_")[2])
                self.current_bot_selection[user_id] = bot_index
                text = "لطفاً شرط جدید را وارد کنید (مثال: سلام):"
                self.user_states[user_id] = 'waiting_for_new_condition'
                await self.send_back_button(chat_id, text, bot_index)

            elif callback_data.startswith("users_"):
                bot_index = int(callback_data.split("_")[1])
                await self.show_bot_users(chat_id, user_id, bot_index)

            elif callback_data.startswith("creator_"):
                bot_index = int(callback_data.split("_")[1])
                creator_text = """👤 اطلاعات سازنده:

آیدی سازنده: @ZonAtroon

شرکت سازنده: Zon Atroon

لطفاً فقط برای گزارش باگ یا اضافه کردن قابلیت جدید پیام بدید تا براتون اون قابلیت رو اضافه کنم و برای آموزش پیام ندید آموزش نمیدیم. ربات رو با تیم Zon Atroon ساختیم"""
                await self.send_back_button(chat_id, creator_text, bot_index)

            elif callback_data.startswith("support_bot_"):
                bot_index = int(callback_data.split("_")[2])
                self.current_bot_selection[user_id] = bot_index
                support_text = """🛠️ ربات پشتیبانی

پشتیبانی در حال حاضر در دسترس نیست. لطفاً یک متن برای پشتیبانی بنویسید کاربر پشتیبانی بعد از دیدن متن به پیروی شما جواب خواهد داد.

متن: """
                self.user_states[user_id] = 'waiting_for_support_message'
                await self.send_back_button(chat_id, support_text, bot_index)

            elif callback_data.startswith("back_to_menu_"):
                bot_index = int(callback_data.split("_")[3])
                await self.send_bot_management_menu(chat_id, user_id, bot_index)

        except Exception as e:
            logger.error(f"Error handling callback query: {e}")

    async def start_user_bot(self, chat_id, user_id, bot_index):
        """Start user's bot"""
        user_bots = self.get_user_bots(user_id)
        if bot_index >= len(user_bots):
            await self.send_message(chat_id, "ربات یافت نشد.")
            return

        bot_token = user_bots[bot_index]['token']
        bot_key = f"{user_id}_{bot_index}"
        
        if bot_key not in self.user_bot_tasks or self.user_bot_tasks[bot_key].done():
            # Load bot data
            bot_data = load_data_from_json('bot.json').get(f"{user_id}_{bot_index}", {})
            
            # Create and start user's bot
            user_bot = UserBot(user_id, bot_token, bot_data)
            user_bot.main_bot = self
            self.user_bots[bot_key] = user_bot

            # Start bot in background task
            task = asyncio.create_task(user_bot.run_user_bot())
            self.user_bot_tasks[bot_key] = task

            await self.send_message(chat_id, "🟢 ربات شما با موفقیت شروع شد و آماده پاسخگوئی است!")
        else:
            await self.send_message(chat_id, "⚠️ ربات شما در حال حاضر فعال است.")
        
        await self.send_bot_management_menu(chat_id, user_id, bot_index)

    async def stop_user_bot(self, chat_id, user_id, bot_index):
        """Stop user's bot"""
        bot_key = f"{user_id}_{bot_index}"
        
        if bot_key in self.user_bot_tasks and not self.user_bot_tasks[bot_key].done():
            if bot_key in self.user_bots:
                self.user_bots[bot_key].running = False
            self.user_bot_tasks[bot_key].cancel()
            await self.send_message(chat_id, "🔴 ربات شما متوقف شد.")
        else:
            await self.send_message(chat_id, "⚠️ ربات شما در حال حاضر فعال نیست.")
        
        await self.send_bot_management_menu(chat_id, user_id, bot_index)

    async def show_bot_users(self, chat_id, user_id, bot_index):
        """Show bot users list"""
        bot_users_data = load_data_from_json('bot_users.json')
        user_bot_users = bot_users_data.get(str(user_id), {})
        
        if user_bot_users:
            text = f"👥 لیست کاربران ربات شما:\n\nتعداد کل کاربران: {len(user_bot_users)}\n\n"
            for i, (bot_user_id, user_info) in enumerate(user_bot_users.items(), 1):
                name = user_info.get('first_name', '') + ' ' + user_info.get('last_name', '')
                username = user_info.get('username', '')
                text += f"{i}. آیدی: {bot_user_id}"
                if name.strip():
                    text += f" | نام: {name.strip()}"
                if username:
                    text += f" | @{username}"
                text += "\n"
        else:
            text = "👥 کاربران\n\nهنوز هیچ کاربری از ربات شما استفاده نکرده است."
        
        await self.send_back_button(chat_id, text, bot_index)

    async def send_back_button(self, chat_id, text, bot_index):
        """Send message with back button"""
        keyboard = {
            "inline_keyboard": [
                [{"text": "🔙 بازگشت", "callback_data": f"back_to_menu_{bot_index}"}]
            ]
        }
        await self.send_message(chat_id, text, keyboard)

    async def handle_message(self, message):
        """Handle incoming messages"""
        try:
            chat_id = message['chat']['id']
            user_id = message['from']['id']
            
            if 'text' in message:
                text = message['text'].strip()
                user_state = self.user_states.get(user_id)

                if text == '/start':
                    await self.send_message(chat_id, self.welcome_message)
                    
                elif text == '/createnewbot':
                    await self.show_user_bots_menu(chat_id, user_id)
                    
                elif text == '/settings':
                    await self.show_user_bots_menu(chat_id, user_id)

                # Handle user states
                elif user_state == 'waiting_for_token':
                    if self.is_bot_token(text):
                        # Validate token
                        bot_info = await self.get_bot_info(text)
                        if bot_info:
                            # Save token data
                            tokens_data = load_data_from_json('tokens.json')
                            if str(user_id) not in tokens_data:
                                tokens_data[str(user_id)] = []
                            
                            # Add new bot
                            new_bot = {
                                'token': text,
                                'bot_name': bot_info.get('first_name', ''),
                                'bot_username': bot_info.get('username', ''),
                                'created_by': {
                                    'user_id': user_id,
                                    'username': message['from'].get('username', ''),
                                    'first_name': message['from'].get('first_name', ''),
                                    'last_name': message['from'].get('last_name', '')
                                }
                            }
                            
                            tokens_data[str(user_id)].append(new_bot)
                            save_data_to_json('tokens.json', tokens_data)
                            
                            # Initialize bot settings
                            bot_index = len(tokens_data[str(user_id)]) - 1
                            bot_data = load_data_from_json('bot.json')
                            bot_data[f"{user_id}_{bot_index}"] = {
                                'welcome_text': 'سلام! ربات شما آماده است.',
                                'buttons': {},
                                'conditions': {}
                            }
                            save_data_to_json('bot.json', bot_data)
                            
                            del self.user_states[user_id]
                            await self.send_message(chat_id, f"✅ ربات {bot_info.get('first_name', '')} با موفقیت اضافه شد!")
                            await self.send_bot_management_menu(chat_id, user_id, bot_index)
                        else:
                            await self.send_message(chat_id, "❌ توکن نامعتبر است. لطفاً توکن صحیح را وارد کنید.")
                    else:
                        await self.send_message(chat_id, "❌ فرمت توکن اشتباه است. لطفاً توکن صحیح را وارد کنید.")

                elif user_state == 'waiting_for_welcome_text':
                    bot_index = self.current_bot_selection.get(user_id, 0)
                    # Save welcome text
                    bot_data = load_data_from_json('bot.json')
                    bot_key = f"{user_id}_{bot_index}"
                    if bot_key not in bot_data:
                        bot_data[bot_key] = {}
                    bot_data[bot_key]['welcome_text'] = text
                    save_data_to_json('bot.json', bot_data)
                    
                    await self.send_message(chat_id, "✅ متن خوشآمد با موفقیت ثبت شد.")
                    del self.user_states[user_id]
                    await self.send_bot_management_menu(chat_id, user_id, bot_index)

                elif user_state == 'waiting_for_button_name':
                    # Save button name and ask for response
                    self.user_states[user_id] = f'waiting_for_button_response:{text}'
                    await self.send_message(chat_id, f"بعد کلیک روی دکمه چه چیزی نوشته شود:\n(مثلا کیک ۲۰ تومان)")

                elif user_state and user_state.startswith('waiting_for_button_response:'):
                    button_name = user_state.split(':', 1)[1]
                    button_response = text
                    bot_index = self.current_bot_selection.get(user_id, 0)
                    
                    # Save button
                    bot_data = load_data_from_json('bot.json')
                    bot_key = f"{user_id}_{bot_index}"
                    if bot_key not in bot_data:
                        bot_data[bot_key] = {}
                    if 'buttons' not in bot_data[bot_key]:
                        bot_data[bot_key]['buttons'] = {}
                    
                    bot_data[bot_key]['buttons'][button_name] = button_response
                    save_data_to_json('bot.json', bot_data)
                    
                    await self.send_message(chat_id, "✅ دکمه جدید با موفقیت اضافه شد.")
                    del self.user_states[user_id]
                    await self.send_bot_management_menu(chat_id, user_id, bot_index)

                elif user_state == 'waiting_for_new_condition':
                    # Save new condition trigger
                    self.user_states[user_id] = f'waiting_for_condition_response:{text}'
                    await self.send_message(chat_id, f"حالا پاسخ برای شرط '{text}' را وارد کنید:")

                elif user_state and user_state.startswith('waiting_for_condition_response:'):
                    condition = user_state.split(':', 1)[1]
                    response = text
                    bot_index = self.current_bot_selection.get(user_id, 0)
                    
                    # Save condition
                    bot_data = load_data_from_json('bot.json')
                    bot_key = f"{user_id}_{bot_index}"
                    if bot_key not in bot_data:
                        bot_data[bot_key] = {}
                    if 'conditions' not in bot_data[bot_key]:
                        bot_data[bot_key]['conditions'] = {}
                    
                    bot_data[bot_key]['conditions'][condition] = response
                    save_data_to_json('bot.json', bot_data)
                    
                    await self.send_message(chat_id, "✅ شرط جدید با موفقیت اضافه شد.")
                    del self.user_states[user_id]
                    await self.send_bot_management_menu(chat_id, user_id, bot_index)

                elif user_state == 'waiting_for_support_message':
                    if text.lower() == 'لغو':
                        bot_index = self.current_bot_selection.get(user_id, 0)
                        await self.send_message(chat_id, "درخواست پشتیبانی لغو شد.")
                        del self.user_states[user_id]
                        await self.send_bot_management_menu(chat_id, user_id, bot_index)
                    else:
                        # Save support message to how.json
                        support_data = load_data_from_json('how.json')
                        if 'support_requests' not in support_data:
                            support_data['support_requests'] = []
                        
                        user_info = message.get('from', {})
                        support_request = {
                            'user_id': user_id,
                            'username': user_info.get('username', ''),
                            'first_name': user_info.get('first_name', ''),
                            'last_name': user_info.get('last_name', ''),
                            'message': text
                        }
                        
                        support_data['support_requests'].append(support_request)
                        save_data_to_json('how.json', support_data)
                        
                        bot_index = self.current_bot_selection.get(user_id, 0)
                        await self.send_message(chat_id, "✅ پیام شما برای پشتیبانی ارسال شد. به زودی پاسخ خواهید گرفت.")
                        del self.user_states[user_id]
                        await self.send_bot_management_menu(chat_id, user_id, bot_index)

        except Exception as e:
            logger.error(f"Error handling message: {e}")

    async def get_updates(self, offset=None):
        """Get updates from Telegram"""
        url = f"{self.api_url}/getUpdates"
        params = {'timeout': 10}
        if offset:
            params['offset'] = offset

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params) as response:
                    if response.status == 200:
                        data = await response.json()
                        return data.get('result', [])
                    return []
        except Exception as e:
            logger.error(f"Failed to get updates: {e}")
            return []

    async def handle_update(self, update):
        """Handle a single update"""
        try:
            if 'message' in update:
                await self.handle_message(update['message'])
            elif 'callback_query' in update:
                await self.handle_callback_query(update['callback_query'])
        except Exception as e:
            logger.error(f"Error handling update: {e}")

    async def run_bot(self):
        """Main bot loop"""
        logger.info("ZonAtron Bot started")
        self.running = True
        offset = None

        while self.running:
            try:
                updates = await self.get_updates(offset)
                for update in updates:
                    await self.handle_update(update)
                    offset = update['update_id'] + 1
                await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"Bot loop error: {e}")
                await asyncio.sleep(5)

        logger.info("ZonAtron Bot stopped")

    def start_bot_in_thread(self):
        """Start bot in a separate thread"""
        def run_async_bot():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self.run_bot())
            except KeyboardInterrupt:
                logger.info("Bot stopped by user")
            except Exception as e:
                logger.error(f"Bot error: {e}")
            finally:
                loop.close()

        bot_thread = threading.Thread(target=run_async_bot, daemon=True)
        bot_thread.start()
        return bot_thread


# Create global bot instance
zonatron_bot = ZonAtronBot()

def start_telegram_bot():
    """Function to start the Telegram bot"""
    return zonatron_bot.start_bot_in_thread()

# Start the Telegram bot immediately when this module is imported
logger.info("Starting Telegram bot...")
bot_thread = start_telegram_bot()
logger.info("Telegram bot thread started successfully")

if __name__ == '__main__':
    try:
        # Start the Flask web server
        logger.info("Starting Flask web server on port 5000...")
        app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
    except KeyboardInterrupt:
        logger.info("Application stopped by user")
    except Exception as e:
        logger.error(f"Application error: {e}")
