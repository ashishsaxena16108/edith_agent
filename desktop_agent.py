import json
import os
import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime
from dotenv import load_dotenv
from tkinter import scrolledtext
from openai import OpenAI
from reminder_checker import start_reminder_checker
from tools import tool_functions, tools
import tkinter.messagebox as messagebox
from memory import load_chat_history, save_chat_history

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

MODEL = "openai/gpt-4o-mini"  # Change to any OpenRouter tool-calling model

ui_queue: queue.Queue[tuple[str, str]] = queue.Queue()

SYSTEM_PROMPT = (
    "You are a helpful personal assistant. Use tools when useful. "
    "For specific-time or recurring reminders, use get_current_time first if needed. "
    "remind_at must be YYYY-MM-DD HH:MM:SS local time. "
    "If the user shares important preferences or facts, save them with save_fact."
)

system_message = {"role": "system", "content": SYSTEM_PROMPT}
messages = load_chat_history(system_message)

confirm_event = threading.Event()
confirm_result = {"allow": False}
RISKY_TOOLS = {"run_shell_command", "write_file"}

# --- Agent logic ---
def process_user_message(user_input: str):
    global messages
    try:
        messages.append({"role": "user", "content": user_input})

        # Keep runtime history bounded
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
                ui_queue.put(("agent", msg.content or ""))
                break

            for call in msg.tool_calls:
               name = call.function.name
               args = json.loads(call.function.arguments or "{}")
               print(f"[tool call] {name}({args})")
           
               # Confirmation for risky tools
               if name in RISKY_TOOLS:
                   ui_queue.put(("confirm", f"Allow this tool?\n\n{name}({json.dumps(args, indent=2)})"))
                   confirm_event.clear()
                   confirm_event.wait()  # wait for UI response
                   if not confirm_result["allow"]:
                       result = "User denied this action."
                       print(f"[tool denied] {name}")
                       messages.append({
                           "role": "tool",
                           "tool_call_id": call.id,
                           "content": result,
                       })
                       continue
           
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
    except Exception as e:
        ui_queue.put(("error", str(e)))
    finally:
        save_chat_history(messages)
        ui_queue.put(("status", "ready"))


# --- UI ---
root = tk.Tk()
root.title("Simple Agent")
root.geometry("750x550")

chat = scrolledtext.ScrolledText(root, wrap=tk.WORD, state="disabled", font=("Arial", 11))
chat.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

bottom = tk.Frame(root)
bottom.pack(padx=10, pady=(0, 10), fill=tk.X)

entry = tk.Entry(bottom, font=("Arial", 11))
entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

send_btn = tk.Button(bottom, text="Send", width=10)
send_btn.pack(side=tk.LEFT, padx=(8, 0))


def append_chat(prefix: str, text: str):
    chat.config(state="normal")
    chat.insert(tk.END, f"{prefix}{text}\n\n")
    chat.see(tk.END)
    chat.config(state="disabled")


def set_busy(busy: bool):
    send_btn.config(state="disabled" if busy else "normal")
    entry.config(state="disabled" if busy else "normal")
    if not busy:
        entry.focus_set()


def send_message(event=None):
    text = entry.get().strip()
    if not text:
        return
    entry.delete(0, tk.END)
    append_chat("You: ", text)
    set_busy(True)
    threading.Thread(target=process_user_message, args=(text,), daemon=True).start()


def poll_queue():
    try:
        while True:
            kind, text = ui_queue.get_nowait()
            if kind == "agent":
                append_chat("Agent: ", text)
            elif kind == "error":
                append_chat("[error] ", text)
            elif kind == "status" and text == "ready":
                set_busy(False)
            elif kind == "confirm":
                confirm_result["allow"] = messagebox.askyesno("Confirm tool action", text)
                confirm_event.set()
    except queue.Empty:
        pass
    root.after(100, poll_queue)


send_btn.config(command=send_message)
entry.bind("<Return>", send_message)

append_chat("System: ", "Agent ready. Type a message and press Enter.")
start_reminder_checker()
poll_queue()
entry.focus_set()
root.mainloop()