import os
import logging
import threading
import asyncio
import sqlite3
import requests
from http.server import HTTPServer, BaseHTTPRequestHandler

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from questions import (
    KLIMOV_QUESTIONS, 
    HOLLAND_QUESTIONS, 
    YOVAYSHA_QUESTIONS, 
    IKIGAI_QUESTIONS, 
    SCHEIN_QUESTIONS
)

# ----------------------------------------------------------------------
# 1. НАСТРОЙКИ И АДМИНИСТРИРОВАНИЕ
# ----------------------------------------------------------------------
ADMIN_USERNAME = "Zhomart773"  # Ваш логин Telegram без @
KASPI_PHONE = "+7 778 391 72 03"
PRICE_KZT = "1 500 ₸"

# ----------------------------------------------------------------------
# 2. РАБОТА С БАЗОЙ ДАННЫХ SQLITE
# ----------------------------------------------------------------------
DB_PATH = "bot_database.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            free_tests_used INTEGER DEFAULT 0,
            is_paid INTEGER DEFAULT 0,
            lang TEXT DEFAULT 'ru'
        )
    ''')
    conn.commit()
    conn.close()
    print("✅ База данных SQLite успешно инициализирована!")

def check_user_access(user_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT free_tests_used, is_paid FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    
    if not row:
        cursor.execute("INSERT INTO users (user_id, free_tests_used, is_paid) VALUES (?, 0, 0)", (user_id,))
        conn.commit()
        conn.close()
        return True  # 1 бесплатная попытка
        
    free_used, is_paid = row
    conn.close()
    
    if is_paid == 1 or free_used < 1:
        return True
    return False

def record_test_completion(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET free_tests_used = free_tests_used + 1 WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()

def grant_paid_access(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("INSERT INTO users (user_id, free_tests_used, is_paid) VALUES (?, 0, 1) ON CONFLICT(user_id) DO UPDATE SET is_paid=1", (user_id,))
    conn.commit()
    conn.close()

def lock_user_access(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("INSERT INTO users (user_id, free_tests_used, is_paid) VALUES (?, 1, 0) ON CONFLICT(user_id) DO UPDATE SET free_tests_used=1, is_paid=0", (user_id,))
    conn.commit()
    conn.close()

def reset_user_access(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET free_tests_used = 0, is_paid = 0 WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()

# ----------------------------------------------------------------------
# 3. ЗАГРУЗКА БАЗЫ ЗНАНИЙ
# ----------------------------------------------------------------------
KB_FILE_PATH = "knowledge_base_proforientation.txt"
KB_CONTENT = ""

if os.path.exists(KB_FILE_PATH):
    try:
        with open(KB_FILE_PATH, "r", encoding="utf-8") as f:
            KB_CONTENT = f.read()
        print("✅ База знаний успешно загружена из файла!")
    except Exception as e:
        logging.error(f"Ошибка чтения файла базы знаний: {e}")

# ----------------------------------------------------------------------
# 4. СЕРВЕР HEALTH-CHECK ДЛЯ RENDER И CRON-JOB
# ----------------------------------------------------------------------
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        response_text = b"OK"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(response_text)))
        self.end_headers()
        self.wfile.write(response_text)
        
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "2")
        self.end_headers()

    def log_message(self, format, *args):
        return

def run_health_check_server():
    port = int(os.getenv("PORT", 8080))
    try:
        server = HTTPServer(("", port), HealthCheckHandler)
        print(f"🌐 Health-check сервер запущен на порту {port}!")
        server.serve_forever()
    except Exception as e:
        logging.error(f"❌ Ошибка запуска Health-check сервера: {e}")

BOT_TOKEN = os.getenv("BOT_TOKEN")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
MODEL_NAME = "qwen/qwen3.8-27b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# ----------------------------------------------------------------------
# 5. СОСТОЯНИЯ FSM
# ----------------------------------------------------------------------
class UserState(StatesGroup):
    lang = State()          
    mode = State()          
    test_type = State()     
    full_index = State()    
    step = State()          
    answers = State()       
    all_results = State()   

TEST_SEQUENCE = ["klimov", "holland", "yovaysha", "ikigai", "schein"]

TEST_NAMES = {
    "klimov": {"ru": "📌 Тест 1: Предмет труда (Климов)", "kz": "📌 1-тест: Еңбек пәні (Климов)"},
    "holland": {"ru": "🎯 Тест 2: Тип личности (Холланд RIASEC)", "kz": "🎯 2-тест: Тұлға типі (Холланд RIASEC)"},
    "yovaysha": {"ru": "📊 Тест 3: Склонности (Йовайши)", "kz": "📊 3-тест: Бейімділіктер (Йовайши)"},
    "ikigai": {"ru": "🌸 Тест 4: Архетипы Икигай (11 ролей)", "kz": "🌸 4-тест: Икигай архетиптері (11 рөл)"},
    "schein": {"ru": "⚓ Тест 5: Ценности карьеры (Шейн)", "kz": "⚓ 5-тест: Мансап құндылықтары (Шейн)"}
}

# ----------------------------------------------------------------------
# 6. ВЫЗОВ ИИ GROQ И ОТПРАВКА СООБЩЕНИЙ
# ----------------------------------------------------------------------
async def send_long_message(message: types.Message, text: str, reply_markup=None):
    if len(text) <= 4000:
        try:
            await message.answer(text, reply_markup=reply_markup, parse_mode="Markdown")
        except Exception:
            await message.answer(text, reply_markup=reply_markup)
        return
    
    chunks = []
    while len(text) > 4000:
        split_pos = text.rfind("\n", 0, 4000)
        if split_pos == -1:
            split_pos = 4000
        chunks.append(text[:split_pos])
        text = text[split_pos:].lstrip()
    if text:
        chunks.append(text)
        
    for i, chunk in enumerate(chunks):
        markup = reply_markup if i == len(chunks) - 1 else None
        try:
            await message.answer(chunk, reply_markup=markup, parse_mode="Markdown")
        except Exception:
            await message.answer(chunk, reply_markup=markup)

def call_groq_api(prompt: str) -> str:
    clean_key = GROQ_API_KEY.strip() if GROQ_API_KEY else ""
    headers = {
        "Authorization": f"Bearer {clean_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.4,
        "max_tokens": 900
    }
    try:
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=35)
        if res.status_code != 200:
            logging.error(f"Groq API Error {res.status_code}: {res.text}")
            return f"⚠️ Ошибка сервера ИИ ({res.status_code})"
        return res.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logging.error(f"Groq Request Exception: {e}")
        return f"⚠️ Ошибка подключения к ИИ: {e}"

# ----------------------------------------------------------------------
# 7. КНОПКИ И МЕНЮ
# ----------------------------------------------------------------------
def get_language_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇰🇿 Қазақша", callback_data="set_lang_kz")],
        [InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_lang_ru")]
    ])

def get_main_keyboard(lang: str):
    if lang == "kz":
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Толық кешенді портрет (Барлық 5 тест)", callback_data="start_full_mode")],
            [InlineKeyboardButton(text="📌 1-тест: Еңбек пәні (Климов)", callback_data="start_single_klimov")],
            [InlineKeyboardButton(text="🎯 2-тест: Тұлға типі (Холланд RIASEC)", callback_data="start_single_holland")],
            [InlineKeyboardButton(text="📊 3-тест: Бейімділіктер (Йовайши)", callback_data="start_single_yovaysha")],
            [InlineKeyboardButton(text="🌸 4-тест: Икигай архетиптері (11 рөл)", callback_data="start_single_ikigai")],
            [InlineKeyboardButton(text="⚓ 5-тест: Мансап құндылықтары (Шейн)", callback_data="start_single_schein")],
            [InlineKeyboardButton(text="🌐 Тілді ауыстыру / Сменить язык", callback_data="change_lang")]
        ])
    else:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Комплексный портрет (Все 5 тестов)", callback_data="start_full_mode")],
            [InlineKeyboardButton(text="📌 Тест 1: Предмет труда (Климов)", callback_data="start_single_klimov")],
            [InlineKeyboardButton(text="🎯 Тест 2: Тип личности (Холланд RIASEC)", callback_data="start_single_holland")],
            [InlineKeyboardButton(text="📊 Тест 3: Склонности (Йовайши)", callback_data="start_single_yovaysha")],
            [InlineKeyboardButton(text="🌸 Тест 4: Архетипы Икигай (11 ролей)", callback_data="start_single_ikigai")],
            [InlineKeyboardButton(text="⚓ Тест 5: Ценности карьеры (Шейн)", callback_data="start_single_schein")],
            [InlineKeyboardButton(text="🌐 Сменить язык / Тілді ауыстыру", callback_data="change_lang")]
        ])

async def show_paywall(message: types.Message, lang: str, user_id: int):
    clean_admin = ADMIN_USERNAME.replace('@', '').strip()
    
    # Формируем чистую ссылку на Telegram без спецсимволов и скобок
    domain = "t.me"
    tg_url = f"https://{domain}/{clean_admin}"
    
    if lang == "kz":
        pay_text = (
            f"🔒 **Тегін сынақ лимиті аяқталды.**\n\n"
            f"Профориентациялық тестілеуді қайта өту немесе толық портретті алу үшін қолжетімділікті төлеңіз.\n\n"
            f"💳 **Төлем құны:** {PRICE_KZT}\n"
            f"📱 **Kaspi Перевод:** `{KASPI_PHONE}`\n"
            f"🆔 **Сіздің Telegram ID:** `{user_id}`\n\n"
            f"Төлем жасаған соң, чек скриншотын мен Telegram ID-ді менеджерге жіберіңіз: @{clean_admin}"
        )
        btn_text = "💬 Чек жіберу (Менеджер)"
    else:
        pay_text = (
            f"🔒 **Бесплатный лимит попыток исчерпан.**\n\n"
            f"Для повторного прохождения тестов и получения подробного портрета необходимо оплатить доступ.\n\n"
            f"💳 **Стоимость доступа:** {PRICE_KZT}\n"
            f"📱 **Kaspi Перевод:** `{KASPI_PHONE}`\n"
            f"🆔 **Ваш Telegram ID:** `{user_id}`\n\n"
            f"После оплаты отправьте скриншот чека и ваш ID администратору: @{clean_admin}"
        )
        btn_text = "💬 Отправить чек (Менеджер)"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_text, url=tg_url)]
    ])
    await message.answer(pay_text, reply_markup=keyboard, parse_mode="Markdown")

# ----------------------------------------------------------------------
# 8. ОБРАБОТЧИКИ КОМАНД И ТЕСТОВ
# ----------------------------------------------------------------------
@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    welcome_text = (
        "👋 **Сәлеметсіз бе! / Здравствуйте!**\n\n"
        "Өзіңізге ыңғайлы тілді таңдаңыз:\n"
        "Выберите удобный для вас язык:"
    )
    await message.answer(welcome_text, reply_markup=get_language_keyboard(), parse_mode="Markdown")

@dp.message(Command("grant"))
async def cmd_grant_access(message: types.Message):
    args = message.text.split()
    if len(args) > 1 and args[1].isdigit():
        target_id = int(args[1])
        grant_paid_access(target_id)
        await message.answer(f"✅ Пользователю `{target_id}` успешно выдан полный доступ!", parse_mode="Markdown")
        try:
            await bot.send_message(target_id, "🎉 **Вам открыт полный оплаченный доступ к профориентационным тестам!**\nНажмите /start для начала.", parse_mode="Markdown")
        except Exception:
            pass
    else:
        await message.answer("⚠️ Использование: `/grant Telegram_ID` (например, `/grant 12345678`)", parse_mode="Markdown")

@dp.message(Command("lock"))
async def cmd_lock_self(message: types.Message):
    lock_user_access(message.from_user.id)
    await message.answer("🔒 **Ваш бесплатный доступ заблокирован.** Нажмите на любой тест в меню, чтобы проверить окно оплаты!", parse_mode="Markdown")

@dp.message(Command("reset"))
async def cmd_reset_self(message: types.Message):
    reset_user_access(message.from_user.id)
    await message.answer("🔄 **Ваш доступ сброшен.** Вы снова можете пройти 1 бесплатный тест!", parse_mode="Markdown")

@dp.callback_query(F.data.in_(["set_lang_kz", "set_lang_ru", "change_lang"]))
async def select_language(callback: types.CallbackQuery, state: FSMContext):
    if callback.data == "change_lang":
        await callback.message.answer("Өзіңізге ыңғайлы тілді таңдаңыз / Выберите удобный язык:", reply_markup=get_language_keyboard())
        await callback.answer()
        return

    lang = "kz" if callback.data == "set_lang_kz" else "ru"
    await state.update_data(lang=lang)
    await callback.answer()
    
    if lang == "kz":
        text = "✅ **Қазақ тілі таңдалды.**\nТөмендегі мәзірден керекті профориентациялық тестті таңдаңыз:"
    else:
        text = "✅ **Выбран русский язык.**\nВыберите нужный профориентационный тест из меню ниже:"
        
    await callback.message.answer(text, reply_markup=get_main_keyboard(lang), parse_mode="Markdown")

def set_user_lang(user_id: int, lang: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))
    conn.commit()
    conn.close()

def get_user_lang(user_id: int) -> str:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row and row[0] else "ru"
    
@dp.callback_query(F.data.startswith("start_single_"))
async def start_single_test(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    user_data = await state.get_data()
    lang = user_data.get("lang", "ru")
    
    if not check_user_access(user_id):
        await callback.answer()
        await show_paywall(callback.message, lang, user_id)
        return

    test_type = callback.data.replace("start_single_", "")
    await state.update_data(mode="single", test_type=test_type, step=0, answers={}, user_id=user_id)
    await callback.answer()
    
    test_title = TEST_NAMES.get(test_type, {}).get(lang, test_type)
    msg_start = f"▶️ **Басталды:** {test_title}" if lang == "kz" else f"▶️ **Начинаем:** {test_title}"
    await callback.message.answer(msg_start, parse_mode="Markdown")
    
    await send_question(callback.message, state)

@dp.callback_query(F.data == "start_full_mode")
async def start_full_mode(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    user_data = await state.get_data()
    lang = user_data.get("lang", "ru")
    
    if not check_user_access(user_id):
        await callback.answer()
        await show_paywall(callback.message, lang, user_id)
        return

    await state.update_data(mode="full", full_index=0, test_type=TEST_SEQUENCE[0], step=0, answers={}, all_results={}, user_id=user_id)
    await callback.answer()
    
    if lang == "kz":
        msg = "🚀 **Толық кешенді профориентация басталды (Барлық 5 тест)!**\n\n1-кезең: 📌 Еңбек пәні (Климов)"
    else:
        msg = "🚀 **Начинаем полный комплексный портрет (Все 5 тестов)!**\n\nЭтап 1 из 5: 📌 Предмет труда (Климов)"
        
    await callback.message.answer(msg, parse_mode="Markdown")
    await send_question(callback.message, state)

async def send_question(message: types.Message, state: FSMContext):
    data = await state.get_data()
    test_type = data.get("test_type", "klimov")
    step = data.get("step", 0)
    lang = data.get("lang", "ru")
    mode = data.get("mode", "single")
    full_index = data.get("full_index", 0)
    
    questions_map = {
        "klimov": KLIMOV_QUESTIONS,
        "holland": HOLLAND_QUESTIONS,
        "yovaysha": YOVAYSHA_QUESTIONS,
        "ikigai": IKIGAI_QUESTIONS,
        "schein": SCHEIN_QUESTIONS
    }
    questions = questions_map.get(test_type, KLIMOV_QUESTIONS)
    
    if step >= len(questions):
        await finish_current_step(message, state)
        return
        
    q = questions[step]
    
    prefix = ""
    if mode == "full":
        prefix = f"Раздел {full_index + 1}/5 | " if lang == "ru" else f"{full_index + 1}/5 Бөлім | "
        
    text_header = f"**{prefix}Вопрос {step + 1} / {len(questions)}**" if lang == "ru" else f"**{prefix}Сұрақ {step + 1} / {len(questions)}**"
    
    if "question" in q:
        q_text = q["question"][lang] if isinstance(q["question"], dict) else q["question"]
        text_header += f"\n_{q_text}_"
        
    text_a = q["a"][lang] if isinstance(q["a"], dict) else q["a"]
    text_b = q["b"][lang] if isinstance(q["b"], dict) else q["b"]
        
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"1️⃣ {text_a}", callback_data="ans_a")],
        [InlineKeyboardButton(text=f"2️⃣ {text_b}", callback_data="ans_b")]
    ])
    
    await message.answer(f"{text_header}\n\n1️⃣ {text_a}\n2️⃣ {text_b}", reply_markup=keyboard, parse_mode="Markdown")

async def process_choice(message: types.Message, state: FSMContext, choice_code: str):
    data = await state.get_data()
    test_type = data.get("test_type", "klimov")
    step = data.get("step", 0)
    answers = data.get("answers", {})
    
    questions_map = {
        "klimov": KLIMOV_QUESTIONS,
        "holland": HOLLAND_QUESTIONS,
        "yovaysha": YOVAYSHA_QUESTIONS,
        "ikigai": IKIGAI_QUESTIONS,
        "schein": SCHEIN_QUESTIONS
    }
    questions = questions_map.get(test_type, KLIMOV_QUESTIONS)
    
    if step >= len(questions):
        return
        
    q = questions[step]
    selected_option = q["a"] if choice_code == "ans_a" else q["b"]
    
    category = selected_option["cat"] if isinstance(selected_option, dict) and "cat" in selected_option else str(selected_option)
    answers[category] = answers.get(category, 0) + 1
    
    await state.update_data(step=step + 1, answers=answers)
    await send_question(message, state)

@dp.callback_query(F.data.in_(["ans_a", "ans_b"]))
async def process_callback_answer(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await process_choice(callback.message, state, callback.data)

@dp.message(F.text & ~F.text.startswith("/"))
async def process_text_answer(message: types.Message, state: FSMContext):
    data = await state.get_data()
    if not data or "test_type" not in data or "step" not in data:
        lang = data.get("lang", "ru") if data else "ru"
        await message.answer("Пожалуйста, выберите тест из меню:" if lang == "ru" else "Мәзірден тестті таңдаңыз:", reply_markup=get_main_keyboard(lang))
        return
        
    txt = message.text.strip().lower()
    if txt in ["1", "1️⃣", "а", "a", "1-і", "1-ші", "первый"]:
        await process_choice(message, state, "ans_a")
    elif txt in ["2", "2️⃣", "б", "b", "2-і", "2-ші", "второй"]:
        await process_choice(message, state, "ans_b")
    else:
        lang = data.get("lang", "ru")
        msg = "Пожалуйста, ответьте цифрой **1** или **2** (или нажмите на кнопку)." if lang == "ru" else "Өтініш, **1** немесе **2** санын жазыңыз (немесе батырманы басыңыз)."
        await message.answer(msg, parse_mode="Markdown")

async def finish_current_step(message: types.Message, state: FSMContext):
    data = await state.get_data()
    mode = data.get("mode", "single")
    test_type = data.get("test_type", "klimov")
    answers = data.get("answers", {})
    lang = data.get("lang", "ru")
    user_id = data.get("user_id", message.from_user.id)
    
    kb_context = f"\n\nОБЯЗАТЕЛЬНО ИСПОЛЬЗУЙ СЛЕДУЮЩУЮ БАЗУ ЗНАНИЙ И МАТРИЦУ РАСШИФРОВКИ:\n{KB_CONTENT}\n" if KB_CONTENT else ""
    
    if mode == "single":
        wait_text = "⏳ **ИИ анализирует ваши ответы... Пожалуйста, подождите...**" if lang == "ru" else "⏳ **Жасанды интеллект жауаптарыңызды талдауда... Күте тұрыңыз...**"
        await message.answer(wait_text, parse_mode="Markdown")
        
        prompt_lang = "СТРОГО НА РУССКОМ ЯЗЫКЕ" if lang == "ru" else "СТРОГО НА КАЗАХСКОМ ЯЗЫКЕ"
        prompt = f"""
Ты профессиональный профориентолог и эксперт по психологическому тестированию.
{kb_context}
Пользователь прошел тест: {test_type.upper()}.
Набранные баллы: {answers}.

Сформируй развернутый аналитический отчет {prompt_lang} НА ОСНОВЕ ПРЕДОСТАВЛЕННОЙ БАЗЫ ЗНАНИЙ:
1. Опиши ведущие склонности, психотип и профессионально важные качества (ПВК) пользователя.
2. Предложи 3-5 конкретных актуальных профессий из базы знаний с описанием Требований к навыкам (Hard/Soft Skills).
3. Дай пошаговые рекомендации по выбору образования и карьере (согласно направлениям обучения из базы знаний).
"""
        result_text = await asyncio.to_thread(call_groq_api, prompt)
        record_test_completion(user_id)  # Фиксируем списание у РЕАЛЬНОГО ПОЛЬЗОВАТЕЛЯ
        await send_long_message(message, result_text, reply_markup=get_main_keyboard(lang))
        await state.clear()
        await state.update_data(lang=lang)
        
    else: # full mode
        full_index = data.get("full_index", 0)
        all_results = data.get("all_results", {})
        all_results[test_type] = answers
        
        next_index = full_index + 1
        if next_index < len(TEST_SEQUENCE):
            next_test = TEST_SEQUENCE[next_index]
            await state.update_data(full_index=next_index, test_type=next_test, step=0, answers={}, all_results=all_results, user_id=user_id)
            
            test_title = TEST_NAMES.get(next_test, {}).get(lang, next_test)
            msg_next = f"✅ **Раздел {full_index + 1}/5 завершен!**\n\nПереходим к этапу {next_index + 1}/5: {test_title}" if lang == "ru" else f"✅ **{full_index + 1}/5 бөлім аяқталды!**\n\nКелесі кезең {next_index + 1}/5: {test_title}"
            await message.answer(msg_next, parse_mode="Markdown")
            await send_question(message, state)
        else:
            wait_text = "⏳ **Все 5 тестов пройдены! ИИ формирует ваш единый портрет...**" if lang == "ru" else "⏳ **Барлық 5 тест аяқталды! Жасанды интеллект толық кешенді портретіңізді жасауда...**"
            await message.answer(wait_text, parse_mode="Markdown")
            
            prompt_lang = "СТРОГО НА РУССКОМ ЯЗЫКЕ" if lang == "ru" else "СТРОГО НА КАЗАХСКОМ ЯЗЫКЕ"
            prompt = f"""
Ты главный эксперт по профориентации.
{kb_context}
Пользователь прошел ПОЛНЫЙ КОМПЛЕКС из 5 тестов.
Итоговая психометрическая матрица баллов по всем шкалам: {all_results}.

Сформируй ГЛУБОКИЙ ЕДИНЫЙ ПРОФОРИЕНТАЦИОННЫЙ ПОРТРЕТ {prompt_lang} НА ОСНОВЕ ПРЕДОСТАВЛЕННОЙ БАЗЫ ЗНАНИЙ:
1. Синтезируй результаты: Предмет труда (Климов) + Тип личности (Холланд) + Склонности (Йовайши) + Архетип (Икигай) + Якоря карьеры (Шейн).
2. Выдели идеальный профиль человека, его суперсилы и профессионально важные качества (ПВК) из базы знаний.
3. Подбери 3-5 идеально подходящих профессий с описанием необходимых Hard/Soft Skills из базы знаний.
4. Построй персональную дорожную карту развития и укажи подходящие направления высшего и среднего образования из базы знаний.
"""
            result_text = await asyncio.to_thread(call_groq_api, prompt)
            record_test_completion(user_id)  # Фиксируем списание у РЕАЛЬНОГО ПОЛЬЗОВАТЕЛЯ
            await send_long_message(message, result_text, reply_markup=get_main_keyboard(lang))
            await state.clear()
            await state.update_data(lang=lang)

# ----------------------------------------------------------------------
# 9. ЗАПУСК БОТА
# ----------------------------------------------------------------------
async def main():
    logging.basicConfig(level=logging.INFO)
    init_db()
    await bot.delete_webhook(drop_pending_updates=True)
    print("🚀 Бот профориентации запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    threading.Thread(target=run_health_check_server, daemon=True).start()
    asyncio.run(main())
