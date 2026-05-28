from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from app.config import get_settings
from app.providers.hotspot_base import HotspotProvider


PROVIDER = "mediacrawler_xhs"
SOURCE_PLATFORM = "xhs"


class MediaCrawlerXhsProvider(HotspotProvider):
    def __init__(self, output_dir: str | Path | None = None) -> None:
        settings = get_settings()
        self.output_dir = Path(output_dir or settings.mediacrawler_output_dir)

    def collect(self, limit: int = 20) -> list[dict[str, Any]]:
        files = sorted(self.output_dir.glob("*"), key=lambda path: path.stat().st_mtime, reverse=True)
        items: list[dict[str, Any]] = []
        for path in files:
            if path.suffix.lower() not in {".json", ".jsonl", ".csv"}:
                continue
            items.extend(parse_mediacrawler_file(path, limit=max(limit - len(items), 0)))
            if len(items) >= limit:
                break
        return [to_hotspot_record(item) for item in items[:limit]]


def parse_mediacrawler_file(path: str | Path, limit: int | None = None) -> list[dict[str, Any]]:
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".jsonl":
        rows = _read_jsonl(source)
    elif suffix == ".json":
        rows = _read_json(source)
    elif suffix == ".csv":
        rows = _read_csv(source)
    else:
        raise ValueError(f"Unsupported MediaCrawler output file type: {source.suffix}")

    normalized: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        normalized.append(to_raw_hotspot_item(row))
        if limit and len(normalized) >= limit:
            break
    return normalized


def to_hotspot_record(item: dict[str, Any]) -> dict[str, Any]:
    title = str(item.get("raw_title") or "").strip()
    text = str(item.get("raw_text") or "").strip()
    keyword = _clean_keyword(item.get("source_keyword") or title or text[:80] or item.get("source_id") or "")
    return {
        "keyword": keyword,
        "source": PROVIDER,
        "raw_title": title,
        "raw_text": text,
        "heat_score": estimate_heat_score(item),
        "category": infer_category(" ".join([keyword, title, text])),
        "emotion_tag": "",
    }


def to_raw_hotspot_item(payload: dict[str, Any]) -> dict[str, Any]:
    title = _first(payload, "title", "raw_title")
    text = _first(payload, "desc", "content", "note_desc", "raw_text")
    author = _author_name(payload)
    source_id = _first(payload, "id", "note_id", "source_id")
    source_url = _first(payload, "url", "note_url", "source_url") or _build_note_url(source_id)
    publish_time = _first(payload, "time", "publish_time", "create_time", "last_update_time")
    item = {
        "provider": PROVIDER,
        "source_platform": SOURCE_PLATFORM,
        "source_id": _none_or_str(source_id),
        "source_url": _none_or_str(source_url),
        "source_keyword": _none_or_str(_first(payload, "source_keyword", "keyword", "search_keyword")),
        "raw_title": _none_or_str(title),
        "raw_text": _none_or_str(text),
        "raw_author_name": _none_or_str(author),
        "raw_like_count": _number(_first(payload, "liked_count", "like_count")),
        "raw_comment_count": _number(_first(payload, "comment_count")),
        "raw_collect_count": _number(_first(payload, "collected_count", "collect_count")),
        "raw_share_count": _number(_first(payload, "share_count")),
        "raw_publish_time": _normalize_publish_time(publish_time),
        "raw_payload_json": payload,
    }
    item["dedupe_key"] = build_dedupe_key(item)
    return item


def build_dedupe_key(item: dict[str, Any]) -> str:
    source_id = _none_or_str(item.get("source_id"))
    if source_id:
        return source_id
    source_url = _none_or_str(item.get("source_url"))
    if source_url:
        return source_url
    seed = "|".join(
        str(item.get(field) or "")
        for field in ("raw_title", "raw_author_name", "raw_publish_time")
    )
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def estimate_heat_score(item: dict[str, Any]) -> float:
    likes = _number(item.get("raw_like_count")) or 0
    comments = _number(item.get("raw_comment_count")) or 0
    collects = _number(item.get("raw_collect_count")) or 0
    shares = _number(item.get("raw_share_count")) or 0
    return min(100.0, likes * 0.04 + comments * 0.8 + collects * 0.25 + shares * 1.2)


def infer_category(text: str) -> str:
    normalized = text.upper()
    categories = {
        "恋爱": ["恋爱", "两性", "亲密关系", "暧昧", "分手", "复合"],
        "原生家庭": ["原生家庭", "父母", "家庭创伤"],
        "职场": ["职场", "同事", "领导", "工作"],
        "宠物": ["宠物", "猫", "狗", "铲屎"],
        "二次元": ["二次元", "动漫", "乙游"],
        "追星": ["追星", "爱豆", "明星"],
        "MBTI": ["MBTI", "人格测试", "人格"],
        "自我认知": ["自我认知", "内耗", "焦虑", "情绪", "高敏感"],
    }
    for category, keywords in categories.items():
        if any(keyword.upper() in normalized for keyword in keywords):
            return category
    return ""


def _read_json(path: Path) -> Iterable[Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "data", "results", "contents", "notes"):
            value = data.get(key)
            if isinstance(value, list):
                return value
        return [data]
    return []


def _read_jsonl(path: Path) -> Iterable[Any]:
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _read_csv(path: Path) -> Iterable[Any]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _first(payload: dict[str, Any], *fields: str) -> Any:
    for field in fields:
        value = payload.get(field)
        if value not in (None, ""):
            return value
    return None


def _author_name(payload: dict[str, Any]) -> Any:
    value = _first(payload, "user", "author", "nickname", "user_name", "raw_author_name")
    if isinstance(value, dict):
        return _first(value, "nickname", "name", "user_name")
    return value


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "").strip().lower().replace("+", "")
    multiplier = 1
    if text.endswith("w") or text.endswith("万"):
        multiplier = 10000
        text = text[:-1]
    elif text.endswith("亿"):
        multiplier = 100000000
        text = text[:-1]
    try:
        return float(text) * multiplier
    except ValueError:
        return None


def _normalize_publish_time(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp = timestamp / 1000
        return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
    return str(value)


def _none_or_str(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def _build_note_url(source_id: Any) -> str | None:
    note_id = _none_or_str(source_id)
    if not note_id:
        return None
    return f"https://www.xiaohongshu.com/explore/{note_id}"


def _clean_keyword(value: Any) -> str:
    return " ".join(str(value or "").replace("#", " ").split()).strip()[:80]
