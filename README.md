# Edith Agent

Edith is a Python personal assistant powered by OpenRouter and tool-calling
models. It supports a command-line chat, a Tkinter desktop window, and a
Telegram bot.

## Features

- Conversational assistant using OpenRouter
- Persistent short-term chat history and long-term facts
- One-time, hourly, and daily reminders
- Desktop notifications with `notify-send`
- File and directory operations
- Basic calculations
- Web search and webpage fetching
- Browser URL opening
- Slack channel and message tools
- Shell command execution with confirmation in the CLI and desktop interfaces
- Safety block for shell commands and file writes in Telegram

## Project Files

- `agent.py` — interactive command-line interface
- `desktop_agent.py` — Tkinter desktop interface
- `telegram_agent.py` — Telegram bot interface
- `tools.py` — OpenRouter tool definitions and implementations
- `memory.py` — chat history and saved-fact persistence
- `reminder_checker.py` — SQLite reminder storage and background checker

## Requirements

- Python 3.10 or newer
- An OpenRouter API key
- Optional: Telegram bot token for the Telegram interface
- Optional: Slack bot token for Slack tools
- Linux desktop dependencies for desktop notifications and the GUI

For Debian/Ubuntu, the desktop packages can be installed with:

```bash
sudo apt update
sudo apt install python3-tk libnotify-bin
```

## Installation

Clone the repository and create a virtual environment:

```bash
git clone https://github.com/ashishsaxena16108/edith_agent.git
cd edith_agent

python3 -m venv .venv
source .venv/bin/activate
pip install openai pyTelegramBotAPI slack-sdk requests beautifulsoup4 ddgs
```

## Configuration

Set the required environment variables in your shell.

```bash
export OPENROUTER_API_KEY="your-openrouter-api-key"
export TELEGRAM_BOT_TOKEN="your-telegram-bot-token"  # Telegram interface only
export SLACK_BOT_TOKEN="your-slack-bot-token"        # Slack tools only
```

The CLI and desktop interfaces require `OPENROUTER_API_KEY`. The Telegram
interface requires both `OPENROUTER_API_KEY` and `TELEGRAM_BOT_TOKEN`.

## Running

### Command line

```bash
python agent.py
```

Type `quit` or `exit` to stop the CLI.

### Desktop GUI

```bash
python desktop_agent.py
```

The desktop interface asks for confirmation before shell commands or file
writes.

### Telegram bot

```bash
python telegram_agent.py
```

The bot supports `/start` and `/new`. `/new` clears the active chat session.
Shell commands and file writes are blocked in Telegram for safety.

## Data and Storage

Runtime data is stored in the project directory:

- `chat_memory.json` — recent conversation history
- `memory_facts.json` — saved facts and preferences
- `reminders.db` — reminders and recurrence state

These files are ignored by Git. Reminder data is checked every 10 seconds by a
background thread started by each agent interface.

## Tool Safety

The CLI and desktop interface can ask the user before running `run_shell_command`
or `write_file`. Tool actions can still access local files and execute commands
through the process account, so run the agent only in a trusted environment.
