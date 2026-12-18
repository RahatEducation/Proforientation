import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
import os
import asyncio
import logging
import requests
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message
from questions import KLIMOV_QUESTIONS
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# Безопасное чтение ключей из переменных окружения
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "YOUR_GROQ_API_KEY_HERE")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL_NAME = "qwen/qwen3.8-27b"

def load_knowledge_base():
    kb_path = "knowledge_base_proforientation.txt"
    if os.path.exists(kb_path):
        with open(kb_path, "r", encoding="utf-8") as f:
            return f.read()[:3000]
    return ""

KB_TEXT = load_knowledge_base()

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

user_state = {}

def get_initial_scores():
    return {"ЧП": 0, "ЧТ": 0, "ЧЧ": 0, "ЧЗ": 0, "ЧХ": 0}

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    """Главное меню выбора тестов"""
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📌 Тест 1: Предмет труда (по Климову)", callback_data="test_klimov")],
        [InlineKeyboardButton(text="🎯 Тест 2: Тип личности (по Холланду RIASEC)", callback_data="test_holland")],
        [InlineKeyboardButton(text="📊 Тест 3: Склонности (по Йовайши)", callback_data="test_yovaysha")],
        [InlineKeyboardButton(text="🚀 Экспресс-консультация ИИ", callback_data="ai_consult")]
    ])
    
    welcome_text = (
        "👋 **Сәлеметсіз бе! / Здравствуйте!**\n\n"
        "Я ваш интерактивный профориентационный консультант.\n"
        "Выберите тест или нужный раздел в меню ниже:"
    )
    await message.answer(welcome_text, reply_markup=keyboard, parse_mode="Markdown")

@dp.message()
async def handle_message(message: Message):
    user_id = message.from_user.id
    raw_text = message.text.strip()

    if user_id not in user_state:
        user_state[user_id] = {"lang": "ru", "step": 0, "scores": get_initial_scores()}

    state = user_state[user_id]

    if state["step"] == 0:
        if "1" in raw_text or "қазақ" in raw_text.lower() or "баста" in raw_text.lower():
            state["lang"] = "kk"
        else:
            state["lang"] = "ru"
        state["step"] = 1
        await send_question(message, state)
        return

    clean_text = raw_text.lower().replace(")", "").replace(".", "").replace(":", "").strip()

    current_q_idx = state["step"] - 1
    if current_q_idx < len(KLIMOV_QUESTIONS):
        q_data = KLIMOV_QUESTIONS[current_q_idx]

        is_option_a = clean_text in ["a", "а", "1"] or clean_text.startswith("а") or clean_text.startswith("a")
        is_option_b = clean_text in ["b", "б", "2"] or clean_text.startswith("б") or clean_text.startswith("b")

        if is_option_a:
            chosen_type = q_data["options"]["A"]["type"]
            state["scores"][chosen_type] += 1
            state["step"] += 1
        elif is_option_b:
            chosen_type = q_data["options"]["B"]["type"]
            state["scores"][chosen_type] += 1
            state["step"] += 1
        else:
            await bot.send_chat_action(chat_id=message.chat.id, action="typing")
            ai_reply = answer_user_question(state["lang"], raw_text)
            await message.answer(ai_reply)
            await send_question(message, state)
            return

        if state["step"] - 1 < len(KLIMOV_QUESTIONS):
            await send_question(message, state)
        else:
            await message.answer("⏳ Рахмет! Нәтижелер талдануда..." if state["lang"] == "kk" else "⏳ Спасибо! Анализирую результаты...")
            await bot.send_chat_action(chat_id=message.chat.id, action="typing")
            
            report = generate_ai_report(state["lang"], state["scores"])
            await message.answer(report)

async def send_question(message: Message, state: dict):
    q_idx = state["step"] - 1
    q = KLIMOV_QUESTIONS[q_idx]
    lang = state["lang"]
    total = len(KLIMOV_QUESTIONS)

    q_text = f"**{q['id']}/{total}-сұрақ:** {q['kk']}\n\n" if lang == "kk" else f"**Вопрос №{q['id']}/{total}:** {q['ru']}\n\n"
    opt_a = f"1️⃣ {q['options']['A'][lang]}"
    opt_b = f"2️⃣ {q['options']['B'][lang]}"

    await message.answer(f"{q_text}{opt_a}\n{opt_b}")

def call_groq_api(prompt: str) -> str:
    """Вызов API Groq с подробным выводом ошибок"""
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

def answer_user_question(lang: str, user_text: str) -> str:
    prompt_lang = "казахском" if lang == "kk" else "русском"
    prompt = f"Ответь кратко (1-2 предложения) на {prompt_lang} языке на вопрос пользователя про профориентацию: '{user_text}'"
    return call_groq_api(prompt)

def generate_ai_report(lang: str, scores: dict) -> str:
    prompt_lang = "казахском" if lang == "kk" else "русском"
    
    prompt = f"""Ты — профессиональный ИИ-консультант по профориентации.
Сформируй понятный и структурированный заключительный отчет на {prompt_lang} языке для абитуриента на основе результатов теста Климова (ДДО).

БАЛЛЫ ПОЛЬЗОВАТЕЛЯ:
{scores}

БАЗА ЗНАНИЙ:
{KB_TEXT}

СТРУКТУРА ОТЧЕТА:
1. Ведущий тип еңбек заты (доминирующие типы) и его краткое описание.
2. Конкретные подходящие профессии из базы знаний.
3. Профессионально важные качества и навыки для развития (Hard/Soft Skills).
4. Рекомендуемые направления обучения.

Пиши лаконично, структурированно и на чисто литературном {prompt_lang} языке."""

    return call_groq_api(prompt)

class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

def run_health_check_server():
    port = int(os.getenv("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()

async def main():
    logging.basicConfig(level=logging.INFO)
    # Запуск фонового сервера для бесплатного тарифа Render
    threading.Thread(target=run_health_check_server, daemon=True).start()
    
    print("🚀 Бот профориентации запущен через Groq API!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
