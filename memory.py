import json
from pathlib import Path

CHAT_MEMORY_FILE = Path("chat_memory.json")
FACTS_FILE = Path("memory_facts.json")


def load_chat_history(system_message: dict, max_messages: int = 40) -> list:
    """Load saved chat history, keeping the current system message."""
    if CHAT_MEMORY_FILE.exists():
        try:
            saved = json.loads(CHAT_MEMORY_FILE.read_text(encoding="utf-8"))
            history = [m for m in saved if m.get("role") != "system"]
            history = history[-max_messages:]
            return [system_message] + history
        except Exception as e:
            print(f"[memory load error] {e}")
    return [system_message]


def save_chat_history(messages: list) -> None:
    """Save chat history to disk."""
    try:
        CHAT_MEMORY_FILE.write_text(
            json.dumps(messages, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        print(f"[memory save error] {e}")


def save_fact(key: str, value: str) -> str:
    """Save a fact/preference for long-term memory."""
    try:
        facts = {}
        if FACTS_FILE.exists():
            facts = json.loads(FACTS_FILE.read_text(encoding="utf-8"))
        facts[key] = value
        FACTS_FILE.write_text(
            json.dumps(facts, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return f"Saved fact: {key} = {value}"
    except Exception as e:
        return f"Error saving fact: {e}"


def get_facts() -> str:
    """Return all saved facts."""
    try:
        if not FACTS_FILE.exists():
            return "No facts saved."
        facts = json.loads(FACTS_FILE.read_text(encoding="utf-8"))
        if not facts:
            return "No facts saved."
        return json.dumps(facts, ensure_ascii=False, indent=2)
    except Exception as e:
        return f"Error reading facts: {e}"


def clear_facts() -> str:
    """Clear all saved facts."""
    try:
        if FACTS_FILE.exists():
            FACTS_FILE.unlink()
        return "All saved facts cleared."
    except Exception as e:
        return f"Error clearing facts: {e}"