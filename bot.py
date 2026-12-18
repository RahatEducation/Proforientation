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

from questions import KLIMOV_QUESTIONS, HOLLAND_QUESTIONS, YOVAYSHA_QUESTIONS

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
class TestState(StatesGroup):
    test_type = State()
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
        "max_tokens": 1000
    }
    try:
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=30)
        if res.status_code != 200:
            logging.error(f"Groq API Error {res.status_code}: {res.text}")
            return f"⚠️ Ошибка Groq API ({res.status_code}): {res.text[:150]}"
        return res.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logging.error(f"Groq Request Exception: {e}")
        return f"⚠️ Ошибка подключения к Groq: {e}"

# ----------------------------------------------------------------------
# 4. МЕНЮ И ОБРАБОТЧИКИ
# ----------------------------------------------------------------------
def get_main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📌 Тест 1: Предмет труда (Климов)", callback_data="start_klimov")],
        [InlineKeyboardButton(text="🎯 Тест 2: Тип личности (Холланд RIASEC)", callback_data="start_holland")],
        [InlineKeyboardButton(text="📊 Тест 3: Склонности (Йовайши)", callback_data="start_yovaysha")]
    ])

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    welcome_text = (
        "👋 **Сәлеметсіз бе! / Здравствуйте!**\n\n"
        "Я ваш интерактивный профориентационный консультант.\n"
        "Выберите тест из списка ниже, чтобы определить свои профессиональные склонности:"
    )
    await message.answer(welcome_text, reply_markup=get_main_keyboard(), parse_mode="Markdown")

@dp.callback_query(F.data.startswith("start_"))
async def start_selected_test(callback: types.CallbackQuery, state: FSMContext):
    test_type = callback.data.replace("start_", "")
    await state.update_data(test_type=test_type, step=0, answers={})
    await callback.answer()
    await send_question(callback.message, state)

async def send_question(message: types.Message, state: FSMContext):
    data = await state.get_data()
    test_type = data["test_type"]
    step = data["step"]
    
    questions = (
        KLIMOV_QUESTIONS if test_type == "klimov" else
        HOLLAND_QUESTIONS if test_type == "holland" else
        YOVAYSHA_QUESTIONS
    )
    
    if step >= len(questions):
        await finish_test(message, state)
        return
        
    q = questions[step]
    text_header = f"**Сұрақ / Вопрос {step + 1} / {len(questions)}**"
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
    test_type = data["test_type"]
    step = data["step"]
    answers = data.get("answers", {})
    
    questions = (
        KLIMOV_QUESTIONS if test_type == "klimov" else
        HOLLAND_QUESTIONS if test_type == "holland" else
        YOVAYSHA_QUESTIONS
    )
    
    q = questions[step]
    choice = q["a"][1] if callback.data == "ans_a" else q["b"][1]
    answers[choice] = answers.get(choice, 0) + 1
    
    await state.update_data(step=step + 1, answers=answers)
    await callback.answer()
    await send_question(callback.message, state)

async def finish_test(message: types.Message, state: FSMContext):
    data = await state.get_data()
    test_type = data["test_type"]
    answers = data.get("answers", {})
    
    await message.answer("⏳ **Анализирую ваши ответы через ИИ Groq... Пожалуйста, подождите...**", parse_mode="Markdown")
    
    prompt = f"""
Ты профессиональный профориентолог и карьерный консультант.
Пользователь прошел тест профориентации: {test_type.upper()}.
Набранные баллы по шкалам: {answers}.

Сформируй развернутый отчет двуязычно (на казахском и русском языках):
1. Опиши ведущие склонности и психотип пользователя на основе баллов.
2. Предложи 3-5 конкретных актуальных профессий с описанием требований к навыкам.
3. Дай пошаговые рекомендации по выбору образования и развитию.
"""
    result_text = call_groq_api(prompt)
    
    await message.answer(result_text, reply_markup=get_main_keyboard())
    await state.clear()

# ----------------------------------------------------------------------
# 5. ЗАПУСК БОТА
# ----------------------------------------------------------------------
async def main():
    logging.basicConfig(level=logging.INFO)
    threading.Thread(target=run_health_check_server, daemon=True).start()
    print("🚀 Бот профориентации с поддержкой всех тестов запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
