import subprocess
import threading
from datetime import datetime
from pathlib import Path 
import webbrowser
from reminder_checker import add_reminder, disable_reminder, list_reminders
from memory import clear_facts, get_facts, save_fact
import os
from slack_sdk import WebClient


def get_current_time() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def calculate(expression: str) -> str:
    allowed = set("0123456789+-*/(). %")
    if not set(expression) <= allowed:
        return "Error: only basic math characters are allowed."
    try:
        result = eval(expression, {"__builtins__": {}}, {})
        return str(result)
    except Exception as e:
        return f"Error: {e}"


def send_desktop_notification(title: str, message: str, delay_seconds: int = 0) -> str:
    def _send():
        try:
            subprocess.run(["notify-send", title, message], check=True)
            print(f"[notification delivered] {title} - {message}")
        except Exception as e:
            print(f"[notification error] {e}")

    if delay_seconds < 0:
        return "Error: delay_seconds cannot be negative."

    if delay_seconds > 0:
        timer = threading.Timer(delay_seconds, _send)
        timer.daemon = True
        timer.start()
        return f"Notification scheduled in {delay_seconds} seconds: {title} - {message}"

    try:
        subprocess.run(["notify-send", title, message], check=True)
        return f"Notification sent: {title} - {message}"
    except Exception as e:
        return f"Error sending notification: {e}"
    
def read_file(path: str) -> str:
    """Read a text/code file."""
    try:
        p = Path(path).expanduser().resolve()
        if not p.exists():
            return f"Error: file not found: {p}"
        if not p.is_file():
            return f"Error: not a file: {p}"

        size = p.stat().st_size
        if size > 200_000:  # 200 KB limit for safety
            return f"Error: file too large ({size} bytes). Limit is 200KB."

        content = p.read_text(encoding="utf-8", errors="replace")
        return content
    except Exception as e:
        return f"Error reading file: {e}"


def write_file(path: str, content: str) -> str:
    """Write content to a file. Overwrites if it exists."""
    try:
        p = Path(path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"File written: {p} ({len(content)} characters)"
    except Exception as e:
        return f"Error writing file: {e}"


def list_directory(path: str = ".") -> str:
    """List files and folders in a directory."""
    try:
        p = Path(path).expanduser().resolve()
        if not p.exists():
            return f"Error: path not found: {p}"
        if not p.is_dir():
            return f"Error: not a directory: {p}"

        items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        lines = []
        for item in items[:200]:
            kind = "DIR " if item.is_dir() else "FILE"
            lines.append(f"{kind}  {item.name}")

        if len(items) > 200:
            lines.append(f"... and {len(items) - 200} more items")

        return "\n".join(lines) if lines else "(empty directory)"
    except Exception as e:
        return f"Error listing directory: {e}"
    
def web_search(query: str, max_results: int = 5) -> str:
    """Search the web using DuckDuckGo."""
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            try:
                from duckduckgo_search import DDGS
            except ImportError:
                return "Error: ddgs package not installed. Run: pip install ddgs"

        results = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append(r)

        if not results:
            return "No results found."

        lines = []
        for i, r in enumerate(results, 1):
            title = r.get("title", "No title")
            href = r.get("href", "No link")
            body = r.get("body", "")
            lines.append(f"{i}. {title}\n   URL: {href}\n   {body}")

        return "\n\n".join(lines)
    except Exception as e:
        return f"Error searching web: {e}"
    
def open_url(url: str) -> str:
    """Open a URL in the default web browser."""
    try:
        if not url.startswith(("http://", "https://")):
            return "Error: URL must start with http:// or https://"
        webbrowser.open(url)
        return f"Opened in browser: {url}"
    except Exception as e:
        return f"Error opening URL: {e}"
    
def fetch_webpage(url: str, raw_html: bool = False) -> str:
    """Fetch a webpage and return readable text or raw HTML."""
    try:
        import requests
        from bs4 import BeautifulSoup
    except ImportError:
        return "Error: missing packages. Run: pip install requests beautifulsoup4"

    try:
        if not url.startswith(("http://", "https://")):
            return "Error: URL must start with http:// or https://"

        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()

        # Limit raw response size to avoid blowing up context
        html = resp.text[:100000]

        if raw_html:
            return html[:20000]

        soup = BeautifulSoup(html, "html.parser")

        # Remove noisy tags
        for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
            tag.decompose()

        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()

        text = soup.get_text(separator="\n", strip=True)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        clean_text = "\n".join(lines)

        result = f"Title: {title}\nURL: {url}\n\n{clean_text}" if title else f"URL: {url}\n\n{clean_text}"
        return result[:20000]

    except Exception as e:
        return f"Error fetching webpage: {e}"


def _get_slack_client():
    token = os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        raise ValueError("SLACK_BOT_TOKEN environment variable is not set.")
    return WebClient(token=token)


def list_slack_channels() -> str:
    try:
        client = _get_slack_client()
        resp = client.conversations_list(types="public_channel,private_channel")
        channels = resp.get("channels", [])
        if not channels:
            return "No channels found."
        return "\n".join(f"- {c.get('name')} (ID: {c.get('id')})" for c in channels)
    except Exception as e:
        return f"Error listing Slack channels: {e}"


def get_slack_messages(channel_id: str, limit: int = 10) -> str:
    try:
        client = _get_slack_client()
        resp = client.conversations_history(channel=channel_id, limit=limit)
        messages = resp.get("messages", [])
        if not messages:
            return "No messages found."
        lines = []
        for m in reversed(messages):
            user = m.get("user", "unknown")
            text = m.get("text", "")
            ts = m.get("ts", "")
            lines.append(f"[{ts}] {user}: {text}")
        return "\n".join(lines)
    except Exception as e:
        return f"Error getting Slack messages: {e}"


def send_slack_message(channel_id: str, text: str) -> str:
    try:
        client = _get_slack_client()
        resp = client.chat_postMessage(channel=channel_id, text=text)
        return f"Message sent to {channel_id} (ts: {resp.get('ts')})"
    except Exception as e:
        return f"Error sending Slack message: {e}"
    
def run_shell_command(command: str, timeout: int = 30) -> str:
    """Run a shell command and return its output."""
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = ""
        if result.stdout:
            output += result.stdout
        if result.stderr:
            output += ("\n[stderr]\n" + result.stderr) if output else f"[stderr]\n{result.stderr}"

        output = output.strip() or "(no output)"
        if len(output) > 10000:
            output = output[:10000] + "\n... (truncated)"
        return f"Exit code: {result.returncode}\n{output}"
    except subprocess.TimeoutExpired:
        return f"Error: command timed out after {timeout} seconds."
    except Exception as e:
        return f"Error running command: {e}"

tool_functions = {
    "get_current_time": get_current_time,
    "calculate": calculate,
    "send_desktop_notification": send_desktop_notification,
    "add_reminder": add_reminder,
    "list_reminders": list_reminders,
    "disable_reminder": disable_reminder,
    "read_file": read_file,
    "write_file": write_file,
    "list_directory": list_directory,
    "web_search": web_search,
    "open_url": open_url,
    "fetch_webpage": fetch_webpage,
    "list_slack_channels": list_slack_channels,
    "get_slack_messages": get_slack_messages,
    "send_slack_message": send_slack_message,
    "run_shell_command": run_shell_command,
    "save_fact": save_fact,
    "get_facts": get_facts,
    "clear_facts": clear_facts,
}

tools = [
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current local date and time.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Calculate a math expression like '25 * 4 + 10'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "Math expression to evaluate",
                    }
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_desktop_notification",
            "description": "Send a desktop notification now or after a delay.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "message": {"type": "string"},
                    "delay_seconds": {"type": "integer", "default": 0},
                },
                "required": ["title", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_reminder",
            "description": "Create a reminder. repeat_type: once, hourly, or daily.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "message": {"type": "string"},
                    "remind_at": {
                        "type": "string",
                        "description": "YYYY-MM-DD HH:MM:SS local time",
                    },
                    "delay_seconds": {"type": "integer"},
                    "repeat_type": {
                        "type": "string",
                        "enum": ["once", "hourly", "daily"],
                    },
                },
                "required": ["title", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "List recent reminders.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "disable_reminder",
            "description": "Disable a reminder by ID.",
            "parameters": {
                "type": "object",
                "properties": {"reminder_id": {"type": "integer"}},
                "required": ["reminder_id"],
            },
        },
    },
     {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a text or code file by path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to read",
                    }
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write content to a file by path. Creates parent directories if needed. Overwrites existing files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to write",
                    },
                    "content": {
                        "type": "string",
                        "description": "Text content to write",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "List files and folders in a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory path. Defaults to current directory.",
                        "default": ".",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web for current information using DuckDuckGo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of results to return (default 5)",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "open_url",
        "description": "Open a URL in the default web browser.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to open (must start with http:// or https://)",
                }
            },
            "required": ["url"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "fetch_webpage",
        "description": "Fetch a webpage and extract readable content. Set raw_html=true to get raw HTML instead.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The webpage URL (http/https)",
                },
                "raw_html": {
                    "type": "boolean",
                    "description": "Return raw HTML if true; otherwise return extracted readable text.",
                    "default": False,
                },
            },
            "required": ["url"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "list_slack_channels",
        "description": "List Slack channels the bot can access.",
        "parameters": {"type": "object", "properties": {}, "required": []},
       },
    },
    {
    "type": "function",
    "function": {
        "name": "get_slack_messages",
        "description": "Get recent messages from a Slack channel.",
        "parameters": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string", "description": "Slack channel ID"},
                "limit": {"type": "integer", "description": "Number of messages (default 10)", "default": 10},
            },
            "required": ["channel_id"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "send_slack_message",
        "description": "Send a message to a Slack channel.",
        "parameters": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string", "description": "Slack channel ID"},
                "text": {"type": "string", "description": "Message text to send"},
            },
            "required": ["channel_id", "text"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "run_shell_command",
        "description": "Run a Linux shell command. Use with caution. Prefer safe read-only commands unless the user clearly requests a change.",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The shell command to execute",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Timeout in seconds (default 30)",
                    "default": 30,
                },
            },
            "required": ["command"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "save_fact",
        "description": "Save an important fact or user preference for long-term memory.",
        "parameters": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Short fact key, e.g. 'user_name'"},
                "value": {"type": "string", "description": "Fact value"},
            },
            "required": ["key", "value"],
            },
        },
    },
    {
    "type": "function",
    "function": {
        "name": "get_facts",
        "description": "Get all saved long-term facts/preferences.",
        "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
    "type": "function",
    "function": {
        "name": "clear_facts",
        "description": "Clear all saved long-term facts/preferences.",
        "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]