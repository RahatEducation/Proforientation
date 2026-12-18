import os
import logging
import threading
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
# 1. КОНФИГУРАЦИЯ И СЕРВЕР HEALTH-CHECK ДЛЯ RENDER
# ----------------------------------------------------------------------
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

def run_health_check_server():
    port = int(os.getenv("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()

BOT_TOKEN = os.getenv("BOT_TOKEN")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
MODEL_NAME = "qwen/qwen3.8-27b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# ----------------------------------------------------------------------
# 2. СОСТОЯНИЯ FSM
# ----------------------------------------------------------------------
class UserState(StatesGroup):
    lang = State()        # "kz" или "ru"
    test_type = State()   # "klimov", "holland", "yovaysha", "ikigai", "schein", "full"
    step = State()
    answers = State()

# ----------------------------------------------------------------------
# 3. ВЫЗОВ GROQ API
# ----------------------------------------------------------------------
def call_groq_api(prompt: str) -> str:
    clean_key = GROQ_API_KEY.strip() if GROQ_API_KEY else ""
    headers = {
        "Authorization": f"Bearer {clean_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.5,
        "max_tokens": 1200
    }
    try:
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=35)
        if res.status_code != 200:
            logging.error(f"Groq API Error {res.status_code}: {res.text}")
            return f"⚠️ Ошибка Groq API ({res.status_code}): {res.text[:150]}"
        return res.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logging.error(f"Groq Request Exception: {e}")
        return f"⚠️ Ошибка подключения к Groq: {e}"

# ----------------------------------------------------------------------
# 4. МЕНЮ И КНОПКИ
# ----------------------------------------------------------------------
def get_language_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇰🇿 Қазақша", callback_data="set_lang_kz")],
        [InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_lang_ru")]
    ])

def get_main_keyboard(lang: str):
    if lang == "kz":
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📌 1-тест: Еңбек пәні (Климов)", callback_data="start_klimov")],
            [InlineKeyboardButton(text="🎯 2-тест: Тұлға типі (Холланд RIASEC)", callback_data="start_holland")],
            [InlineKeyboardButton(text="📊 3-тест: Бейімділіктер (Йовайши)", callback_data="start_yovaysha")],
            [InlineKeyboardButton(text="🌸 4-тест: Икигай архетиптері (11 рөл)", callback_data="start_ikigai")],
            [InlineKeyboardButton(text="⚓ 5-тест: Мансап құндылықтары (Шейн)", callback_data="start_schein")],
            [InlineKeyboardButton(text="🚀 Толық кешенді талдау (Барлық 5 тест)", callback_data="start_klimov")],
            [InlineKeyboardButton(text="🌐 Тілді ауыстыру / Сменить язык", callback_data="change_lang")]
        ])
    else:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📌 Тест 1: Предмет труда (Климов)", callback_data="start_klimov")],
            [InlineKeyboardButton(text="🎯 Тест 2: Тип личности (Холланд RIASEC)", callback_data="start_holland")],
            [InlineKeyboardButton(text="📊 Тест 3: Склонности (Йовайши)", callback_data="start_yovaysha")],
            [InlineKeyboardButton(text="🌸 Тест 4: Архетипы Икигай (11 ролей)", callback_data="start_ikigai")],
            [InlineKeyboardButton(text="⚓ Тест 5: Ценности карьеры (Шейн)", callback_data="start_schein")],
            [InlineKeyboardButton(text="🚀 Комплексный портрет (Все 5 тестов)", callback_data="start_klimov")],
            [InlineKeyboardButton(text="🌐 Сменить язык / Тілді ауыстыру", callback_data="change_lang")]
        ])

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    welcome_text = (
        "👋 **Сәлеметсіз бе! / Здравствуйте!**\n\n"
        "Өзіңізге ыңғайлы тілді таңдаңыз:\n"
        "Выберите удобный для вас язык:"
    )
    await message.answer(welcome_text, reply_markup=get_language_keyboard(), parse_mode="Markdown")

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

@dp.callback_query(F.data.startswith("start_"))
async def start_selected_test(callback: types.CallbackQuery, state: FSMContext):
    test_type = callback.data.replace("start_", "")
    user_data = await state.get_data()
    lang = user_data.get("lang", "ru")
    
    await state.update_data(test_type=test_type, step=0, answers={})
    await callback.answer()
    await send_question(callback.message, state)

async def send_question(message: types.Message, state: FSMContext):
    data = await state.get_data()
    test_type = data.get("test_type", "klimov")
    step = data.get("step", 0)
    lang = data.get("lang", "ru")
    
    questions_map = {
        "klimov": KLIMOV_QUESTIONS,
        "holland": HOLLAND_QUESTIONS,
        "yovaysha": YOVAYSHA_QUESTIONS,
        "ikigai": IKIGAI_QUESTIONS,
        "schein": SCHEIN_QUESTIONS
    }
    questions = questions_map.get(test_type, KLIMOV_QUESTIONS)
    
    if step >= len(questions):
        await finish_test(message, state)
        return
        
    q = questions[step]
    
    if lang == "kz":
        text_header = f"**Сұрақ {step + 1} / {len(questions)}**"
    else:
        text_header = f"**Вопрос {step + 1} / {len(questions)}**"
        
    if "question" in q:
        text_header += f"\n_{q['question']}_"
        
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"1️⃣ {q['a'][0]}", callback_data="ans_a")],
        [InlineKeyboardButton(text=f"2️⃣ {q['b'][0]}", callback_data="ans_b")]
    ])
    
    await message.answer(f"{text_header}\n\n1️⃣ {q['a'][0]}\n2️⃣ {q['b'][0]}", reply_markup=keyboard, parse_mode="Markdown")

@dp.callback_query(F.data.in_(["ans_a", "ans_b"]))
async def process_answer(callback: types.CallbackQuery, state: FSMContext):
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
    
    q = questions[step]
    selected_tuple = q["a"] if callback.data == "ans_a" else q["b"]
    category = selected_tuple[1]
    
    answers[category] = answers.get(category, 0) + 1
    
    await state.update_data(step=step + 1, answers=answers)
    await callback.answer()
    await send_question(callback.message, state)

async def finish_test(message: types.Message, state: FSMContext):
    data = await state.get_data()
    test_type = data.get("test_type", "klimov")
    answers = data.get("answers", {})
    lang = data.get("lang", "ru")
    
    if lang == "kz":
        await message.answer("⏳ **Жасанды интеллект нәтижеңізді талдауда... Күте тұрыңыз...**", parse_mode="Markdown")
        prompt = f"""
Ты профессиональный профориентолог и эксперт по психологическому тестированию.
Пользователь прошел профориентационный тест: {test_type.upper()}.
Набранные баллы и категория: {answers}.

Сформируй развернутый аналитический отчет СТРОГО НА КАЗАХСКОМ ЯЗЫКЕ:
1. Опиши ведущие склонности, психотип и сильные стороны пользователя.
2. Предложи 3-5 конкретных актуальных профессий с описанием необходимых Hard/Soft Skills.
3. Дай пошаговые рекомендации по выбору образования и построению карьеры.
"""
    else:
        await message.answer("⏳ **ИИ Groq анализирует ваши ответы... Пожалуйста, подождите...**", parse_mode="Markdown")
        prompt = f"""
Ты профессиональный профориентолог и эксперт по психологическому тестированию.
Пользователь прошел профориентационный тест: {test_type.upper()}.
Набранные баллы и категория: {answers}.

Сформируй развернутый аналитический отчет СТРОГО НА РУССКОМ ЯЗЫКЕ:
1. Опиши ведущие склонности, психотип и сильные стороны пользователя.
2. Предложи 3-5 конкретных актуальных профессий с описанием необходимых Hard/Soft Skills.
3. Дай пошаговые рекомендации по выбору образования и построению карьеры.
"""

    result_text = call_groq_api(prompt)
    
    await message.answer(result_text, reply_markup=get_main_keyboard(lang))
    await state.clear()
    await state.update_data(lang=lang)

# ----------------------------------------------------------------------
# 5. ЗАПУСК БОТА
# ----------------------------------------------------------------------
async def main():
    logging.basicConfig(level=logging.INFO)
    threading.Thread(target=run_health_check_server, daemon=True).start()
    print("🚀 Бот профориентации запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
