from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_DEFAULT_BLOCKLIST_REL = Path("config") / "safety" / "blocklist.txt"
_EXAMPLE_BLOCKLIST_REL = Path("config") / "safety" / "blocklist.example.txt"


@dataclass(frozen=True)
class _BlocklistRule:
    raw: str
    is_regex: bool
    lower_needle: str | None
    pattern: re.Pattern[str]


class BlocklistMatcher:
    """0ms local substring + regex blocklist matcher with automatic example fallback."""

    def __init__(self, blocklist_path: Path | str | None, project_root: Path) -> None:
        self._project_root: Path = Path(project_root).resolve()
        self._configured_path: Path = self._resolve_configured_path(blocklist_path)
        self._example_path: Path = (self._project_root / _EXAMPLE_BLOCKLIST_REL).resolve()

        self._rules: list[_BlocklistRule] = []
        self._source_path: str = self._display_path(self._configured_path)
        self._using_example_fallback: bool = False

        self.reload()

    def _resolve_configured_path(self, raw_path: Path | str | None) -> Path:
        if raw_path is None:
            return (self._project_root / _DEFAULT_BLOCKLIST_REL).resolve()
        text = str(raw_path).strip()
        if not text:
            return (self._project_root / _DEFAULT_BLOCKLIST_REL).resolve()
        path = Path(text)
        if path.is_absolute():
            return path.resolve()
        return (self._project_root / path).resolve()

    def _display_path(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self._project_root).as_posix()
        except ValueError:
            return str(path)

    def reload(self) -> int:
        target: Path | None = None
        using_fallback = False

        if self._configured_path.is_file():
            target = self._configured_path
            using_fallback = False
        elif self._example_path.is_file():
            target = self._example_path
            using_fallback = True

        rules: list[_BlocklistRule] = []
        if target is not None:
            self._source_path = self._display_path(target)
            self._using_example_fallback = using_fallback
            try:
                content = target.read_text(encoding="utf-8-sig")
            except OSError as exc:
                logger.warning("Failed to read blocklist file %s: %s", target, exc)
                content = ""

            for line_no, raw_line in enumerate(content.splitlines(), start=1):
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped[:6].lower() == "regex:":
                    expr = stripped[6:].strip()
                    if not expr:
                        continue
                    try:
                        compiled = re.compile(expr)
                    except re.error as exc:
                        logger.warning(
                            "Skipping invalid blocklist regex at %s:%d (%s): %s",
                            target,
                            line_no,
                            expr,
                            exc,
                        )
                        continue
                    rules.append(
                        _BlocklistRule(
                            raw=stripped,
                            is_regex=True,
                            lower_needle=None,
                            pattern=compiled,
                        )
                    )
                else:
                    compiled = re.compile(re.escape(stripped), re.IGNORECASE)
                    rules.append(
                        _BlocklistRule(
                            raw=stripped,
                            is_regex=False,
                            lower_needle=stripped.lower(),
                            pattern=compiled,
                        )
                    )
        else:
            self._source_path = self._display_path(self._configured_path)
            self._using_example_fallback = True

        self._rules = rules
        return len(self._rules)

    def match(self, text: str) -> str | None:
        if not text or not self._rules:
            return None
        lowered = text.lower()
        for rule in self._rules:
            if not rule.is_regex:
                if rule.lower_needle and rule.lower_needle in lowered:
                    return rule.raw
            else:
                if rule.pattern.search(text) is not None:
                    return rule.raw
        return None

    def redact(self, text: str, replacement: str = "[已过滤]") -> tuple[str, list[str]]:
        if not text or not self._rules:
            return text, []
        current = text
        matched: list[str] = []
        for rule in self._rules:
            updated, count = rule.pattern.subn(replacement, current)
            if count > 0:
                matched.append(rule.raw)
                current = updated
        return current, matched

    @property
    def source_path(self) -> str:
        return self._source_path

    @property
    def using_example_fallback(self) -> bool:
        return self._using_example_fallback

    @property
    def rule_count(self) -> int:
        return len(self._rules)
