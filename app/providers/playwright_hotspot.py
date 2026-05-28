from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.config import Settings, get_settings
from app.providers.hotspot_base import HotspotProvider, HotspotRecord


@dataclass(frozen=True)
class PlaywrightConfig:
    allowed_domains: list[str]
    default_urls: list[str]
    headless: bool
    timeout_seconds: int
    max_items: int


class PlaywrightHotspotProvider(HotspotProvider):
    source = "playwright_local"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def collect(self, limit: int = 20, urls: list[str] | None = None) -> list[HotspotRecord]:
        target_urls = self.resolve_urls(urls)
        if not target_urls:
            return []

        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("Playwright is not installed. Run pip install -r requirements.txt.") from exc

        config = self.config()
        records: list[HotspotRecord] = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=config.headless)
            context = browser.new_context(storage_state=None)
            try:
                for url in target_urls:
                    if len(records) >= limit:
                        break
                    page = context.new_page()
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=config.timeout_seconds * 1000)
                        final_url = page.url
                        if not self.is_url_allowed(final_url):
                            continue
                        if _looks_like_blocked_or_login(page):
                            continue
                        records.extend(self._extract_page_records(page, url, limit - len(records)))
                    except (PlaywrightTimeoutError, PlaywrightError):
                        continue
                    finally:
                        page.close()
            finally:
                context.close()
                browser.close()

        return records[:limit]

    def config(self) -> PlaywrightConfig:
        return PlaywrightConfig(
            allowed_domains=_json_list(self.settings.playwright_allowed_domains_json, "PLAYWRIGHT_ALLOWED_DOMAINS_JSON"),
            default_urls=_json_list(self.settings.playwright_default_urls_json, "PLAYWRIGHT_DEFAULT_URLS_JSON"),
            headless=self.settings.playwright_headless,
            timeout_seconds=max(1, int(self.settings.playwright_timeout_seconds)),
            max_items=max(1, int(self.settings.playwright_max_items)),
        )

    def resolve_urls(self, urls: list[str] | None = None) -> list[str]:
        raw_urls = urls or self.config().default_urls
        resolved: list[str] = []
        for raw_url in raw_urls:
            url = str(raw_url).strip()
            if not url:
                continue
            if not self.is_url_allowed(url):
                raise RuntimeError(f"URL is not allowed by PLAYWRIGHT_ALLOWED_DOMAINS_JSON: {_safe_url(url)}")
            if url not in resolved:
                resolved.append(url)
        return resolved

    def is_url_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        host = (parsed.hostname or "").lower()
        allowed_domains = [domain.lower().strip() for domain in self.config().allowed_domains if str(domain).strip()]
        if not allowed_domains:
            return False
        return any(host == domain or host.endswith(f".{domain}") for domain in allowed_domains)

    def dry_run(self, urls: list[str] | None = None, limit: int = 20) -> dict[str, Any]:
        config = self.config()
        resolved_urls: list[str] = []
        invalid_urls: list[str] = []
        for url in urls or config.default_urls:
            candidate = str(url).strip()
            if not candidate:
                continue
            if self.is_url_allowed(candidate):
                resolved_urls.append(_safe_url(candidate))
            else:
                invalid_urls.append(_safe_url(candidate))
        return {
            "provider": self.source,
            "dry_run": True,
            "would_fetch": len(resolved_urls),
            "urls": resolved_urls,
            "invalid_urls": invalid_urls,
            "allowed_domains": config.allowed_domains,
            "limit": max(1, min(limit, config.max_items)),
            "message": "Dry-run only. Pass yes_fetch_public_page=true or --yes-fetch-public-page to fetch public pages.",
        }

    def _extract_page_records(self, page: Any, url: str, limit: int) -> list[HotspotRecord]:
        title = _clean_text(page.title())
        meta_description = _clean_text(
            page.locator("meta[name='description']").first.get_attribute("content") or ""
        ) if page.locator("meta[name='description']").count() else ""
        heading_texts = _locator_texts(page, "h1, h2, h3", 80)
        link_texts = _locator_texts(page, "a", 120)
        visible_short_texts = _visible_short_texts(page, 120)
        candidates = [title, meta_description, *heading_texts, *link_texts, *visible_short_texts]
        keywords = _rank_keywords(candidates, limit)
        return [
            {
                "keyword": keyword,
                "source": self.source,
                "raw_title": title,
                "raw_text": _join_snippets([meta_description, *heading_texts[:8], *link_texts[:8]]),
                "heat_score": max(10, 60 - index * 3),
                "category": "",
                "emotion_tag": "",
            }
            for index, keyword in enumerate(keywords)
        ]


def _json_list(value: str, env_name: str) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{env_name} must be a JSON array.") from exc
    if not isinstance(parsed, list):
        raise RuntimeError(f"{env_name} must be a JSON array.")
    return [str(item).strip() for item in parsed if str(item).strip()]


def _locator_texts(page: Any, selector: str, max_count: int) -> list[str]:
    texts: list[str] = []
    locator = page.locator(selector)
    for index in range(min(locator.count(), max_count)):
        try:
            text = _clean_text(locator.nth(index).inner_text(timeout=1000))
        except Exception:
            continue
        if _is_candidate_text(text):
            texts.append(text)
    return texts


def _visible_short_texts(page: Any, max_count: int) -> list[str]:
    try:
        texts = page.locator("body").evaluate(
            """() => Array.from(document.body.querySelectorAll('p, span, li, strong, em'))
                .map((el) => (el.innerText || '').trim())
                .filter(Boolean)
                .slice(0, 300)"""
        )
    except Exception:
        return []
    results: list[str] = []
    for text in texts:
        cleaned = _clean_text(str(text))
        if _is_candidate_text(cleaned):
            results.append(cleaned)
        if len(results) >= max_count:
            break
    return results


def _rank_keywords(candidates: list[str], limit: int) -> list[str]:
    cleaned = [_clean_keyword(candidate) for candidate in candidates]
    filtered = [item for item in cleaned if item]
    counts = Counter(filtered)
    ranked = sorted(counts, key=lambda item: (counts[item], len(item)), reverse=True)
    return ranked[: max(1, limit)]


def _clean_keyword(value: str) -> str:
    text = _clean_text(value).replace("#", " ")
    text = re.sub(r"\s+", " ", text).strip(" -_|·•:：,，.。")
    if not _is_candidate_text(text):
        return ""
    return text[:80]


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _is_candidate_text(text: str) -> bool:
    if not text:
        return False
    if len(text) < 2 or len(text) > 80:
        return False
    if text.lower() in {"home", "login", "sign in", "sign up", "cookie", "privacy", "terms"}:
        return False
    return True


def _join_snippets(values: list[str]) -> str:
    snippets: list[str] = []
    for value in values:
        cleaned = _clean_text(value)
        if cleaned and cleaned not in snippets:
            snippets.append(cleaned)
    return "\n".join(snippets)[:1200]


def _looks_like_blocked_or_login(page: Any) -> bool:
    url = page.url.lower()
    if any(marker in url for marker in ["login", "signin", "captcha", "challenge"]):
        return True
    text = _clean_text(page.locator("body").inner_text(timeout=2000)).lower()[:3000]
    blocked_markers = ["captcha", "verify you are human", "sign in", "log in", "access denied", "forbidden"]
    return any(marker in text for marker in blocked_markers)


def _safe_url(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return url
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
