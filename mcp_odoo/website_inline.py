"""Restricted inline Markdown parsing for Odoo website text edits.

The editor intentionally does not accept rendered HTML. Markdown is converted to
plain text plus character ranges, which the browser layer applies through Odoo's
own toolbar controls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class InlineMarkdownError(ValueError):
    """Raised when inline Markdown cannot be represented safely."""


_MARKERS = (
    ("**", "bold"),
    ("__", "bold"),
    ("~~", "strikethrough"),
    ("*", "italic"),
    ("_", "italic"),
)


@dataclass(frozen=True)
class _Character:
    value: str
    styles: frozenset[str]
    link: str | None = None


def _parse_link_url(source: str, index: int) -> tuple[str, int] | None:
    if index >= len(source) or source[index] != "(":
        return None
    depth = 1
    escaped = False
    result: list[str] = []
    position = index + 1
    while position < len(source):
        char = source[position]
        if escaped:
            result.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "(":
            depth += 1
            result.append(char)
        elif char == ")":
            depth -= 1
            if depth == 0:
                return "".join(result).strip(), position + 1
            result.append(char)
        else:
            result.append(char)
        position += 1
    return None


def _parse(
    source: str,
    index: int = 0,
    terminator: str | None = None,
    styles: frozenset[str] = frozenset(),
    link: str | None = None,
) -> tuple[list[_Character], int, bool]:
    output: list[_Character] = []
    while index < len(source):
        if terminator and source.startswith(terminator, index):
            return output, index + len(terminator), True

        char = source[index]
        if char == "\\" and index + 1 < len(source):
            output.append(_Character(source[index + 1], styles, link))
            index += 2
            continue

        if char == "[":
            label, next_index, closed = _parse(source, index + 1, "]", styles, link)
            if closed:
                parsed_url = _parse_link_url(source, next_index)
                if parsed_url is not None and parsed_url[0]:
                    url, end_index = parsed_url
                    output.extend(
                        _Character(item.value, item.styles, url) for item in label
                    )
                    index = end_index
                    continue

        matched = False
        for marker, style in _MARKERS:
            if not source.startswith(marker, index):
                continue
            if marker == "_" and index > 0 and source[index - 1].isalnum():
                continue
            if marker == "__" and index > 0 and source[index - 1].isalnum():
                continue
            inner, next_index, closed = _parse(
                source,
                index + len(marker),
                marker,
                styles | {style},
                link,
            )
            if closed and inner:
                output.extend(inner)
                index = next_index
                matched = True
                break
        if matched:
            continue

        output.append(_Character(char, styles, link))
        index += 1
    return output, index, terminator is None


def parse_inline_markdown(source: str) -> dict[str, Any]:
    """Parse supported inline Markdown into text and semantic character runs."""
    if not isinstance(source, str):
        raise InlineMarkdownError("Markdown content must be a string")
    if len(source) > 100_000:
        raise InlineMarkdownError("Markdown content exceeds the 100000 character limit")

    characters, _, _ = _parse(source)
    text = "".join(character.value for character in characters)
    ranges: list[dict[str, Any]] = []
    position = 0
    while position < len(characters):
        character = characters[position]
        end = position + 1
        while end < len(characters):
            candidate = characters[end]
            if candidate.styles != character.styles or candidate.link != character.link:
                break
            end += 1
        if character.styles or character.link:
            entry: dict[str, Any] = {"start": position, "end": end}
            for style in sorted(character.styles):
                entry[style] = True
            if character.link:
                entry["link"] = character.link
            ranges.append(entry)
        position = end
    return {"text": text, "ranges": ranges}
