from __future__ import annotations

import csv
import json
from pathlib import Path

from app.providers.mediacrawler_xhs import build_dedupe_key, parse_mediacrawler_file, to_raw_hotspot_item


def test_parse_real_mediacrawler_json_shape() -> None:
    path = Path("data/mediacrawler/xhs/xhs_search_MBTI_20260521.json")
    items = parse_mediacrawler_file(path, limit=2)

    assert len(items) == 2
    first = items[0]
    assert first["provider"] == "mediacrawler_xhs"
    assert first["source_platform"] == "xhs"
    assert first["source_id"] == "666144ac0000000006006edc"
    assert first["source_url"].startswith("https://www.xiaohongshu.com/explore/")
    assert first["source_keyword"] == "MBTI"
    assert first["raw_title"]
    assert first["raw_text"]
    assert first["raw_author_name"] == "一大堆星辰"
    assert first["raw_like_count"] == 100000.0
    assert first["raw_collect_count"] == 43000.0
    assert first["raw_comment_count"] == 1877.0
    assert first["raw_share_count"] == 56000.0
    assert first["raw_publish_time"].startswith("2024-06-06")
    assert first["raw_payload_json"]["note_id"] == first["source_id"]


def test_parse_jsonl_and_csv_outputs(tmp_path: Path) -> None:
    jsonl = tmp_path / "xhs.jsonl"
    jsonl.write_text(
        "\n".join(
            [
                json.dumps({"note_id": "jsonl-1", "title": "标题", "nickname": "作者"}, ensure_ascii=False),
                json.dumps({"note_id": "jsonl-2", "desc": "正文"}, ensure_ascii=False),
            ]
        ),
        encoding="utf-8",
    )
    csv_path = tmp_path / "xhs.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["note_id", "title", "liked_count"])
        writer.writeheader()
        writer.writerow({"note_id": "csv-1", "title": "CSV标题", "liked_count": "1.2万"})

    assert [item["source_id"] for item in parse_mediacrawler_file(jsonl)] == ["jsonl-1", "jsonl-2"]
    csv_items = parse_mediacrawler_file(csv_path)
    assert csv_items[0]["source_id"] == "csv-1"
    assert csv_items[0]["raw_like_count"] == 12000.0


def test_missing_fields_do_not_raise_and_build_fallback_url() -> None:
    item = to_raw_hotspot_item({"note_id": "note-only"})

    assert item["source_id"] == "note-only"
    assert item["source_url"] == "https://www.xiaohongshu.com/explore/note-only"
    assert item["raw_title"] is None
    assert item["raw_text"] is None
    assert item["raw_author_name"] is None
    assert item["dedupe_key"] == "note-only"


def test_dedupe_key_priority() -> None:
    assert build_dedupe_key({"source_id": "source-1", "source_url": "url-1"}) == "source-1"
    assert build_dedupe_key({"source_url": "url-1", "raw_title": "title"}) == "url-1"

    key_a = build_dedupe_key({"raw_title": "title", "raw_author_name": "author", "raw_publish_time": "time"})
    key_b = build_dedupe_key({"raw_title": "title", "raw_author_name": "author", "raw_publish_time": "time"})

    assert key_a == key_b
    assert len(key_a) == 64
