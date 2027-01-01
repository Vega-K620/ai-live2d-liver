from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.stage.state import VALID_EXPRESSIONS, VALID_MOTIONS

_VALID_EXPRESSION_SET = frozenset(VALID_EXPRESSIONS)
_VALID_MOTION_SET = frozenset(VALID_MOTIONS)

# Tokenize inline ASCII tags, newlines, sentence-ending punctuation runs (merging consecutive
# terminators like "？！" or "……" plus any immediately attached CJK closing quotes/brackets),
# and regular text chunks.
_TOKEN_RE = re.compile(
    r"(?P<tag>\[\s*(?P<tag_name>[A-Za-z][A-Za-z0-9_-]*)\s*\])"
    r"|(?P<newline>\r?\n+)"
    r"|(?P<end>[。！？!?…]+[”’」』》）]*)"
    r"|(?P<text>[^\[\r\n。！？!?…]+|\[)"
)

_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_SPACE_BEFORE_CJK_PUNCT_RE = re.compile(r"[ \t]+([。！？…，、；：”’」』》）])")


@dataclass(frozen=True)
class ParsedSegment:
    index: int
    text: str
    expression: str
    motion: str | None = None


def _has_spoken_content(text: str) -> bool:
    """Return True iff the segment contains at least one letter or numeric character."""
    return any(unicodedata.category(ch)[0] in ("L", "N") for ch in text)


def _clean_segment_text(raw: str) -> str:
    cleaned = _MULTI_SPACE_RE.sub(" ", raw).strip()
    cleaned = _SPACE_BEFORE_CJK_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned.strip()


def parse_tagged_speech(
    raw_text: str,
    *,
    default_expression: str = "normal",
    default_motion: str | None = None,
) -> list[ParsedSegment]:
    """Parse inline [expression]/[motion] tags and split text into spoken sentence segments.

    Rules:
    - Recognized expression tags (`VALID_EXPRESSIONS`) persist across subsequent sentences until
      overridden by another expression tag.
    - Recognized motion tags (`VALID_MOTIONS`) apply once to the next spoken segment.
    - Unknown ASCII identifier tags like `[foo]` are stripped cleanly without error.
    - Sentences split on `。！？!?…\\n`, merging consecutive punctuation runs without empty chunks.
    - Empty or punctuation-only segments are skipped without consuming a pending motion tag.
    """
    if not raw_text:
        return []

    norm_default_expr = str(default_expression or "normal").strip().lower()
    current_expression = norm_default_expr if norm_default_expr in _VALID_EXPRESSION_SET else "normal"

    norm_default_motion = str(default_motion).strip().lower() if default_motion else None
    pending_motion: str | None = norm_default_motion if norm_default_motion in _VALID_MOTION_SET else None

    segments: list[ParsedSegment] = []
    buffer_parts: list[str] = []
    segment_expression: str = current_expression
    segment_motion: str | None = None
    segment_has_spoken: bool = False

    def _flush() -> None:
        nonlocal buffer_parts, segment_expression, segment_motion, segment_has_spoken, pending_motion
        if not buffer_parts:
            return
        cleaned = _clean_segment_text("".join(buffer_parts))
        buffer_parts = []
        if not cleaned or not _has_spoken_content(cleaned):
            # Restore motion if a punctuation-only fragment never turned into a real spoken segment
            if segment_motion is not None and pending_motion is None:
                pending_motion = segment_motion
            segment_motion = None
            segment_has_spoken = False
            segment_expression = current_expression
            return

        segments.append(
            ParsedSegment(
                index=len(segments),
                text=cleaned,
                expression=segment_expression,
                motion=segment_motion,
            )
        )
        segment_motion = None
        segment_has_spoken = False
        segment_expression = current_expression

    for match in _TOKEN_RE.finditer(raw_text):
        kind = match.lastgroup
        if kind == "tag":
            tag_name = (match.group("tag_name") or "").strip().lower()
            if tag_name in _VALID_EXPRESSION_SET:
                current_expression = tag_name
                segment_expression = tag_name
            elif tag_name in _VALID_MOTION_SET:
                if segment_has_spoken:
                    segment_motion = tag_name
                else:
                    pending_motion = tag_name
            # Unknown ASCII identifier tags are ignored/stripped cleanly.
            continue

        if kind == "newline":
            _flush()
            continue

        if kind == "end":
            end_text = match.group("end")
            if segment_has_spoken:
                buffer_parts.append(end_text)
                _flush()
            else:
                # Punctuation-only run before any spoken content: skip cleanly without consuming motion.
                buffer_parts.clear()
            continue

        # kind == "text"
        chunk = match.group("text")
        if not segment_has_spoken and _has_spoken_content(chunk):
            segment_has_spoken = True
            segment_expression = current_expression
            if pending_motion is not None:
                segment_motion = pending_motion
                pending_motion = None
        buffer_parts.append(chunk)

    _flush()
    return segments
