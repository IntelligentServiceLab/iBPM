"""Lightweight DOT preparation shared by research and preview paths."""

from __future__ import annotations

import re


class DotPreparationError(ValueError):
    """Raised when DOT cannot be prepared safely for browser preview."""


def remove_reference_labels(content: str) -> str:
    """Remove MaD graph-level reference descriptions without touching the source file."""

    cleaned = re.sub(r'\tfontsize=15\s+label=".*?"', "", content, flags=re.DOTALL)
    lines: list[str] = []
    previous_empty = False
    for line in cleaned.split("\n"):
        is_empty = not line.strip()
        if is_empty and previous_empty:
            continue
        lines.append(line)
        previous_empty = is_empty
    result = "\n".join(lines).rstrip()
    if not result.endswith("}"):
        last_brace = result.rfind("}")
        if last_brace != -1:
            result = result[: last_brace + 1]
    return result


_MODEL_DOT_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\[(?:"(?:\\.|[^"\\])*"|[^"\]])*\]')


def clean_dot_for_model(dot_code: str) -> str:
    """Keep the exact compact representation expected by the Model2Text model."""

    cleaned_lines: list[str] = []
    for line in dot_code.split("\n"):
        stripped = line.strip()
        if re.match(r"^graph\s*\[rankdir=\w+\]$", stripped):
            continue
        if stripped.startswith("color="):
            line = re.sub(r"color=\w+\s*", "", line)
            if not line.strip():
                continue
        if "[" in line and "]" in line:
            def clean_attrs(match: re.Match[str]) -> str:
                token = match.group(0)
                if token.startswith('"'):
                    return token  # Quoted node IDs are not attribute blocks.
                attrs = token[1:-1]
                label = re.search(r'label=("(?:\\.|[^"\\])*"|\S+)', attrs)
                if not label or label.group(1) == '""':
                    return ""
                return f"[label={label.group(1)}]"

            line = _MODEL_DOT_TOKEN.sub(clean_attrs, line)
        line = line.rstrip()
        if line.strip():
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


_UNSAFE_ATTRIBUTE = re.compile(
    r"(?i)\b(?:URL|href|image|imagepath|stylesheet|target|tooltip)\s*=\s*"
    r'(?:"(?:\\.|[^"])*"|<[^>]*>|[^\s,\]]+)'
)


def prepare_dot_preview(content: str, *, max_bytes: int = 2_000_000) -> str:
    """Return repository DOT suitable for isolated rendering after basic hardening."""

    if len(content.encode("utf-8")) > max_bytes:
        raise DotPreparationError("DOT source exceeds the configured preview limit")
    lowered = content.lower()
    if any(token in lowered for token in ("<script", "javascript:", "data:text/html")):
        raise DotPreparationError("DOT source contains an unsafe active-content token")
    cleaned = remove_reference_labels(content)
    if not re.match(r"^\s*(?:strict\s+)?(?:di)?graph\b", cleaned, flags=re.IGNORECASE):
        raise DotPreparationError("DOT source must start with graph or digraph")
    if "{" not in cleaned or not cleaned.rstrip().endswith("}"):
        raise DotPreparationError("DOT source has an incomplete graph body")
    cleaned = _UNSAFE_ATTRIBUTE.sub("", cleaned)
    return cleaned.strip()
