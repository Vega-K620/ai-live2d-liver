from __future__ import annotations

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

_DDG_HTML_URL = "https://html.duckduckgo.com/html/"
_DDG_INSTANT_URL = "https://api.duckduckgo.com/"
_TAVILY_DEFAULT_URL = "https://api.tavily.com/search"
_SERPER_DEFAULT_URL = "https://google.serper.dev/search"
_WS_RE = re.compile(r"\s+")


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    return _WS_RE.sub(" ", html.unescape(str(raw))).strip()


def _unwrap_ddg_href(href: str) -> str:
    raw = str(href or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urlparse(raw)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        uddg = qs.get("uddg")
        if uddg and uddg[0]:
            return unquote(uddg[0]).strip()
    return raw


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    source: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
        }


class _DuckDuckGoHtmlParser(HTMLParser):
    """Stdlib HTML parser extracting titles, URLs, and snippets from DuckDuckGo HTML results."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[SearchResult] = []
        self._in_title_a = False
        self._in_snippet = False
        self._snippet_depth = 0
        self._current_href = ""
        self._title_parts: list[str] = []
        self._snippet_parts: list[str] = []
        self._pending_title = ""
        self._pending_url = ""

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
        for key, value in attrs:
            if key == "class" and value:
                return set(value.split())
        return set()

    @staticmethod
    def _attr(attrs: list[tuple[str, str | None]], name: str) -> str:
        for key, value in attrs:
            if key == name and value is not None:
                return value
        return ""

    def _flush_pending(self, snippet: str = "") -> None:
        if self._pending_title or self._pending_url:
            self.results.append(
                SearchResult(
                    title=self._pending_title or self._pending_url,
                    url=self._pending_url,
                    snippet=snippet,
                    source="duckduckgo_html",
                )
            )
            self._pending_title = ""
            self._pending_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = self._classes(attrs)
        if tag == "a" and "result__a" in classes:
            if self._pending_title or self._pending_url:
                self._flush_pending("")
            self._in_title_a = True
            self._current_href = _unwrap_ddg_href(self._attr(attrs, "href"))
            self._title_parts = []
            return

        if "result__snippet" in classes:
            self._in_snippet = True
            self._snippet_depth = 1
            self._snippet_parts = []
            return

        if self._in_snippet:
            self._snippet_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if self._in_title_a and tag == "a":
            self._in_title_a = False
            self._pending_title = _clean_text("".join(self._title_parts))
            self._pending_url = self._current_href
            self._title_parts = []
            self._current_href = ""
            return

        if self._in_snippet:
            self._snippet_depth -= 1
            if self._snippet_depth <= 0:
                self._in_snippet = False
                snippet = _clean_text("".join(self._snippet_parts))
                self._snippet_parts = []
                if self._pending_title or self._pending_url:
                    self._flush_pending(snippet)
                elif self.results and not self.results[-1].snippet and snippet:
                    self.results[-1].snippet = snippet

    def handle_data(self, data: str) -> None:
        if self._in_title_a:
            self._title_parts.append(data)
        elif self._in_snippet:
            self._snippet_parts.append(data)

    def close(self) -> None:
        super().close()
        if self._pending_title or self._pending_url:
            self._flush_pending("")


def _summarize_results(query: str, results: list[SearchResult], *, answer: str = "") -> str:
    clean_answer = _clean_text(answer)
    lines: list[str] = []
    if clean_answer:
        lines.append(clean_answer[:280])
    for idx, item in enumerate(results[:5], start=1):
        title = _clean_text(item.title)[:80]
        snippet = _clean_text(item.snippet)[:180]
        if title and snippet:
            lines.append(f"{idx}. {title}：{snippet}")
        elif title:
            lines.append(f"{idx}. {title}")
        elif snippet:
            lines.append(f"{idx}. {snippet}")
    if not lines:
        return f"未检索到与「{query}」直接相关的公开结果。"
    return "\n".join(lines)


class WebSearchTool:
    """Async multi-provider web search tool (default: keyless DuckDuckGo HTML + Instant Answer fallback)."""

    def __init__(
        self,
        search_cfg: dict[str, Any] | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        cfg = search_cfg if isinstance(search_cfg, dict) else {}
        self.enabled: bool = bool(cfg.get("enabled", True))
        self.provider: str = str(cfg.get("provider") or "duckduckgo").strip().lower() or "duckduckgo"
        self.api_key: str = str(cfg.get("api_key") or "").strip()
        self.base_url: str = str(cfg.get("base_url") or "").strip().rstrip("/")
        raw_max = cfg.get("max_results", 5)
        try:
            self.max_results: int = max(1, min(20, int(raw_max)))
        except (TypeError, ValueError):
            self.max_results = 5
        self.timeout_sec: float = max(1.0, float(timeout_sec))

        self._client: httpx.AsyncClient | None = http_client
        self._owns_client: bool = http_client is None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout_sec,
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                    )
                },
            )
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def search(self, query: str, *, max_results: int | None = None) -> dict[str, Any]:
        clean_query = _clean_text(query)
        if not clean_query:
            return {
                "ok": False,
                "provider": self.provider,
                "query": "",
                "results": [],
                "summary": "",
                "error": "Search query must be non-empty.",
            }

        if not self.enabled:
            return {
                "ok": False,
                "provider": self.provider,
                "query": clean_query,
                "results": [],
                "summary": "",
                "error": "Web search is disabled in configuration.",
            }

        limit = self.max_results
        if max_results is not None:
            try:
                limit = max(1, min(20, int(max_results)))
            except (TypeError, ValueError):
                limit = self.max_results

        try:
            if self.provider == "duckduckgo":
                results, answer, err = await self._search_duckduckgo(clean_query, limit)
                if err is not None and not results:
                    return self._error_payload(clean_query, err)
            elif self.provider == "tavily":
                results, answer = await self._search_tavily(clean_query, limit)
            elif self.provider == "serper":
                results, answer = await self._search_serper(clean_query, limit)
            elif self.provider == "searxng":
                results, answer = await self._search_searxng(clean_query, limit)
            else:
                return self._error_payload(
                    clean_query,
                    f"Unsupported search provider '{self.provider}'.",
                )
        except httpx.TimeoutException:
            return self._error_payload(clean_query, f"Search request timed out after {self.timeout_sec:.1f}s.")
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            return self._error_payload(clean_query, f"Search HTTP error {status}: {exc}")
        except httpx.HTTPError as exc:
            return self._error_payload(clean_query, f"Search network error: {exc}")
        except ValueError as exc:
            return self._error_payload(clean_query, str(exc))
        except Exception as exc:
            return self._error_payload(clean_query, f"Unexpected search error: {exc}")

        trimmed = results[:limit]
        return {
            "ok": True,
            "provider": self.provider,
            "query": clean_query,
            "results": [item.to_dict() for item in trimmed],
            "summary": _summarize_results(clean_query, trimmed, answer=answer),
            "error": None,
        }

    def _error_payload(self, query: str, error: str) -> dict[str, Any]:
        return {
            "ok": False,
            "provider": self.provider,
            "query": query,
            "results": [],
            "summary": "",
            "error": error,
        }

    async def _search_duckduckgo(
        self,
        query: str,
        limit: int,
    ) -> tuple[list[SearchResult], str, str | None]:
        client = self._get_client()
        html_error: str | None = None
        results: list[SearchResult] = []

        try:
            resp = await client.get(
                _DDG_HTML_URL,
                params={"q": query},
                timeout=self.timeout_sec,
            )
            resp.raise_for_status()
            parser = _DuckDuckGoHtmlParser()
            parser.feed(resp.text)
            parser.close()
            results = parser.results[:limit]
        except Exception as exc:
            html_error = str(exc)

        if results:
            return results, "", None

        # Fallback to DuckDuckGo Instant Answer API
        try:
            ia_resp = await client.get(
                _DDG_INSTANT_URL,
                params={
                    "q": query,
                    "format": "json",
                    "no_html": "1",
                    "skip_disambig": "1",
                },
                timeout=self.timeout_sec,
            )
            ia_resp.raise_for_status()
            data = ia_resp.json()
            ia_results, answer = self._parse_ddg_instant(query, data, limit)
            if ia_results or answer:
                return ia_results, answer, None
            if html_error is not None:
                return (
                    [],
                    "",
                    f"DuckDuckGo HTML search failed ({html_error}) and Instant Answer returned no results.",
                )
            return [], "", None
        except Exception as ia_exc:
            if html_error is not None:
                return [], "", f"DuckDuckGo search failed (HTML: {html_error}; Instant API: {ia_exc})"
            # HTML request itself succeeded (just returned 0 results), so degrade smoothly
            return [], "", None

    @staticmethod
    def _parse_ddg_instant(
        query: str,
        data: Any,
        limit: int,
    ) -> tuple[list[SearchResult], str]:
        if not isinstance(data, dict):
            return [], ""
        results: list[SearchResult] = []
        answer = _clean_text(data.get("Answer"))
        abstract_text = _clean_text(data.get("AbstractText"))
        abstract_url = str(data.get("AbstractURL") or "").strip()
        heading = _clean_text(data.get("Heading")) or query

        if abstract_text:
            results.append(
                SearchResult(
                    title=heading,
                    url=abstract_url,
                    snippet=abstract_text,
                    source="duckduckgo_instant",
                )
            )
        elif answer:
            results.append(
                SearchResult(
                    title=heading,
                    url=abstract_url,
                    snippet=answer,
                    source="duckduckgo_instant",
                )
            )

        def _collect_topics(items: Any) -> None:
            if not isinstance(items, list):
                return
            for entry in items:
                if len(results) >= limit:
                    return
                if not isinstance(entry, dict):
                    continue
                if "Topics" in entry and isinstance(entry["Topics"], list):
                    _collect_topics(entry["Topics"])
                    continue
                text = _clean_text(entry.get("Text"))
                url = str(entry.get("FirstURL") or "").strip()
                if text:
                    title = text.split(" - ", 1)[0][:80]
                    results.append(
                        SearchResult(
                            title=title,
                            url=url,
                            snippet=text,
                            source="duckduckgo_instant",
                        )
                    )

        _collect_topics(data.get("RelatedTopics"))
        return results[:limit], answer

    async def _search_tavily(self, query: str, limit: int) -> tuple[list[SearchResult], str]:
        if not self.api_key:
            raise ValueError("Tavily provider requires a non-empty 'api_key'.")
        url = self.base_url or _TAVILY_DEFAULT_URL
        if self.base_url and not url.endswith("/search"):
            url = f"{url}/search"

        client = self._get_client()
        resp = await client.post(
            url,
            json={
                "api_key": self.api_key,
                "query": query,
                "max_results": limit,
                "search_depth": "basic",
                "include_answer": True,
            },
            timeout=self.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid JSON response from Tavily.")

        results: list[SearchResult] = []
        for item in data.get("results", []) or []:
            if not isinstance(item, dict):
                continue
            title = _clean_text(item.get("title"))
            item_url = str(item.get("url") or "").strip()
            snippet = _clean_text(item.get("content") or item.get("snippet"))
            if title or snippet or item_url:
                results.append(
                    SearchResult(
                        title=title or item_url,
                        url=item_url,
                        snippet=snippet,
                        source="tavily",
                    )
                )
        answer = _clean_text(data.get("answer"))
        return results[:limit], answer

    async def _search_serper(self, query: str, limit: int) -> tuple[list[SearchResult], str]:
        if not self.api_key:
            raise ValueError("Serper provider requires a non-empty 'api_key'.")
        url = self.base_url or _SERPER_DEFAULT_URL

        client = self._get_client()
        resp = await client.post(
            url,
            headers={
                "X-API-KEY": self.api_key,
                "Content-Type": "application/json",
            },
            json={"q": query, "num": limit},
            timeout=self.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid JSON response from Serper.")

        results: list[SearchResult] = []
        answer = ""
        answer_box = data.get("answerBox")
        if isinstance(answer_box, dict):
            answer = _clean_text(answer_box.get("answer") or answer_box.get("snippet"))

        for item in data.get("organic", []) or []:
            if not isinstance(item, dict):
                continue
            title = _clean_text(item.get("title"))
            item_url = str(item.get("link") or item.get("url") or "").strip()
            snippet = _clean_text(item.get("snippet"))
            if title or snippet or item_url:
                results.append(
                    SearchResult(
                        title=title or item_url,
                        url=item_url,
                        snippet=snippet,
                        source="serper",
                    )
                )
        return results[:limit], answer

    async def _search_searxng(self, query: str, limit: int) -> tuple[list[SearchResult], str]:
        if not self.base_url:
            raise ValueError("SearXNG provider requires a non-empty 'base_url'.")
        url = self.base_url if self.base_url.endswith("/search") else f"{self.base_url}/search"

        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        client = self._get_client()
        resp = await client.get(
            url,
            params={"q": query, "format": "json"},
            headers=headers or None,
            timeout=self.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid JSON response from SearXNG.")

        results: list[SearchResult] = []
        for item in data.get("results", []) or []:
            if not isinstance(item, dict):
                continue
            title = _clean_text(item.get("title"))
            item_url = str(item.get("url") or "").strip()
            snippet = _clean_text(item.get("content") or item.get("snippet"))
            if title or snippet or item_url:
                results.append(
                    SearchResult(
                        title=title or item_url,
                        url=item_url,
                        snippet=snippet,
                        source="searxng",
                    )
                )
        return results[:limit], ""
