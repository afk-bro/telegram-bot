"""AI backend implementations for Pine Script analysis."""

import json
import logging
import re
import subprocess
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)


class AiBackend(ABC):
    """Abstract interface for AI analysis backends."""

    @abstractmethod
    def generate(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Generate AI response for the given prompt.

        Args:
            prompt: The full prompt to send to the AI
            schema: JSON schema for expected output

        Returns:
            Parsed JSON response matching the schema

        Raises:
            RuntimeError: If AI generation fails
            ValueError: If response doesn't match schema
        """
        pass


def _extract_json_from_text(text: str) -> dict:
    """Extract JSON from text, handling code blocks."""
    # Try direct parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try extracting from markdown code block
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if match:
        return json.loads(match.group(1).strip())

    # Last resort: find JSON object in text
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        return json.loads(match.group(0))

    raise ValueError(f"Could not extract JSON from: {text[:200]}")


class ClaudeCliBackend(AiBackend):
    """Backend that uses Claude CLI for AI generation."""

    def __init__(self, model: str = "sonnet", timeout: int = 120):
        """Initialize CLI backend.

        Args:
            model: Model alias to use (sonnet, opus, haiku)
            timeout: Timeout in seconds for CLI calls
        """
        self.model = model
        self.timeout = timeout

    def generate(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Generate AI response using Claude CLI."""
        result = subprocess.run(
            [
                "claude",
                "-p",
                "--output-format",
                "json",
                "--tools",
                "",
                "--model",
                self.model,
            ],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=self.timeout,
        )

        if result.returncode != 0:
            raise RuntimeError(f"Claude CLI failed: {result.stderr}")

        # Parse CLI output
        cli_output = json.loads(result.stdout)
        if cli_output.get("is_error"):
            raise RuntimeError(f"Claude CLI error: {cli_output.get('result')}")

        # Extract JSON from result
        result_text = cli_output.get("result", "")
        return _extract_json_from_text(result_text)


class AnthropicApiBackend(AiBackend):
    """Backend that uses Anthropic API directly (for phase 2)."""

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
        max_tokens: int = 1000,
        temperature: float = 0.2,
    ):
        """Initialize API backend.

        Args:
            api_key: Anthropic API key
            model: Full model ID to use
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature
        """
        # Import here to make anthropic optional
        from anthropic import Anthropic

        self.client = Anthropic(api_key=api_key)
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    def generate(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Generate AI response using Anthropic API."""
        response = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            messages=[{"role": "user", "content": prompt}],
        )

        # Extract text from response
        text = "".join(
            block.text
            for block in response.content
            if getattr(block, "type", None) == "text"
        )

        return _extract_json_from_text(text)


def create_backend(backend_type: str, **kwargs) -> AiBackend:
    """Factory function to create the appropriate backend.

    Args:
        backend_type: "cli" or "api"
        **kwargs: Backend-specific configuration

    Returns:
        Configured AiBackend instance
    """
    if backend_type == "cli":
        return ClaudeCliBackend(
            model=kwargs.get("model", "sonnet"),
            timeout=kwargs.get("timeout", 120),
        )
    elif backend_type == "api":
        api_key = kwargs.get("api_key")
        if not api_key:
            raise ValueError("API backend requires api_key")
        return AnthropicApiBackend(
            api_key=api_key,
            model=kwargs.get("model", "claude-sonnet-4-20250514"),
            max_tokens=kwargs.get("max_tokens", 1000),
            temperature=kwargs.get("temperature", 0.2),
        )
    else:
        raise ValueError(f"Unknown backend type: {backend_type}")
