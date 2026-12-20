import json
import os

import telebot
from dotenv import load_dotenv
from openai import OpenAI

from tools import tool_functions, tools
from memory import load_chat_history, save_chat_history
from reminder_checker import start_reminder_checker

load_dotenv()

TELEGRAM_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
OPENROUTER_API_KEY = (os.getenv("OPENROUTER_API_KEY") or "").strip()

if not TELEGRAM_TOKEN:
    raise SystemExit(
        "TELEGRAM_BOT_TOKEN is not set. Add it to .env or export it in your shell."
    )
if not OPENROUTER_API_KEY:
    raise SystemExit(
        "OPENROUTER_API_KEY is not set. Add it to .env or export it in your shell."
    )

bot = telebot.TeleBot(TELEGRAM_TOKEN)
client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=OPENROUTER_API_KEY)

MODEL = "openai/gpt-4o-mini"
RISKY_TOOLS = {"run_shell_command", "write_file"}  # blocked from Telegram for safety

SYSTEM_PROMPT = (
    "You are a helpful personal assistant on Telegram. Use tools when useful. "
    "For specific-time or recurring reminders, use get_current_time first if needed. "
    "remind_at must be YYYY-MM-DD HH:MM:SS local time. "
    "If the user shares important preferences or facts, save them with save_fact."
)

system_message = {"role": "system", "content": SYSTEM_PROMPT}
messages = load_chat_history(system_message)


def send_long_message(chat_id, text):
    """Telegram messages have a 4096 char limit."""
    text = text or "(no response)"
    for i in range(0, len(text), 4096):
        bot.send_message(chat_id, text[i:i + 4096])


def process_message(user_text: str) -> str:
    global messages

    messages.append({"role": "user", "content": user_text})
    if len(messages) > 41:
        messages = [messages[0]] + messages[-40:]

    while True:
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=tools,
        )

        msg = response.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))

        if len(messages) > 41:
            messages = [messages[0]] + messages[-40:]

        if not msg.tool_calls:
            save_chat_history(messages)
            return msg.content or "(no response)"

        for call in msg.tool_calls:
            name = call.function.name
            args = json.loads(call.function.arguments or "{}")
            print(f"[tool call] {name}({args})")

            if name in RISKY_TOOLS:
                result = f"Blocked from Telegram for safety: {name}. Use desktop/CLI agent for this action."
                print(f"[tool blocked] {name}")
            else:
                fn = tool_functions.get(name)
                if fn is None:
                    result = f"Error: unknown tool '{name}'"
                else:
                    try:
                        result = fn(**args)
                    except Exception as e:
                        result = f"Error running tool '{name}': {e}"

            print(f"[tool result] {result}")
            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": str(result),
            })

            if len(messages) > 41:
                messages = [messages[0]] + messages[-40:]


@bot.message_handler(commands=["start"])
def handle_start(message):
    bot.send_message(message.chat.id, "Agent is ready. Send me a message.")


@bot.message_handler(commands=["new"])
def handle_new(message):
    global messages
    messages = [system_message.copy()]
    save_chat_history(messages)
    bot.send_message(message.chat.id, "Started a new session.")


@bot.message_handler(func=lambda message: True)
def handle_message(message):
    chat_id = message.chat.id
    user_text = (message.text or "").strip()
    if not user_text:
        return

    bot.send_chat_action(chat_id, "typing")
    try:
        reply = process_message(user_text)
        send_long_message(chat_id, reply)
    except Exception as e:
        bot.send_message(chat_id, f"Error: {e}")


if __name__ == "__main__":
    start_reminder_checker()
    print("Telegram bot running...")
    bot.infinity_polling()