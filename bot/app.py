import json
import logging
import os
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from .parsing import format_info, parse_pine
from .services import AiAnalyzer, format_trader_card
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


# Global instances
store: ScriptStore | None = None
ai_analyzer: AiAnalyzer | None = None


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command."""
    await update.message.reply_text(
        "Pine Script Bot\n\n"
        "Commands:\n"
        "  /list [pattern] - List scripts (default: *.pine)\n"
        "  /cat <path> - Show first 50 lines of a file\n"
        "  /catfull <path> - Show full file\n"
        "  /download <path> - Download script as file\n"
        "  /info <path> - Show script summary (AI-enhanced)\n"
        "  /search <query> - Search across all scripts"
    )


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /list command."""
    pattern = context.args[0] if context.args else "*.pine"

    try:
        files = await store.list_files(pattern)
        if not files:
            await update.message.reply_text(f"No files matching {pattern}")
            return

        lines = [f"📁 Files matching {pattern} ({len(files)}):"]
        for f in files:
            lines.append(f"  • {f.path}")

        await update.message.reply_text(truncate_message("\n".join(lines)))
    except Exception as e:
        logger.exception("Error in /list")
        await update.message.reply_text(f"❌ Error: {e}")


async def cmd_cat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /cat command - show first N lines."""
    if not context.args:
        await update.message.reply_text("Usage: /cat <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"❌ File not found: {path}")
            return

        lines = content.splitlines()
        total_lines = len(lines)
        preview_lines = lines[:DEFAULT_CAT_LINES]
        preview = "\n".join(preview_lines)

        header = f"📄 {path} (lines 1-{len(preview_lines)} of {total_lines}):\n\n"
        footer = ""
        if total_lines > DEFAULT_CAT_LINES:
            footer = f"\n\n... Use /catfull {path} to see all {total_lines} lines"

        # Send as plain text to avoid markdown escaping issues with Pine code
        await update.message.reply_text(
            truncate_message(header + preview + footer),
        )
    except Exception as e:
        logger.exception("Error in /cat")
        await update.message.reply_text(f"❌ Error: {e}")


async def cmd_catfull(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /catfull command - show full file (chunked if needed)."""
    if not context.args:
        await update.message.reply_text("Usage: /catfull <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"❌ File not found: {path}")
            return

        # Chunk large files - plain text to avoid markdown escaping issues
        chunk_size = MAX_MESSAGE_LEN - 50
        header = f"📄 {path}:\n\n"

        if len(content) + len(header) <= MAX_MESSAGE_LEN:
            await update.message.reply_text(header + content)
        else:
            # Send in chunks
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
        await update.message.reply_text(f"❌ Error: {e}")


async def cmd_download(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /download command - send file as document."""
    if not context.args:
        await update.message.reply_text("Usage: /download <path>")
        return

    path = context.args[0]
    try:
        content = await store.read_file(path)
        if content is None:
            await update.message.reply_text(f"File not found: {path}")
            return

        # Create file-like object for Telegram
        bio = BytesIO(content.encode("utf-8"))
        filename = Path(path).name
        bio.name = filename

        await update.message.reply_document(document=bio, filename=filename)
    except Exception as e:
        logger.exception("Error in /download")
        await update.message.reply_text(f"Error: {e}")


async def cmd_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /info command - show script summary with AI analysis."""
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

        # Try AI analysis if configured
        if ai_analyzer:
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
            # No AI configured, show basic info
            summary = format_info(info)
            await update.message.reply_text(f"Info for {path}:\n\n{summary}")
    except Exception as e:
        logger.exception("Error in /info")
        await update.message.reply_text(f"Error: {e}")


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /search command."""
    if not context.args:
        await update.message.reply_text("Usage: /search <query>")
        return

    query = " ".join(context.args)
    try:
        matches = await store.search(query)
        if not matches:
            await update.message.reply_text(f"No matches for {query}")
            return

        # Limit results to avoid spam
        max_results = 20
        display_matches = matches[:max_results]

        lines = [f"🔍 Results for {query} ({len(matches)} matches):"]
        for m in display_matches:
            # Truncate long lines
            content = m.line_content[:60] + "..." if len(m.line_content) > 60 else m.line_content
            lines.append(f"\n{m.file_path}:{m.line_number}")
            lines.append(f"  {content}")

        if len(matches) > max_results:
            lines.append(f"\n... and {len(matches) - max_results} more matches")

        await update.message.reply_text(truncate_message("\n".join(lines)))
    except Exception as e:
        logger.exception("Error in /search")
        await update.message.reply_text(f"❌ Error: {e}")


def main() -> None:
    """Start the bot."""
    global store, ai_analyzer

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN environment variable required")

    store = create_store()
    logger.info(f"Using store: {store.__class__.__name__}")

    # Initialize AI analyzer if API key or OAuth token is configured
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get(
        "ANTHROPIC_CODE_OAUTH_TOKEN"
    )
    if anthropic_key:
        cache_dir = os.getenv("AI_CACHE_DIR", ".cache/ai")
        ai_analyzer = AiAnalyzer(api_key=anthropic_key, cache_dir=cache_dir)
        logger.info("AI analysis enabled")
    else:
        logger.info("AI analysis disabled (no ANTHROPIC_API_KEY)")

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
