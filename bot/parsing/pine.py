import re
from dataclasses import dataclass, field


@dataclass
class PineImport:
    """An import statement."""

    module: str
    alias: str | None = None


@dataclass
class PineInput:
    """An input declaration."""

    name: str
    input_type: str  # e.g., "int", "float", "bool", "string", "source"
    line: str  # original line for reference
    default: str | None = None  # default value as string
    group: str | None = None


@dataclass
class PineInfo:
    """Parsed information about a Pine script."""

    version: int | None = None
    kind: str | None = None  # "indicator", "strategy", or "library"
    title: str | None = None
    shorttitle: str | None = None
    imports: list[PineImport] = field(default_factory=list)
    inputs: list[PineInput] = field(default_factory=list)
    line_count: int = 0


# Regex patterns
VERSION_PATTERN = re.compile(r"//@version=(\d+)")
INDICATOR_PATTERN = re.compile(
    r'indicator\s*\(\s*(?:title\s*=\s*)?["\']([^"\']+)["\']'
    r'(?:.*?shorttitle\s*=\s*["\']([^"\']+)["\'])?',
    re.DOTALL,
)
STRATEGY_PATTERN = re.compile(
    r'strategy\s*\(\s*(?:title\s*=\s*)?["\']([^"\']+)["\']'
    r'(?:.*?shorttitle\s*=\s*["\']([^"\']+)["\'])?',
    re.DOTALL,
)
LIBRARY_PATTERN = re.compile(
    r'library\s*\(\s*(?:title\s*=\s*)?["\']([^"\']+)["\']',
)
IMPORT_PATTERN = re.compile(
    r'import\s+([^\s]+)\s+as\s+(\w+)'
)
INPUT_PATTERN = re.compile(
    r'(\w+)\s*=\s*input\.(\w+)\s*\('
)
# Extract default value - first argument to input.*()
# Handles: input.int(20, ...), input.bool(false, ...), input.string("value", ...)
INPUT_DEFAULT_PATTERN = re.compile(
    r'input\.\w+\s*\(\s*'
    r'('
    r'"[^"]*"'  # double-quoted string
    r"|'[^']*'"  # single-quoted string
    r'|[\w.+-]+'  # number, bool, or identifier
    r')'
)
INPUT_GROUP_PATTERN = re.compile(
    r'group\s*=\s*["\']([^"\']+)["\']'
)
# Also handle group = VARIABLE (common pattern)
INPUT_GROUP_VAR_PATTERN = re.compile(
    r'group\s*=\s*(\w+)'
)


def parse_pine(content: str) -> PineInfo:
    """Parse a Pine script and extract metadata.

    Args:
        content: The Pine script content

    Returns:
        PineInfo with extracted metadata
    """
    info = PineInfo()
    lines = content.splitlines()
    info.line_count = len(lines)

    # Extract version
    version_match = VERSION_PATTERN.search(content)
    if version_match:
        info.version = int(version_match.group(1))

    # Extract indicator/strategy/library header
    indicator_match = INDICATOR_PATTERN.search(content)
    if indicator_match:
        info.kind = "indicator"
        info.title = indicator_match.group(1)
        info.shorttitle = indicator_match.group(2)
    else:
        strategy_match = STRATEGY_PATTERN.search(content)
        if strategy_match:
            info.kind = "strategy"
            info.title = strategy_match.group(1)
            info.shorttitle = strategy_match.group(2)
        else:
            library_match = LIBRARY_PATTERN.search(content)
            if library_match:
                info.kind = "library"
                info.title = library_match.group(1)

    # Extract imports
    for match in IMPORT_PATTERN.finditer(content):
        info.imports.append(
            PineImport(module=match.group(1), alias=match.group(2))
        )

    # Extract inputs
    for line in lines:
        input_match = INPUT_PATTERN.search(line)
        if input_match:
            name = input_match.group(1)
            input_type = input_match.group(2)

            # Extract default value
            default_match = INPUT_DEFAULT_PATTERN.search(line)
            default = default_match.group(1) if default_match else None

            # Check for group (quoted string first, then variable)
            group_match = INPUT_GROUP_PATTERN.search(line)
            if group_match:
                group = group_match.group(1)
            else:
                group_var_match = INPUT_GROUP_VAR_PATTERN.search(line)
                group = group_var_match.group(1) if group_var_match else None

            info.inputs.append(
                PineInput(
                    name=name,
                    input_type=input_type,
                    default=default,
                    group=group,
                    line=line.strip(),
                )
            )

    return info


def format_info(info: PineInfo) -> str:
    """Format PineInfo as a human-readable summary.

    Args:
        info: Parsed Pine script info

    Returns:
        Formatted string summary
    """
    lines = []

    # Version and kind
    version_str = f"v{info.version}" if info.version else "unknown"
    kind_str = info.kind or "script"
    lines.append(f"📜 {kind_str.capitalize()} ({version_str})")

    # Title
    if info.title:
        title_line = f"   Title: {info.title}"
        if info.shorttitle:
            title_line += f" ({info.shorttitle})"
        lines.append(title_line)

    # Stats
    lines.append(f"   Lines: {info.line_count}")

    # Imports
    if info.imports:
        lines.append(f"\n📦 Imports ({len(info.imports)}):")
        for imp in info.imports:
            alias_str = f" as {imp.alias}" if imp.alias else ""
            lines.append(f"   • {imp.module}{alias_str}")

    # Inputs by group
    if info.inputs:
        lines.append(f"\n⚙️ Inputs ({len(info.inputs)}):")
        grouped: dict[str | None, list[PineInput]] = {}
        for inp in info.inputs:
            grouped.setdefault(inp.group, []).append(inp)

        for group, inputs in grouped.items():
            if group:
                lines.append(f"   [{group}]")
            for inp in inputs:
                prefix = "      " if group else "   "
                lines.append(f"{prefix}• {inp.name} ({inp.input_type})")

    return "\n".join(lines)
