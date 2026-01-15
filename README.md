# Pine Script Telegram Bot

Telegram bot for browsing and searching Pine Script files from local filesystem or GitHub.

## Commands

| Command | Description |
|---------|-------------|
| `/start` | Show help |
| `/list [pattern]` | List files (default: `*.pine`) |
| `/cat <path>` | Show first 50 lines |
| `/catfull <path>` | Show full file (chunked if large) |
| `/info <path>` | Parse and summarize script (version, type, imports, inputs) |
| `/search <query>` | Search across all `.pine` files |

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your settings
```

## Configuration

Edit `.env`:

```bash
# Required
TELEGRAM_BOT_TOKEN="your-bot-token"

# Store: "local" or "github"
STORE_TYPE="local"

# For local store
LOCAL_SCRIPTS_PATH="~/path/to/pine-scripts"

# For GitHub store
GITHUB_OWNER="your-username"
GITHUB_REPO="your-repo"
GITHUB_REF="main"
GITHUB_ROOT_PATH=""      # optional subdirectory
GITHUB_TOKEN=""          # recommended for private repos
```

## Run

```bash
source .venv/bin/activate
python -m bot
```

## Project Structure

```
bot/
├── app.py           # Bot entry point + commands
├── parsing/
│   └── pine.py      # Pine script parser
└── store/
    ├── base.py      # ScriptStore interface
    ├── local.py     # Local filesystem backend
    └── github.py    # GitHub API backend
```
