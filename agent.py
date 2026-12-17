import json
import os
import subprocess
import threading
from datetime import datetime
from dotenv import load_dotenv
from reminder_checker import start_reminder_checker
from tools import tool_functions, tools
from memory import load_chat_history, save_chat_history
from openai import OpenAI

load_dotenv()

# --- OpenRouter client ---
api_key = (os.getenv("OPENROUTER_API_KEY") or "").strip()
if not api_key:
    raise SystemExit(
        "OPENROUTER_API_KEY is not set. Add it to .env or export it in your shell."
    )

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=api_key,
)

# --- Agent loop ---
SYSTEM_PROMPT = (
    "You are a helpful personal assistant. Use tools when useful. "
    "For specific-time or recurring reminders, use get_current_time first if needed. "
    "remind_at must be YYYY-MM-DD HH:MM:SS local time. "
    "If the user shares important preferences or facts, save them with save_fact."
)

system_message = {"role": "system", "content": SYSTEM_PROMPT}
messages = load_chat_history(system_message)

start_reminder_checker()

RISKY_TOOLS = {"run_shell_command", "write_file"}

print("Simple OpenRouter agent ready. Type 'quit' to exit.")

while True:
    user_input = input("\nYou: ").strip()
    if user_input.lower() in {"quit", "exit"}:
        print("Goodbye!")
        break
    if not user_input:
        continue

    messages.append({"role": "user", "content": user_input})
    
    if len(messages) > 41:
            messages = [messages[0]] + messages[-40:]

    while True:
        response = client.chat.completions.create(
            model="openai/gpt-4o-mini",  # Change to any OpenRouter tool-calling model
            messages=messages,
            tools=tools,
        )

        msg = response.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))
        
        if len(messages) > 41:
                messages = [messages[0]] + messages[-40:]

        if not msg.tool_calls:
            print(f"Agent: {msg.content}")
            break

        for call in msg.tool_calls:
            name = call.function.name
            args = json.loads(call.function.arguments or "{}")

            print(f"  [tool call] {name}({args})")

            if name in RISKY_TOOLS:
                confirm = input(f"  [confirm] Run {name}? (y/n): ").strip().lower()
                if confirm != "y":
                    result = "User denied this action."
                    print(f"  [tool result] {result}")
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": str(result)})
                    continue
    
            fn = tool_functions.get(name)
            if fn is None:
                result = f"Error: unknown tool '{name}'"
            else:
                try:
                    result = fn(**args)
                except Exception as e:
                    result = f"Error running tool '{name}': {e}"

            print(f"  [tool result] {result}")

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result,
                }
            )
            
            if len(messages) > 41:
               messages = [messages[0]] + messages[-40:]
    save_chat_history(messages)        