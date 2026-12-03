import json
from typing import Any, Callable

from dotenv import load_dotenv
from openai import OpenAI

from .config import (
    MAX_MESSAGES,
    MAX_TOOL_CALLS_PER_TURN,
    MODEL,
    OPENAI_BASE_URL,
    OPENROUTER_API_KEY,
    SYSTEM_PROMPT,
)
from . import redis_store

load_dotenv()

client = OpenAI(base_url=OPENAI_BASE_URL, api_key=OPENROUTER_API_KEY or "missing-api-key")

# Web/API-safe tools only. Do not expose shell or arbitrary filesystem tools here.
API_TOOL_NAMES = {
    "get_current_time",
    "calculate",
    "add_reminder",
    "list_reminders",
    "disable_reminder",
    "web_search",
    "fetch_webpage",
}


def _load_all_tools() -> tuple[dict[str, Callable[..., Any]], list[dict[str, Any]]]:
    from tools import tool_functions, tools

    return tool_functions, tools


def _system_message(user_id: str) -> dict[str, str]:
    facts = redis_store.load_facts(user_id)
    facts_text = json.dumps(facts, ensure_ascii=False) if facts else "No facts saved."
    return {
        "role": "system",
        "content": (
            f"{SYSTEM_PROMPT}\n\n"
            f"User id: {user_id}\n"
            f"Saved facts for this user:\n{facts_text}"
        ),
    }


def _cap_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(messages) <= MAX_MESSAGES + 1:
        return messages
    return [messages[0]] + messages[-MAX_MESSAGES:]


def _get_user_tools(user_id: str) -> tuple[dict[str, Callable[..., Any]], list[dict[str, Any]]]:
    all_functions, all_tools = _load_all_tools()

    tool_functions = {
        name: fn for name, fn in all_functions.items() if name in API_TOOL_NAMES
    }

    def save_fact(key: str, value: str) -> str:
        facts = redis_store.load_facts(user_id)
        facts[str(key)] = str(value)
        redis_store.save_facts(user_id, facts)
        return f"Saved fact: {key} = {value}"

    def get_facts() -> str:
        facts = redis_store.load_facts(user_id)
        if not facts:
            return "No facts saved."
        return json.dumps(facts, ensure_ascii=False, indent=2)

    def clear_facts() -> str:
        redis_store.clear_facts(user_id)
        return "All saved facts cleared."

    from reminder_checker import (
        add_reminder as db_add_reminder,
        disable_reminder as db_disable_reminder,
        list_reminders as db_list_reminders,
    )

    def add_reminder(
        title: str,
        message: str,
        remind_at: str = "",
        delay_seconds: int = 0,
        repeat_type: str = "once",
    ) -> str:
        return db_add_reminder(
            title=title,
            message=message,
            remind_at=remind_at,
            delay_seconds=delay_seconds,
            repeat_type=repeat_type,
            user_id=user_id,
        )

    def list_reminders() -> str:
        return db_list_reminders(user_id=user_id)

    def disable_reminder(reminder_id: int) -> str:
        return db_disable_reminder(reminder_id=reminder_id, user_id=user_id)

    tool_functions["save_fact"] = save_fact
    tool_functions["get_facts"] = get_facts
    tool_functions["clear_facts"] = clear_facts
    tool_functions["add_reminder"] = add_reminder
    tool_functions["list_reminders"] = list_reminders
    tool_functions["disable_reminder"] = disable_reminder

    tools = [t for t in all_tools if t.get("function", {}).get("name") in API_TOOL_NAMES]

    def function_schema(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": parameters,
            },
        }

    tools.extend(
        [
            function_schema(
                "save_fact",
                "Save an important fact or user preference for this user's long-term memory.",
                {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "description": "Short fact key"},
                        "value": {"type": "string", "description": "Fact value"},
                    },
                    "required": ["key", "value"],
                },
            ),
            function_schema(
                "get_facts",
                "Get all saved facts/preferences for this user.",
                {"type": "object", "properties": {}, "required": []},
            ),
            function_schema(
                "clear_facts",
                "Clear all saved facts/preferences for this user.",
                {"type": "object", "properties": {}, "required": []},
            ),
        ]
    )

    return tool_functions, tools


def process_message(user_id: str, user_text: str) -> tuple[str, int]:
    messages = _cap_messages(redis_store.load_messages(user_id))
    if not messages or messages[0].get("role") != "system":
        messages.insert(0, _system_message(user_id))
    else:
        messages[0] = _system_message(user_id)

    messages.append({"role": "user", "content": user_text})
    messages = _cap_messages(messages)

    tool_functions, tools = _get_user_tools(user_id)
    tool_call_count = 0

    while True:
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=tools,
        )

        msg = response.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))
        messages = _cap_messages(messages)

        if not msg.tool_calls:
            redis_store.save_messages(user_id, messages)
            return msg.content or "(no response)", tool_call_count

        for call in msg.tool_calls:
            if tool_call_count >= MAX_TOOL_CALLS_PER_TURN:
                result = "Error: tool call limit reached for this turn."
            else:
                tool_call_count += 1
                name = call.function.name
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}

                print(f"[api tool call] user={user_id} {name}({args})")

                fn = tool_functions.get(name)
                if fn is None:
                    result = f"Error: tool '{name}' is not allowed for the API."
                else:
                    try:
                        result = fn(**args)
                    except Exception as exc:
                        result = f"Error running tool '{name}': {exc}"

            print(f"[api tool result] {result}")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": str(result),
                }
            )
            messages = _cap_messages(messages)
