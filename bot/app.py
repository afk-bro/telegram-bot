import json
import logging
import os
import shutil
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from .parsing import format_info, parse_pine
from .services import AiAnalyzer, create_backend, format_trader_card
from .store import GitHubScriptStore, LocalScriptStore, ScriptStore

# Load .env file if present
load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=os.getenv("LOG_LEVEL", "INFO"),
)
logger = logging.getLogger(__name__)

# Telegram message limit
MAX_MESSAGE_LEN = 4096
DEFAULT_CAT_LINES = 50

# Global instances
store: ScriptStore | None = None
ai_analyzer: AiAnalyzer | None = None
allowed_user_ids: set[int] | None = None  # None = allow all


def create_store() -> ScriptStore:
    """Create the appropriate ScriptStore based on environment."""
    store_type = os.getenv("STORE_TYPE", "local").lower()

    if store_type == "github":
        owner = os.environ["GITHUB_OWNER"]
        repo = os.environ["GITHUB_REPO"]
        ref = os.getenv("GITHUB_REF", "main")
        root_path = os.getenv("GITHUB_ROOT_PATH", "")
        token = os.getenv("GITHUB_TOKEN")
        return GitHubScriptStore(
            owner=owner, repo=repo, ref=ref, root_path=root_path, token=token
        )
    else:
        local_path = os.environ["LOCAL_SCRIPTS_PATH"]
        return LocalScriptStore(local_path)


def truncate_message(text: str, max_len: int = MAX_MESSAGE_LEN) -> str:
    """Truncate text to fit Telegram's message limit."""
    if len(text) <= max_len:
        return text
    return text[: max_len - 20] + "\n\n... (truncated)"


def is_user_allowed(user_id: int) -> bool:
    """Check if user is allowed to use the bot."""
    if allowed_user_ids is None:
        return True  # No allowlist = allow all
    return user_id in allowed_user_ids


def is_ai_allowed(user_id: int) -> bool:
    """Check if user is allowed to use AI features."""
    # For now, same as general access. Can be extended for tiered access.
    return is_user_allowed(user_id)


async def check_access(update: Update) -> bool:
    """Check if user has access. Sends denial message if not."""
    user_id = update.effective_user.id
    if not is_user_allowed(user_id):
        logger.warning(f"Access denied for user {user_id}")
        await update.message.reply_text("Access denied. Contact admin for access.")
        return False
    return True


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command."""
    if not await check_access(update):
        return

    ai_status = "(AI-enhanced)" if ai_analyzer else "(basic)"
    await update.message.reply_text(
        "Pine Script Bot\n\n"
        "Commands:\n"
        "  /list [pattern] - List scripts (default: *.pine)\n"
        "  /cat <path> - Show first 50 lines of a file\n"
        "  /catfull <path> - Show full file\n"
        "  /download <path> - Download script as file\n"
        f"  /info <path> - Show script summary {ai_status}\n"
        "  /search <query> - Search across all scripts"
    )


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /list command."""
    if not await check_access(update):
        return

    pattern = context.args[0] if context.args else "*.pine"

    try:
        files = await store.list_files(pattern)
        if not files:
            await update.message.reply_text(f"No files matching {pattern}")
            return

        lines = [f"Files matching {pattern} ({len(files)}):"]
        for f in files:
            lines.append(f"  {f.path}")

        await update.message.reply_text(truncate_message("\n".join(lines)))
    except Exception as e:
        logger.exception("Error in /list")
        await update.message.reply_text(f"Error: {e}")


async def cmd_cat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /cat command - show first N lines."""
    if not await check_access(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /cat <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"File not found: {path}")
            return

        lines = content.splitlines()
        total_lines = len(lines)
        preview_lines = lines[:DEFAULT_CAT_LINES]
        preview = "\n".join(preview_lines)

        header = f"{path} (lines 1-{len(preview_lines)} of {total_lines}):\n\n"
        footer = ""
        if total_lines > DEFAULT_CAT_LINES:
            footer = f"\n\n... Use /catfull {path} to see all {total_lines} lines"

        await update.message.reply_text(truncate_message(header + preview + footer))
    except Exception as e:
        logger.exception("Error in /cat")
        await update.message.reply_text(f"Error: {e}")


async def cmd_catfull(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /catfull command - show full file (chunked if needed)."""
    if not await check_access(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /catfull <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"File not found: {path}")
            return

        chunk_size = MAX_MESSAGE_LEN - 50
        header = f"{path}:\n\n"

        if len(content) + len(header) <= MAX_MESSAGE_LEN:
            await update.message.reply_text(header + content)
        else:
            chunks = [
                content[i : i + chunk_size]
                for i in range(0, len(content), chunk_size)
            ]
            await update.message.reply_text(
                f"{header}(Sending in {len(chunks)} parts...)"
            )
            for i, chunk in enumerate(chunks, 1):
                await update.message.reply_text(f"{chunk}\n\n[Part {i}/{len(chunks)}]")
    except Exception as e:
        logger.exception("Error in /catfull")
        await update.message.reply_text(f"Error: {e}")


async def cmd_download(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /download command - send file as document."""
    if not await check_access(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /download <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"File not found: {path}")
            return

        bio = BytesIO(content.encode("utf-8"))
        filename = Path(path).name
        bio.name = filename

        await update.message.reply_document(document=bio, filename=filename)
    except Exception as e:
        logger.exception("Error in /download")
        await update.message.reply_text(f"Error: {e}")


async def cmd_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /info command - show script summary with AI analysis."""
    if not await check_access(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /info <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"File not found: {path}")
            return

        # Always get deterministic info
        info = parse_pine(content)

        # Try AI analysis if configured and user is allowed
        if ai_analyzer and is_ai_allowed(update.effective_user.id):
            try:
                # Check for .meta.json alongside the script
                meta = None
                meta_path = path.rsplit(".", 1)[0] + ".meta.json"
                meta_content = await store.read_file(meta_path)
                if meta_content:
                    meta = json.loads(meta_content)

                analysis = await ai_analyzer.analyze(path, content, info, meta)
                trader_card = format_trader_card(analysis)
                await update.message.reply_text(trader_card)
            except Exception as e:
                logger.exception("AI analysis failed, falling back to basic info")
                summary = format_info(info)
                await update.message.reply_text(
                    f"Info for {path}:\n\n{summary}\n\n"
                    "(AI summary unavailable - temporary error)"
                )
        else:
            summary = format_info(info)
            await update.message.reply_text(f"Info for {path}:\n\n{summary}")
    except Exception as e:
        logger.exception("Error in /info")
        await update.message.reply_text(f"Error: {e}")


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /search command."""
    if not await check_access(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: /search <query>")
        return

    query = " ".join(context.args)
    try:
        matches = await store.search(query)
        if not matches:
            await update.message.reply_text(f"No matches for {query}")
            return

        max_results = 20
        display_matches = matches[:max_results]

        lines = [f"Results for {query} ({len(matches)} matches):"]
        for m in display_matches:
            content = m.line_content[:60] + "..." if len(m.line_content) > 60 else m.line_content
            lines.append(f"\n{m.file_path}:{m.line_number}")
            lines.append(f"  {content}")

        if len(matches) > max_results:
            lines.append(f"\n... and {len(matches) - max_results} more matches")

        await update.message.reply_text(truncate_message("\n".join(lines)))
    except Exception as e:
        logger.exception("Error in /search")
        await update.message.reply_text(f"Error: {e}")


def main() -> None:
    """Start the bot."""
    global store, ai_analyzer, allowed_user_ids

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN environment variable required")

    # Parse allowed user IDs
    allowed_ids_str = os.getenv("ALLOWED_USER_IDS", "").strip()
    if allowed_ids_str:
        allowed_user_ids = {int(uid.strip()) for uid in allowed_ids_str.split(",") if uid.strip()}
        logger.info(f"User allowlist enabled: {len(allowed_user_ids)} users")
    else:
        allowed_user_ids = None
        logger.info("User allowlist disabled (all users allowed)")

    store = create_store()
    logger.info(f"Using store: {store.__class__.__name__}")

    # Initialize AI analyzer based on config
    ai_enabled = os.getenv("AI_ENABLED", "true").lower() == "true"
    ai_backend_type = os.getenv("AI_BACKEND", "cli").lower()

    if ai_enabled:
        try:
            if ai_backend_type == "cli":
                if not shutil.which("claude"):
                    logger.warning("AI_BACKEND=cli but claude CLI not found, disabling AI")
                    ai_analyzer = None
                else:
                    backend = create_backend("cli", model=os.getenv("AI_MODEL", "sonnet"))
                    cache_dir = os.getenv("AI_CACHE_DIR", ".cache/ai")
                    ai_analyzer = AiAnalyzer(backend=backend, cache_dir=cache_dir)
                    logger.info("AI analysis enabled (backend: cli)")
            elif ai_backend_type == "api":
                api_key = os.environ.get("ANTHROPIC_API_KEY")
                if not api_key:
                    logger.warning("AI_BACKEND=api but no ANTHROPIC_API_KEY, disabling AI")
                    ai_analyzer = None
                else:
                    backend = create_backend(
                        "api",
                        api_key=api_key,
                        model=os.getenv("AI_MODEL", "claude-sonnet-4-20250514"),
                    )
                    cache_dir = os.getenv("AI_CACHE_DIR", ".cache/ai")
                    ai_analyzer = AiAnalyzer(backend=backend, cache_dir=cache_dir)
                    logger.info("AI analysis enabled (backend: api)")
            else:
                logger.warning(f"Unknown AI_BACKEND={ai_backend_type}, disabling AI")
                ai_analyzer = None
        except Exception as e:
            logger.exception(f"Failed to initialize AI backend: {e}")
            ai_analyzer = None
    else:
        logger.info("AI analysis disabled (AI_ENABLED=false)")
        ai_analyzer = None

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("list", cmd_list))
    app.add_handler(CommandHandler("cat", cmd_cat))
    app.add_handler(CommandHandler("catfull", cmd_catfull))
    app.add_handler(CommandHandler("download", cmd_download))
    app.add_handler(CommandHandler("info", cmd_info))
    app.add_handler(CommandHandler("search", cmd_search))

    logger.info("Bot starting...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
