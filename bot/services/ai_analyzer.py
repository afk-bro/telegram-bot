"""AI-powered Pine Script analysis using Claude CLI."""

import hashlib
import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from ..parsing import PineInfo

logger = logging.getLogger(__name__)

# Version string for cache invalidation - update when prompt/schema changes
PROMPT_VERSION = "ai_v1_trader_card_2026-01-14"


class AiAnalysis(BaseModel):
    """AI-generated analysis of a Pine Script (trader-focused)."""

    title: str
    script_type: Literal["indicator", "strategy", "library"]
    one_liner: str
    # Core
    entries: list[str]  # plain English bullets (empty if not strategy)
    exits: list[str]  # same
    how_it_works: list[str]  # high-level explanation
    key_settings: list[dict[str, Any]]  # {"name", "group", "default", "why_it_matters"}
    # Safety
    warnings: list[str]  # actionable warnings (repaint, MTF, etc.)
    tags: list[str]
    # Trust
    confidence_notes: list[str]  # e.g., "Timeframe not specified in code"


# System prompt for trader-safe, jargon-free output
SYSTEM_PROMPT = """You are helping a trader understand a Pine Script.
No developer jargon - write for traders.

CRITICAL RULES:
- Do not guess timeframes or markets. If not in code/meta, put "Not specified" in confidence_notes.
- If entries/exits cannot be detected, put empty list [] and add note to confidence_notes.
- Never recommend specific timeframes/markets unless meta.json provides them.
- Keep lists concise: max 8 items per list, max 6 key_settings.

Return ONLY valid JSON matching the schema. No extra text, no markdown, no code blocks."""


def _pine_info_to_dict(info: PineInfo) -> dict:
    """Convert PineInfo to a JSON-serializable dict."""
    return {
        "version": info.version,
        "kind": info.kind,
        "title": info.title,
        "shorttitle": info.shorttitle,
        "line_count": info.line_count,
        "imports": [{"module": i.module, "alias": i.alias} for i in info.imports],
        "inputs": [
            {"name": i.name, "type": i.input_type, "group": i.group}
            for i in info.inputs
        ],
    }


def _extract_json_from_result(result: str) -> dict:
    """Extract JSON from Claude CLI result, handling code blocks."""
    # Try direct parse first
    try:
        return json.loads(result)
    except json.JSONDecodeError:
        pass

    # Try extracting from markdown code block
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", result, re.DOTALL)
    if match:
        return json.loads(match.group(1).strip())

    # Last resort: find JSON object in text
    match = re.search(r"\{.*\}", result, re.DOTALL)
    if match:
        return json.loads(match.group(0))

    raise ValueError(f"Could not extract JSON from: {result[:200]}")


class AiAnalyzer:
    """Analyzes Pine Scripts using Claude CLI with caching."""

    def __init__(self, cache_dir: str | Path = ".cache/ai"):
        """Initialize the analyzer.

        Args:
            cache_dir: Directory for caching AI results
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # Compute prompt hash including schema for cache invalidation
        schema_str = json.dumps(AiAnalysis.model_json_schema(), sort_keys=True)
        self._prompt_hash = hashlib.sha256(
            (PROMPT_VERSION + schema_str).encode()
        ).hexdigest()[:12]

    def _get_cache_path(self, path: str, content: str) -> Path:
        """Get cache file path for a script.

        Format: .cache/ai/<relative_path>/<content_hash>.<prompt_hash>.ai.json
        """
        content_hash = hashlib.sha256(content.encode()).hexdigest()[:12]
        # Sanitize path for filesystem
        safe_path = path.replace("/", "_").replace("\\", "_")
        cache_subdir = self.cache_dir / safe_path
        cache_subdir.mkdir(parents=True, exist_ok=True)
        return cache_subdir / f"{content_hash}.{self._prompt_hash}.ai.json"

    def _load_cache(self, cache_path: Path) -> AiAnalysis | None:
        """Load cached analysis if valid."""
        if not cache_path.exists():
            return None
        try:
            with open(cache_path) as f:
                data = json.load(f)
            return AiAnalysis.model_validate(data)
        except (json.JSONDecodeError, ValidationError, OSError) as e:
            logger.warning(f"Cache invalid, will regenerate: {e}")
            cache_path.unlink(missing_ok=True)
            return None

    def _save_cache(self, cache_path: Path, analysis: AiAnalysis) -> None:
        """Save analysis to cache."""
        try:
            with open(cache_path, "w") as f:
                json.dump(analysis.model_dump(), f, indent=2)
        except OSError as e:
            logger.warning(f"Failed to save cache: {e}")

    def _call_claude_cli(
        self, content: str, pine_info: PineInfo, meta: dict | None = None
    ) -> AiAnalysis:
        """Call Claude CLI to analyze the script."""
        # Build user payload
        user_payload = {
            "pine_info": _pine_info_to_dict(pine_info),
            "code_snippet": content[:8000],  # Bounded to avoid token limits
            "required_schema": AiAnalysis.model_json_schema(),
        }
        if meta:
            user_payload["meta"] = meta

        prompt = f"{SYSTEM_PROMPT}\n\nAnalyze this Pine Script:\n{json.dumps(user_payload)}"

        # Call Claude CLI
        result = subprocess.run(
            [
                "claude",
                "-p",
                "--output-format",
                "json",
                "--tools",
                "",
                "--model",
                "sonnet",
            ],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=120,
        )

        if result.returncode != 0:
            raise RuntimeError(f"Claude CLI failed: {result.stderr}")

        # Parse CLI output
        cli_output = json.loads(result.stdout)
        if cli_output.get("is_error"):
            raise RuntimeError(f"Claude CLI error: {cli_output.get('result')}")

        # Extract and validate JSON from result
        result_text = cli_output.get("result", "")
        data = _extract_json_from_result(result_text)
        return AiAnalysis.model_validate(data)

    async def analyze(
        self, path: str, content: str, pine_info: PineInfo, meta: dict | None = None
    ) -> AiAnalysis:
        """Analyze a Pine Script and return structured analysis.

        Args:
            path: Relative path to the script (for cache organization)
            content: Script content
            pine_info: Deterministic extraction from parse_pine()
            meta: Optional metadata from .meta.json

        Returns:
            AiAnalysis with trader-focused summary
        """
        cache_path = self._get_cache_path(path, content)

        # Check cache first
        cached = self._load_cache(cache_path)
        if cached:
            logger.debug(f"Using cached analysis for {path}")
            return cached

        # Call Claude CLI
        logger.info(f"Generating AI analysis for {path}")
        analysis = self._call_claude_cli(content, pine_info, meta)

        # Save to cache
        self._save_cache(cache_path, analysis)

        return analysis


def format_trader_card(analysis: AiAnalysis) -> str:
    """Format AiAnalysis as a trader-friendly card.

    Args:
        analysis: AI-generated analysis

    Returns:
        Formatted string for Telegram
    """
    lines = []

    # Header
    type_label = analysis.script_type.capitalize()
    lines.append(f"{analysis.title} ({type_label})")
    lines.append("")
    lines.append(f"What it is: {analysis.one_liner}")

    # Entries (only for strategies with detected entries)
    if analysis.entries:
        lines.append("")
        lines.append("Entries")
        for entry in analysis.entries[:8]:
            lines.append(f"  {entry}")

    # Exits (only for strategies with detected exits)
    if analysis.exits:
        lines.append("")
        lines.append("Exits")
        for exit_item in analysis.exits[:8]:
            lines.append(f"  {exit_item}")

    # How it works
    if analysis.how_it_works:
        lines.append("")
        lines.append("How it works")
        for item in analysis.how_it_works[:8]:
            lines.append(f"  {item}")

    # Key settings
    if analysis.key_settings:
        lines.append("")
        lines.append("Key Settings")
        for setting in analysis.key_settings[:6]:
            name = setting.get("name", "?")
            group = setting.get("group", "")
            default = setting.get("default", "?")
            why = setting.get("why_it_matters", "")
            group_str = f" ({group})" if group else ""
            why_str = f" - {why}" if why else ""
            lines.append(f"  {name}{group_str} = {default}{why_str}")

    # Warnings
    if analysis.warnings:
        lines.append("")
        lines.append("Warnings")
        for warning in analysis.warnings[:8]:
            lines.append(f"  {warning}")

    # Tags
    if analysis.tags:
        lines.append("")
        lines.append(f"Tags: {' | '.join(analysis.tags[:8])}")

    # Confidence notes
    if analysis.confidence_notes:
        lines.append("")
        lines.append("Notes")
        for note in analysis.confidence_notes[:4]:
            lines.append(f"  {note}")

    # Disclaimer
    lines.append("")
    lines.append("AI-generated summary from script + extracted facts.")

    return "\n".join(lines)
