from __future__ import annotations

from html import escape
from typing import Any

from app.config_validation import validate_runtime_config
from app.db import DatabaseError, select_rows
from app.services.publish_service import get_ready_publish_packages


TABLES = ["hotspots", "topics", "content_packages", "assets", "posts", "metrics", "strategy_memory"]


def _count_rows(table: str) -> int:
    return len(select_rows(table, limit=1000))


def get_dashboard_summary() -> dict[str, Any]:
    ready_packages = get_ready_publish_packages(limit=20)
    next_topics = select_rows("topics", filters={"status": "eq.ready_to_generate"}, limit=20, order="created_at.desc")
    latest_hotspots = _with_hotspot_score(select_rows("hotspots", limit=10, order="created_at.desc"))
    top_hotspots = _select_top_hotspots()
    return {
        "counts": {table: _count_rows(table) for table in TABLES},
        "latest_hotspots": latest_hotspots,
        "top_hotspots": top_hotspots,
        "latest_content": select_rows("content_packages", limit=5, order="created_at.desc"),
        "latest_metrics": select_rows("metrics", limit=5, order="created_at.desc"),
        "latest_strategy_memory": select_rows("strategy_memory", limit=5, order="created_at.desc"),
        "ready_publish_packages_count": len(ready_packages),
        "next_topics_count": len(next_topics),
        "next_topics": next_topics,
    }


def get_strategy_memory(limit: int = 20) -> list[dict[str, Any]]:
    return select_rows("strategy_memory", limit=limit, order="created_at.desc")


def get_ready_packages(limit: int = 20) -> list[dict[str, Any]]:
    return get_ready_publish_packages(limit=limit)


def _render_list(items: list[dict[str, Any]], fields: list[str]) -> str:
    if not items:
        return "<p class='muted'>No data yet.</p>"
    rows = []
    for item in items:
        cells = "".join(f"<td>{escape(str(item.get(field, ''))[:140])}</td>" for field in fields)
        rows.append(f"<tr>{cells}</tr>")
    headers = "".join(f"<th>{escape(field)}</th>" for field in fields)
    return f"<table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def _with_hotspot_score(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in items:
        row = dict(item)
        row["final_hotspot_score"] = row.get("final_hotspot_score") or row.get("heat_score") or 0
        row["source_count"] = row.get("source_count") or 1
        rows.append(row)
    return rows


def _select_top_hotspots() -> list[dict[str, Any]]:
    try:
        return _with_hotspot_score(select_rows("hotspots", limit=10, order="final_hotspot_score.desc"))
    except DatabaseError as exc:
        if "final_hotspot_score" not in str(exc):
            raise
        return _with_hotspot_score(select_rows("hotspots", limit=10, order="heat_score.desc"))


def render_dashboard_html() -> str:
    summary = get_dashboard_summary()
    config = validate_runtime_config("local")
    provider_cards = "".join(
        f"<div class='card'><span>{escape(name)}</span><strong>{escape(str(value))}</strong></div>"
        for name, value in {
            "app_env": config["app_env"],
            "storage": config["enabled_providers"]["storage"],
            "image": config["enabled_providers"]["image"],
            "hotspot": config["enabled_providers"]["hotspot"],
        }.items()
    )
    counts = summary["counts"]
    count_cards = "".join(
        f"<div class='card'><span>{escape(name)}</span><strong>{value}</strong></div>"
        for name, value in counts.items()
    )
    latest_content = _render_list(summary["latest_content"], ["id", "title", "status", "quality_score", "compliance_score"])
    latest_hotspots = _render_list(
        summary["latest_hotspots"],
        ["keyword", "source", "heat_score", "final_hotspot_score", "source_count", "status", "created_at"],
    )
    top_hotspots = _render_list(
        summary["top_hotspots"],
        ["keyword", "source", "heat_score", "final_hotspot_score", "source_count", "status", "created_at"],
    )
    latest_metrics = _render_list(summary["latest_metrics"], ["content_id", "views", "likes", "saves", "orders", "content_score"])
    strategy_memory = _render_list(summary["latest_strategy_memory"], ["strategy_type", "content", "score", "created_at"])
    next_topics = _render_list(summary["next_topics"], ["id", "topic_name", "test_type", "status", "topic_score"])
    ready_packages = _render_list(get_ready_packages(limit=5), ["content_package_id", "title", "asset_urls", "manual_publish_required"])

    return f"""
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>xhs-ai-content-workflow dashboard</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #f7f7f4; color: #242424; }}
    header {{ padding: 28px 36px; background: #242424; color: white; }}
    main {{ padding: 28px 36px 56px; max-width: 1180px; margin: 0 auto; }}
    h1 {{ margin: 0 0 8px; font-size: 28px; }}
    h2 {{ margin-top: 34px; font-size: 20px; }}
    .muted {{ color: #6b6b63; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }}
    .card {{ background: white; border: 1px solid #e4e1d8; border-radius: 8px; padding: 14px 16px; }}
    .card span {{ display: block; color: #666; font-size: 13px; }}
    .card strong {{ display: block; font-size: 28px; margin-top: 8px; }}
    table {{ width: 100%; border-collapse: collapse; background: white; border: 1px solid #e4e1d8; border-radius: 8px; overflow: hidden; }}
    th, td {{ padding: 10px 12px; border-bottom: 1px solid #ece8df; text-align: left; vertical-align: top; font-size: 13px; }}
    th {{ background: #efede7; font-weight: 650; }}
    code {{ background: #efede7; padding: 2px 5px; border-radius: 4px; }}
    .links a {{ display: inline-block; margin: 0 12px 8px 0; color: #77512a; }}
  </style>
</head>
<body>
  <header>
    <h1>xhs-ai-content-workflow</h1>
    <div>Local demo dashboard. Do not expose publicly without auth.</div>
  </header>
  <main>
    <h2>Deployment Status</h2>
    <section class="grid">{provider_cards}</section>
    <p class="muted">Config check: <a href="/config/check?mode=local">local</a> · <a href="/config/check?mode=production">production</a>. Local dashboard should not be publicly exposed without auth.</p>
    <section class="grid">{count_cards}</section>
    <p class="muted">Ready packages: <strong>{summary["ready_publish_packages_count"]}</strong> · Next topics: <strong>{summary["next_topics_count"]}</strong></p>
    <h2>Top Hotspots</h2>{top_hotspots}
    <h2>Latest Hotspots</h2>{latest_hotspots}
    <h2>Ready Publish Packages</h2>{ready_packages}
    <h2>Latest Metrics</h2>{latest_metrics}
    <h2>Strategy Memory</h2>{strategy_memory}
    <h2>Next Topics</h2>{next_topics}
    <h2>Latest Content</h2>{latest_content}
    <h2>API Links</h2>
    <p class="links">
      <a href="/health">/health</a>
      <a href="/dashboard/summary">/dashboard/summary</a>
      <a href="/dashboard/strategy-memory">/dashboard/strategy-memory</a>
      <a href="/dashboard/ready-packages">/dashboard/ready-packages</a>
      <a href="/docs">/docs</a>
    </p>
    <h2>Demo Commands</h2>
    <p><code>make run</code> in terminal 1, then <code>make demo</code> in terminal 2.</p>
  </main>
</body>
</html>
"""
