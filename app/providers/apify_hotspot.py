from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

import requests

from app.config import Settings, get_settings
from app.providers.hotspot_base import HotspotProvider, HotspotRecord


class ApifyHotspotProvider(HotspotProvider):
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def collect(self, limit: int = 20) -> list[HotspotRecord]:
        self.settings.require_apify()
        actor_input = self._actor_input()
        dataset_id = self._run_actor(actor_input)
        items = self._fetch_dataset_items(dataset_id, limit)
        return [record for item in items if (record := self.normalize_item(item))]

    def _actor_input(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.settings.apify_actor_input_json or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError("APIFY_ACTOR_INPUT_JSON must be valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("APIFY_ACTOR_INPUT_JSON must be a JSON object.")
        return parsed

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.apify_api_token}",
            "Content-Type": "application/json",
        }

    def _run_actor(self, actor_input: dict[str, Any]) -> str:
        actor_id = quote(self.settings.apify_actor_id, safe="")
        timeout = self.settings.apify_request_timeout_seconds
        url = f"https://api.apify.com/v2/acts/{actor_id}/runs"
        response = requests.post(
            url,
            headers=self._headers(),
            params={"waitForFinish": timeout},
            json=actor_input,
            timeout=timeout + 30,
        )
        self._raise_for_response(response, "Apify actor run failed")
        payload = response.json()
        data = payload.get("data") or {}
        status = data.get("status")
        if status != "SUCCEEDED":
            raise RuntimeError(f"Apify actor did not succeed. Status: {status or 'unknown'}")
        dataset_id = data.get("defaultDatasetId")
        if not dataset_id:
            raise RuntimeError("Apify actor response did not include defaultDatasetId.")
        return str(dataset_id)

    def _fetch_dataset_items(self, dataset_id: str, limit: int) -> list[dict[str, Any]]:
        url = f"https://api.apify.com/v2/datasets/{quote(dataset_id, safe='')}/items"
        response = requests.get(
            url,
            headers=self._headers(),
            params={"clean": "true", "limit": max(1, limit or self.settings.apify_dataset_limit)},
            timeout=30,
        )
        self._raise_for_response(response, "Apify dataset fetch failed")
        payload = response.json()
        if not isinstance(payload, list):
            raise RuntimeError("Apify dataset response must be a list.")
        return [item for item in payload if isinstance(item, dict)]

    @staticmethod
    def _raise_for_response(response: requests.Response, message: str) -> None:
        if response.ok:
            return
        raise RuntimeError(f"{message} ({response.status_code}). Check Apify actor configuration and token.")

    @staticmethod
    def normalize_item(item: dict[str, Any]) -> HotspotRecord | None:
        keyword = _first_text(item, ["keyword", "query", "tag", "topic", "title", "name", "text"])
        keyword = _clean_keyword(keyword)
        if not keyword:
            return None
        raw_title = _first_text(item, ["raw_title", "title", "caption", "noteTitle", "desc"])
        raw_text = _first_text(item, ["raw_text", "text", "description", "content", "caption", "desc"])
        return {
            "keyword": keyword,
            "source": "apify",
            "raw_title": raw_title,
            "raw_text": raw_text,
            "heat_score": _first_number(item, ["heat_score", "heat", "score", "likes", "viewCount", "views"]) or 0,
            "category": _first_text(item, ["category", "type", "channel"]),
            "emotion_tag": _first_text(item, ["emotion_tag", "emotion", "sentiment"]),
        }


def _first_text(item: dict[str, Any], keys: list[str]) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return ""


def _first_number(item: dict[str, Any], keys: list[str]) -> float | None:
    for key in keys:
        value = item.get(key)
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.replace(",", "").strip())
            except ValueError:
                continue
    return None


def _clean_keyword(value: str) -> str:
    return " ".join(value.replace("#", " ").split()).strip()[:80]
