# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Development Commands

```bash
# Setup
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# Run the bot
python -m bot

# Configuration
cp .env.example .env  # Then edit with your settings
```

## Architecture

Telegram bot for browsing and searching Pine Script files. Uses async/await throughout.

**Storage Backend Pattern**: Abstract `ScriptStore` base class with two implementations:
- `LocalScriptStore` - reads from local filesystem
- `GitHubScriptStore` - fetches via GitHub REST API (Trees API for listing, Code Search API for search)

Selection via `STORE_TYPE` env var ("local" or "github"), instantiated in `create_store()`.

**Command Handlers** (`bot/app.py`): Each Telegram command (/list, /cat, /info, /search) has a dedicated async handler function. Handlers share a global `store` instance.

**Pine Script Parser** (`bot/parsing/pine.py`): Regex-based metadata extraction for version, kind (indicator/strategy/library), imports, and input parameters.

**Message Constraints**: Telegram limits messages to 4096 chars. Large outputs are truncated or split into multiple messages.

## Key Files

- `bot/__main__.py` - Entry point
- `bot/app.py` - Core bot logic, command handlers, store initialization
- `bot/store/base.py` - Abstract `ScriptStore` interface
- `bot/store/local.py` - Local filesystem implementation
- `bot/store/github.py` - GitHub API implementation
- `bot/parsing/pine.py` - Pine Script metadata parser
