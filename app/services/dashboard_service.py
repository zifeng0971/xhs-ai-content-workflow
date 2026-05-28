from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from html import escape
from typing import Any

from app.config import get_settings
from app.config_validation import validate_runtime_config
from app.db import DatabaseError, select_rows
from app.services.publish_service import get_ready_publish_packages
from app.services.quiz_generation_runner import QUIZ_DOMAINS, active_quiz_generation_job_count, list_quiz_generation_jobs
from app.services.quiz_product_service import list_quiz_products


TABLES = ["raw_hotspots", "hotspots", "topics", "content_packages", "assets", "posts", "metrics", "strategy_memory"]
APP_VERSION = "dashboard-local-2026-05-23"
STARTED_AT = datetime.now(UTC).isoformat()


def _count_rows(table: str) -> int:
    try:
        return len(select_rows(table, limit=1000))
    except Exception:
        return 0


def get_dashboard_summary(
    provider: str | None = None,
    min_score: float | None = None,
    category: str | None = None,
    show_archived: bool = False,
) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=8) as executor:
        raw_future = executor.submit(_select_latest_raw_hotspot_rows, provider)
        hotspot_future = executor.submit(_safe_select_rows, "hotspots", limit=1000, order="created_at.desc")
        topics_future = executor.submit(
            _safe_select_rows,
            "topics",
            filters={"status": "eq.ready_to_generate"},
            limit=20,
            order="created_at.desc",
        )
        content_future = executor.submit(_safe_select_rows, "content_packages", limit=5, order="created_at.desc")
        quiz_future = executor.submit(_safe_quiz_products, 20, show_archived)
        metrics_future = executor.submit(_safe_select_rows, "metrics", limit=5, order="created_at.desc")
        strategy_future = executor.submit(_safe_select_rows, "strategy_memory", limit=5, order="created_at.desc")
        ready_future = executor.submit(_safe_ready_packages, 20)

        raw_items = raw_future.result()
        hotspot_rows = hotspot_future.result()
        next_topics = topics_future.result()
        latest_content = content_future.result()
        quiz_products = quiz_future.result()
        latest_metrics = metrics_future.result()
        latest_strategy_memory = strategy_future.result()
        ready_packages = ready_future.result()

    hotspot_pool = _filter_hotspots(
        _with_hotspot_score(hotspot_rows),
        min_score=min_score,
        category=category,
    )
    latest_raw_hotspots = _filter_raw_hotspots(
        _with_raw_hotspot_status(raw_items, hotspot_pool),
        min_score=min_score,
        category=category,
    )
    latest_hotspots = hotspot_pool[:10]
    top_hotspots = sorted(
        hotspot_pool,
        key=lambda item: float(item.get("final_hotspot_score") or item.get("heat_score") or 0),
        reverse=True,
    )[:10]
    return {
        "counts": {
            "raw_hotspots": len(raw_items),
            "hotspots": len(hotspot_pool),
            "topics": len(next_topics),
            "content_packages": len(latest_content),
            "assets": 0,
            "posts": 0,
            "metrics": len(latest_metrics),
            "strategy_memory": len(latest_strategy_memory),
        },
        "latest_raw_hotspots": latest_raw_hotspots,
        "latest_hotspots": latest_hotspots,
        "top_hotspots": top_hotspots,
        "latest_content": latest_content,
        "latest_metrics": latest_metrics,
        "latest_strategy_memory": latest_strategy_memory,
        "ready_publish_packages": ready_packages,
        "quiz_products": quiz_products,
        "generation_jobs": list_quiz_generation_jobs(limit=10),
        "active_jobs_count": active_quiz_generation_job_count(),
        "ready_publish_packages_count": len(ready_packages),
        "next_topics_count": len(next_topics),
        "next_topics": next_topics,
    }


def get_strategy_memory(limit: int = 20) -> list[dict[str, Any]]:
    return select_rows("strategy_memory", limit=limit, order="created_at.desc")


def get_ready_packages(limit: int = 20) -> list[dict[str, Any]]:
    return get_ready_publish_packages(limit=limit)


def _safe_select_rows(
    table: str,
    filters: dict[str, str] | None = None,
    limit: int | None = None,
    order: str = "created_at.asc",
) -> list[dict[str, Any]]:
    try:
        return select_rows(table, filters=filters, limit=limit, order=order)
    except Exception:
        return []


def _safe_ready_packages(limit: int = 20) -> list[dict[str, Any]]:
    try:
        return get_ready_publish_packages(limit=limit)
    except Exception:
        return []


def _safe_quiz_products(limit: int = 20, show_archived: bool = False) -> list[dict[str, Any]]:
    try:
        return list_quiz_products(limit=limit, show_archived=show_archived)
    except Exception:
        return []


def _select_latest_raw_hotspot_rows(provider: str | None = None) -> list[dict[str, Any]]:
    filters = {"provider": f"eq.{provider}"} if provider else None
    return _safe_select_rows("raw_hotspots", filters=filters, limit=20, order="collected_at.desc")


def _filter_hotspots(
    items: list[dict[str, Any]],
    min_score: float | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    rows = items
    if min_score is not None:
        rows = [row for row in rows if float(row.get("final_hotspot_score") or row.get("heat_score") or 0) >= min_score]
    if category:
        normalized = category.strip().lower()
        rows = [row for row in rows if str(row.get("category") or "").strip().lower() == normalized]
    return rows


def _filter_raw_hotspots(
    items: list[dict[str, Any]],
    min_score: float | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    rows = items
    if min_score is not None:
        rows = [row for row in rows if float(row.get("score") or 0) >= min_score]
    if category:
        normalized = category.strip().lower()
        rows = [row for row in rows if str(row.get("category") or "").strip().lower() == normalized]
    return rows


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


def _with_raw_hotspot_status(items: list[dict[str, Any]], hotspots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in items:
        row = dict(item)
        title = row.get("raw_title") or row.get("source_keyword") or ""
        related = _find_related_hotspot(row, title, hotspots)
        row["category"] = related.get("category", "") if related else ""
        row["score"] = related.get("final_hotspot_score", "") if related else ""
        row["generated"] = "yes" if related else "no"
        row["raw_payload_json"] = row.get("raw_payload_json") or {}
        row["raw_payload_preview"] = _payload_preview(row["raw_payload_json"])
        rows.append(row)
    return rows


def _find_related_hotspot(raw: dict[str, Any], title: str, hotspots: list[dict[str, Any]]) -> dict[str, Any] | None:
    raw_id = raw.get("id")
    source_id = raw.get("source_id")
    source_url = raw.get("source_url")
    keyword = raw.get("source_keyword") or title
    for hotspot in hotspots:
        detail = hotspot.get("source_detail") or {}
        if raw_id and detail.get("raw_hotspot_id") == raw_id:
            return hotspot
        if source_id and detail.get("source_id") == source_id:
            return hotspot
        if source_url and detail.get("source_url") == source_url:
            return hotspot
        if title and hotspot.get("raw_title") == title:
            return hotspot
        if keyword and hotspot.get("keyword") == keyword:
            return hotspot
    return None


def _payload_preview(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    keys = [
        "note_id",
        "type",
        "title",
        "desc",
        "nickname",
        "liked_count",
        "collected_count",
        "comment_count",
        "share_count",
    ]
    preview = {key: payload.get(key) for key in keys if payload.get(key) not in (None, "")}
    return str(preview)[:500]


def _select_top_hotspots() -> list[dict[str, Any]]:
    try:
        return _with_hotspot_score(select_rows("hotspots", limit=10, order="final_hotspot_score.desc"))
    except DatabaseError as exc:
        if "final_hotspot_score" not in str(exc):
            return []
        return _with_hotspot_score(select_rows("hotspots", limit=10, order="heat_score.desc"))
    except Exception:
        return []


def render_dashboard_html(
    provider: str | None = None,
    min_score: float | None = None,
    category: str | None = None,
    show_archived: bool = False,
) -> str:
    summary = get_dashboard_summary(provider, min_score=min_score, category=category, show_archived=show_archived)
    config = validate_runtime_config("local")
    counts = summary["counts"]
    quiz_product_count = len(summary["quiz_products"])
    access_code_count = sum(int(product.get("access_code_count") or 0) for product in summary["quiz_products"])
    quiz_session_count = sum(int(product.get("session_count") or 0) for product in summary["quiz_products"])
    summary_cards = _render_summary_cards(
        [
            ("Raw Hotspots", counts.get("raw_hotspots", 0), "Collected source notes"),
            ("Scored Hotspots", counts.get("hotspots", 0), "Ready for product generation"),
            ("Quiz Products", quiz_product_count, "Generated paid test products"),
            ("Active Jobs", summary.get("active_jobs_count", 0), "Running generation work"),
            ("Quiz Sessions", quiz_session_count, "Started customer sessions"),
            ("Access Codes", access_code_count, "Fulfillment codes issued"),
            ("Latest Generated", _latest_generated(summary["quiz_products"]), "Most recent quiz product"),
        ]
    )
    provider_chips = _render_provider_chips(provider, min_score, category)
    latest_content = _render_list(summary["latest_content"], ["id", "title", "status", "quality_score", "compliance_score"])
    latest_hotspots = _render_list(
        summary["latest_hotspots"],
        ["keyword", "source", "heat_score", "final_hotspot_score", "source_count", "status", "created_at"],
    )
    latest_raw_hotspots = _render_raw_hotspot_cards(summary["latest_raw_hotspots"])
    top_hotspots = _render_list(
        summary["top_hotspots"],
        ["keyword", "source", "heat_score", "final_hotspot_score", "source_count", "status", "created_at"],
    )
    latest_metrics = _render_list(summary["latest_metrics"], ["content_id", "views", "likes", "saves", "orders", "content_score"])
    strategy_memory = _render_list(summary["latest_strategy_memory"], ["strategy_type", "content", "score", "created_at"])
    next_topics = _render_list(summary["next_topics"], ["id", "topic_name", "test_type", "status", "topic_score"])
    ready_packages = _render_list(summary["ready_publish_packages"], ["content_package_id", "title", "asset_urls", "manual_publish_required"])
    quiz_products = _render_quiz_products(summary["quiz_products"], show_archived=show_archived)
    manual_generation = _render_manual_quiz_generation_panel()
    theme_ideas = _render_theme_ideas_panel()
    generation_jobs = _render_generation_jobs_panel(summary.get("generation_jobs") or [])
    recent_sessions = _render_recent_sessions(summary["quiz_products"])
    quiz_generation_actions = _render_quiz_generation_actions(summary["top_hotspots"][:5])
    debug_badge = _render_debug_badge()
    debug_metadata = _render_debug_metadata(
        top_hotspots=top_hotspots,
        quiz_generation_actions=quiz_generation_actions,
        latest_hotspots=latest_hotspots,
        ready_packages=ready_packages,
        latest_metrics=latest_metrics,
        strategy_memory=strategy_memory,
        next_topics=next_topics,
        latest_content=latest_content,
    )

    return f"""
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>xhs-ai-content-workflow dashboard</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #f5f7fb; color: #172033; }}
    header {{ padding: 30px 36px; background: linear-gradient(135deg, #101828, #26364f); color: white; }}
    main {{ padding: 28px 36px 56px; max-width: 1280px; margin: 0 auto; }}
    h1 {{ margin: 0 0 8px; font-size: 30px; letter-spacing: 0; }}
    h2 {{ margin: 0; font-size: 20px; }}
    h3 {{ margin: 18px 0 10px; font-size: 16px; }}
    a {{ color: #1d4ed8; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .muted {{ color: #667085; }}
    .topline {{ display: flex; justify-content: space-between; gap: 16px; align-items: flex-end; flex-wrap: wrap; }}
    .env {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .pill, .badge {{ display: inline-flex; align-items: center; gap: 6px; border-radius: 999px; padding: 6px 10px; font-size: 12px; font-weight: 700; }}
    .pill {{ background: rgba(255,255,255,.12); color: white; border: 1px solid rgba(255,255,255,.2); }}
    .badge {{ background: #eef4ff; color: #1d4ed8; }}
    .badge.ok {{ background: #ecfdf3; color: #027a48; }}
    .badge.warn {{ background: #fff7ed; color: #c2410c; }}
    .dashboard-section {{ margin-bottom: 32px; min-width: 0; }}
    .summary-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 16px; margin-top: -18px; }}
    .summary-card, .panel, .quiz-card, .raw-card, .job-card, .idea-card {{ background: rgba(255,255,255,.96); border: 1px solid #e4e7ec; border-radius: 14px; box-shadow: 0 10px 28px rgba(16,24,40,.06); overflow: hidden; word-break: break-word; min-width: 0; }}
    .summary-card {{ padding: 16px; min-height: 108px; }}
    .summary-card span {{ display: block; color: #667085; font-size: 12px; font-weight: 700; }}
    .summary-card strong {{ display: block; font-size: 28px; margin: 8px 0 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .summary-card.latest strong {{ font-size: 14px; line-height: 1.35; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .summary-card em {{ color: #98a2b3; font-size: 12px; font-style: normal; }}
    .panel {{ padding: 18px; }}
    .filters {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }}
    .config-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 16px; }}
    .quiz-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 18px; align-items: stretch; }}
    .quiz-card {{ padding: 18px; display: flex; flex-direction: column; gap: 16px; min-height: 560px; }}
    .quiz-head {{ display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }}
    .quiz-head > div {{ min-width: 0; }}
    .quiz-title {{ font-size: 17px; font-weight: 800; line-height: 1.35; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
    .slug {{ color: #667085; font-size: 12px; word-break: break-all; }}
    .metric-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(92px, 1fr)); gap: 10px; }}
    .metric {{ background: #f8fafc; border: 1px solid #eef2f7; border-radius: 10px; padding: 10px; min-width: 0; overflow: hidden; }}
    .metric span {{ display: block; color: #667085; font-size: 11px; }}
    .metric strong {{ display: block; margin-top: 4px; font-size: 16px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .actions {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }}
    button, .button {{ border: 0; border-radius: 10px; padding: 9px 11px; font-weight: 750; cursor: pointer; font-size: 13px; display: inline-block; }}
    .button.primary, button.primary {{ background: #1d4ed8; color: white; }}
    .button.secondary, button.secondary {{ background: #eef4ff; color: #1d4ed8; }}
    pre {{ white-space: pre-wrap; word-break: break-word; margin: 0; background: #0f172a; color: #e5e7eb; border-radius: 12px; padding: 12px; font-size: 12px; line-height: 1.5; max-height: 180px; overflow: auto; }}
    .log-preview {{ max-height: 132px; }}
    .raw-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 18px; }}
    .manual-grid {{ display: grid; grid-template-columns: repeat(2, minmax(220px, 1fr)); gap: 16px; }}
    .section-title {{ display: flex; justify-content: space-between; gap: 12px; align-items: center; margin: 0 0 16px; min-width: 0; }}
    .section-title h2 {{ margin: 0; }}
    .section-actions {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .job-list, .idea-grid {{ display: grid; gap: 16px; }}
    .idea-grid {{ grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); }}
    .idea-card, .job-card {{ padding: 14px; }}
    .job-card {{ display: grid; gap: 12px; }}
    details {{ border: 1px solid #eef2f7; border-radius: 12px; padding: 10px 12px; background: #fbfcfe; overflow: hidden; min-width: 0; }}
    details.collapsible-section {{ padding: 14px 16px; background: rgba(255,255,255,.96); box-shadow: 0 10px 28px rgba(16,24,40,.05); margin-bottom: 32px; }}
    details summary {{ cursor: pointer; font-weight: 750; color: #344054; }}
    .question-list, .profile-list {{ display: grid; gap: 8px; margin-top: 10px; }}
    .compact-row {{ color: #475467; font-size: 13px; line-height: 1.45; }}
    .manual-field {{ display: grid; gap: 6px; font-size: 13px; font-weight: 750; color: #344054; }}
    .manual-field input, .manual-field select {{ width: 100%; border: 1px solid #d0d5dd; border-radius: 10px; padding: 10px 11px; font-size: 14px; }}
    .check-row {{ display: flex; flex-wrap: wrap; gap: 14px; margin: 14px 0; }}
    .check-row label {{ display: inline-flex; align-items: center; gap: 7px; font-size: 13px; color: #344054; }}
    .status-line {{ margin-top: 12px; color: #344054; font-size: 13px; }}
    .result-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; margin-top: 12px; }}
    .result-cell {{ background: #f8fafc; border: 1px solid #eef2f7; border-radius: 10px; padding: 9px; font-size: 12px; min-width: 0; overflow: hidden; }}
    .result-cell span {{ display: block; color: #667085; margin-bottom: 4px; }}
    .result-cell strong {{ word-break: break-word; overflow: hidden; text-overflow: ellipsis; }}
    .raw-card {{ padding: 16px; }}
    .raw-title {{ font-weight: 800; line-height: 1.4; margin: 10px 0; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
    .raw-meta {{ display: grid; gap: 6px; color: #667085; font-size: 12px; }}
    .payload {{ background: #f8fafc; border: 1px solid #eef2f7; border-radius: 12px; padding: 10px; margin-top: 12px; color: #475467; font-size: 12px; word-break: break-word; }}
    .debug-badge {{ margin-top: 16px; display: flex; gap: 8px; flex-wrap: wrap; font-size: 11px; color: #d0d5dd; }}
    .debug-badge span {{ border: 1px solid rgba(255,255,255,.22); border-radius: 999px; padding: 5px 8px; background: rgba(255,255,255,.08); }}
    table {{ width: 100%; border-collapse: collapse; background: white; border: 1px solid #e4e7ec; border-radius: 14px; overflow: hidden; box-shadow: 0 10px 28px rgba(16,24,40,.05); }}
    th, td {{ padding: 11px 12px; border-bottom: 1px solid #eef2f7; text-align: left; vertical-align: top; font-size: 13px; }}
    th {{ background: #f8fafc; font-weight: 750; color: #344054; }}
    code {{ background: #eef2f7; padding: 2px 6px; border-radius: 6px; }}
    .links a {{ display: inline-block; margin: 0 12px 8px 0; }}
    @media (max-width: 900px) {{
      header, main {{ padding-left: 18px; padding-right: 18px; }}
      .summary-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); margin-top: 16px; }}
      .metric-grid {{ grid-template-columns: repeat(2, 1fr); }}
      .manual-grid {{ grid-template-columns: 1fr; }}
      .quiz-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <header>
    <div class="topline">
      <div>
        <h1>AI Content Workflow</h1>
        <div>Hotspot discovery, quiz product generation, fulfillment, and session analytics.</div>
      </div>
      <div class="env">
        <span class="pill">env {escape(str(config["app_env"]))}</span>
        <span class="pill">storage {escape(str(config["enabled_providers"]["storage"]))}</span>
        <span class="pill">image {escape(str(config["enabled_providers"]["image"]))}</span>
        <span class="pill">hotspot {escape(str(config["enabled_providers"]["hotspot"]))}</span>
      </div>
    </div>
    {debug_badge}
  </header>
  <main>
    <section class="dashboard-section">
      <div class="section-title"><h2>Overview</h2></div>
      <div class="summary-grid">{summary_cards}</div>
    </section>
    <section class="dashboard-section panel">
      <div class="filters">
        <strong>Filters</strong>
        {provider_chips}
        <a href="/dashboard/summary?provider={escape(provider or 'mediacrawler_xhs')}">JSON summary</a>
        <a href="/config/check?mode=local">Config check</a>
      </div>
    </section>
    {manual_generation}
    {theme_ideas}
    {generation_jobs}
    {quiz_products}
    {latest_raw_hotspots}
    {recent_sessions}
    {debug_metadata}
    <section class="dashboard-section panel"><div class="section-title"><h2>API Links</h2></div>
    <p class="links">
      <a href="/health">/health</a>
      <a href="/dashboard/summary">/dashboard/summary</a>
      <a href="/dashboard/strategy-memory">/dashboard/strategy-memory</a>
      <a href="/dashboard/ready-packages">/dashboard/ready-packages</a>
      <a href="/docs">/docs</a>
    </p>
    <h3>Demo Commands</h3>
    <p><code>make run</code> in terminal 1, then <code>make demo</code> in terminal 2.</p>
    </section>
  </main>
</body>
</html>
"""


def _render_debug_badge() -> str:
    current_port = os.environ.get("CURRENT_PORT") or os.environ.get("PORT") or "8001"
    return (
        "<div class='debug-badge'>"
        f"<span>app_version {escape(APP_VERSION)}</span>"
        f"<span>process_id {os.getpid()}</span>"
        f"<span>started_at {escape(STARTED_AT)}</span>"
        f"<span>current_port {escape(str(current_port))}</span>"
        "</div>"
    )


def _latest_generated(products: list[dict[str, Any]]) -> str:
    if not products:
        return "None"
    return str(products[0].get("created_at") or products[0].get("title") or "-")[:18]


def _render_generation_jobs_panel(jobs: list[dict[str, Any]]) -> str:
    visible_jobs = jobs[:3]
    hidden_count = max(0, len(jobs) - len(visible_jobs))
    if not jobs:
        body = "<p class='muted' id='manualQuizEmptyState'>No job yet.</p>"
    else:
        body = "<div class='job-list'>" + "".join(_render_job_card(job) for job in visible_jobs) + "</div>"
        if hidden_count:
            body += f"<details><summary>Show more jobs ({hidden_count})</summary><div class='job-list'>" + "".join(_render_job_card(job) for job in jobs[3:]) + "</div></details>"
    return f"""
    <section class="dashboard-section panel" id="generation-jobs">
      <div class="section-title"><h2>Generation Jobs</h2><div class="section-actions"><span class="badge">latest 3</span><span class="badge">polls every 2s</span><button class="secondary" type="button" onclick="collapseAllDetails()">Collapse all</button></div></div>
      <div id="manualQuizJobList">{body}</div>
    </section>
    """


def _render_job_card(job: dict[str, Any]) -> str:
    logs_list = [str(item) for item in (job.get("logs") or [])]
    recent_logs = "\n".join(logs_list[-8:]) or "queued"
    logs = "\n".join(logs_list) or "queued"
    artifacts = job.get("artifacts") or []
    artifact_preview = _json_preview(
        [
            {
                "stage": item.get("stage"),
                "agent": item.get("agent"),
                "source": item.get("source"),
                "success": item.get("success"),
                "validation_errors": item.get("validation_errors") or [],
            }
            for item in artifacts
        ]
    )
    return (
        "<article class='job-card'>"
        f"<div class='quiz-head'><strong>{escape(str(job.get('job_id') or ''))}</strong><span class='badge'>{escape(str(job.get('status') or 'queued'))}</span></div>"
        "<div class='result-grid'>"
        f"<div class='result-cell'><span>mode</span><strong>{escape(str(job.get('generation_mode') or 'preview'))}</strong></div>"
        f"<div class='result-cell'><span>actual_model</span><strong>{escape(str(job.get('actual_model') or ''))}</strong></div>"
        f"<div class='result-cell'><span>current_stage</span><strong>{escape(str(job.get('current_stage') or job.get('progress_stage') or 'queued'))}</strong></div>"
        f"<div class='result-cell'><span>current_item</span><strong>{escape(str(job.get('current_item') or ''))}</strong></div>"
        f"<div class='result-cell'><span>elapsed_seconds</span><strong>{escape(str(job.get('elapsed_seconds') or 0))}</strong></div>"
        f"<div class='result-cell'><span>timeout_seconds</span><strong>{escape(str(job.get('timeout_seconds') or ''))}</strong></div>"
        f"<div class='result-cell'><span>degraded</span><strong>{escape(str(bool(job.get('degraded', False))))}</strong></div>"
        f"<div class='result-cell'><span>progress</span><strong>{escape(str(job.get('estimated_progress') or 0))}%</strong></div>"
        f"<div class='result-cell'><span>artifacts</span><strong>{escape(str(len(artifacts)))}</strong></div>"
        f"<div class='result-cell'><span>created_at</span><strong>{escape(str(job.get('created_at') or job.get('started_at') or ''))}</strong></div>"
        f"<div class='result-cell'><span>error</span><strong>{escape(str(job.get('error_message') or ''))}</strong></div>"
        "</div>"
        f"<div class='actions'><button class='secondary' type='button' onclick=\"cancelManualQuizJob('{escape(str(job.get('job_id') or ''))}')\" {'disabled' if job.get('status') not in {'queued', 'running'} else ''}>Cancel</button></div>"
        f"<pre class='log-preview'>{escape(recent_logs)}</pre>"
        f"<details><summary>Show full logs</summary><pre>{escape(logs)}</pre></details>"
        f"<details><summary>Artifacts</summary><pre>{escape(artifact_preview)}</pre></details>"
        "</article>"
    )


def _render_theme_ideas_panel() -> str:
    domain_options = "".join(f"<option value='{escape(domain)}'>{escape(domain)}</option>" for domain in QUIZ_DOMAINS)
    return f"""
    <section class="dashboard-section panel" id="theme-ideas">
      <div class="section-title"><h2>Theme Ideas / Topic Discovery</h2><span class="badge">Theme Discovery Agent</span></div>
      <div class="manual-grid">
        <label class="manual-field">Domain
          <select id="themeIdeaDomain"><option value="">mixed</option>{domain_options}</select>
        </label>
        <label class="manual-field">Keyword
          <input id="themeIdeaKeyword" placeholder="optional keyword">
        </label>
      </div>
      <div class="actions" style="margin-top:12px">
        <button class="secondary" type="button" onclick="generateThemeIdeas()">Generate Theme Ideas</button>
      </div>
      <div id="themeIdeasResult" class="idea-grid" style="margin-top:12px"></div>
    </section>
    """


def _render_manual_quiz_generation_panel() -> str:
    settings = get_settings()
    domain_options = "".join(
        f"<option value='{escape(domain)}' {'selected' if domain == 'pet' else ''}>{escape(domain)}</option>"
        for domain in QUIZ_DOMAINS
    )
    config_items = {
        "QUIZ_GENERATION_DEFAULT_MODE": getattr(settings, "quiz_generation_default_mode", "preview"),
        "QUIZ_GENERATION_MODEL": settings.quiz_generation_model,
        "QUIZ_PREVIEW_MODEL": getattr(settings, "quiz_preview_model", "deepseek-v4-flash"),
        "QUIZ_FINAL_MODEL": getattr(settings, "quiz_final_model", "deepseek-v4-pro"),
        "DEEPSEEK_USE_STREAMING": settings.deepseek_use_streaming,
        "DEEPSEEK_USE_RESPONSE_FORMAT": settings.deepseek_use_response_format,
        "DEEPSEEK_THINKING_ENABLED": settings.deepseek_thinking_enabled,
        "DEEPSEEK_REASONING_EFFORT": settings.deepseek_reasoning_effort or "none",
        "LLM_STAGE_TIMEOUT_SECONDS": getattr(settings, "llm_stage_timeout_seconds", 90),
        "LLM_STAGE_MAX_RETRIES": getattr(settings, "llm_stage_max_retries", 1),
        "DEEPSEEK_REQUEST_RETRY_COUNT": settings.deepseek_request_retry_count,
        "QUIZ_PREVIEW_JOB_TIMEOUT_SECONDS": getattr(settings, "quiz_preview_job_timeout_seconds", 300),
        "QUIZ_FINAL_JOB_TIMEOUT_SECONDS": getattr(settings, "quiz_final_job_timeout_seconds", 1200),
        "RESULT_PROFILE_TIMEOUT_SECONDS": getattr(settings, "result_profile_timeout_seconds", 90),
        "RESULT_PROFILE_MAX_RETRIES": getattr(settings, "result_profile_max_retries", 1),
        "QUIZ_GENERATION_MAX_TOKENS": settings.quiz_generation_max_tokens or "",
    }
    config_cells = "".join(
        "<div class='result-cell'>"
        f"<span>{escape(key)}</span><strong>{escape(str(value))}</strong>"
        "</div>"
        for key, value in config_items.items()
    )
    return f"""
    <section class="dashboard-section panel" id="manual-quiz-generation">
      <h2>Manual Quiz Generation</h2>
      <div class="config-grid">{config_cells}</div>
      <form id="manualQuizForm">
        <div class="manual-grid">
          <label class="manual-field">Title
            <input name="title" value="如果狗狗会写日记，它会怎么描述你" required>
          </label>
          <label class="manual-field">Keyword
            <input name="keyword" value="宠物 狗狗 拟人">
          </label>
          <label class="manual-field">Domain
            <select name="quiz_domain">{domain_options}</select>
          </label>
          <label class="manual-field">Tone
            <select name="quiz_tone">
              <option value="cute_pet" selected>cute_pet</option>
              <option value="gentle_insight">gentle_insight</option>
              <option value="meme_profile">meme_profile</option>
              <option value="cyber_fortune">cyber_fortune</option>
              <option value="lifestyle_editorial">lifestyle_editorial</option>
            </select>
          </label>
          <label class="manual-field">Mode
            <select name="generation_mode">
              <option value="preview" selected>preview</option>
              <option value="final">final</option>
            </select>
          </label>
        </div>
        <div class="check-row">
          <label><input type="checkbox" name="use_llm" checked> Use LLM</label>
          <label><input type="checkbox" name="force_regenerate" checked> Force regenerate</label>
          <label><input type="checkbox" name="local_hotspot" checked> Local hotspot</label>
          <label><input type="checkbox" name="allow_fallback"> Allow fallback</label>
        </div>
        <div class="actions">
          <button class="primary" type="submit" id="manualGenerateButton">Generate Quiz</button>
          <button class="secondary" type="button" id="hotspotGenerateButton" onclick="generateQuizFromRandomHotspot()">Generate from Hotspot</button>
          <button class="secondary" type="button" onclick="manualQuizFillRegenerate()">Regenerate</button>
          <button class="secondary" type="button" onclick="clearManualQuizForm()">Clear Form</button>
          <button class="secondary" type="button" onclick="manualQuizFillRegenerate()">Regenerate Selected Product</button>
        </div>
      </form>
      <div class="status-line" id="manualQuizStatus">Idle</div>
      <pre id="manualQuizLogs" class="log-preview">No job yet.</pre>
      <details><summary>Show full logs</summary><pre id="manualQuizFullLogs">No job yet.</pre></details>
      <div id="manualQuizResult"></div>
    </section>
    <script>
      const manualQuizForm = document.getElementById('manualQuizForm');
      const manualQuizStatus = document.getElementById('manualQuizStatus');
      const manualQuizLogs = document.getElementById('manualQuizLogs');
      const manualQuizFullLogs = document.getElementById('manualQuizFullLogs');
      const manualQuizResult = document.getElementById('manualQuizResult');
      const manualGenerateButton = document.getElementById('manualGenerateButton');
      const hotspotGenerateButton = document.getElementById('hotspotGenerateButton');

      function manualQuizFillRegenerate() {{
        manualQuizForm.force_regenerate.checked = true;
        manualQuizForm.requestSubmit();
      }}

      function clearManualQuizForm() {{
        manualQuizForm.title.value = '';
        manualQuizForm.keyword.value = '';
        manualQuizForm.quiz_domain.value = 'custom';
        manualQuizForm.quiz_tone.value = 'gentle_insight';
      }}

      function fillManualQuizFromTheme(title, domain, tone, keyword) {{
        manualQuizForm.title.value = title || '';
        manualQuizForm.keyword.value = keyword || title || '';
        manualQuizForm.quiz_domain.value = domain || 'custom';
        manualQuizForm.quiz_tone.value = tone || 'gentle_insight';
        document.getElementById('manual-quiz-generation')?.scrollIntoView({{behavior: 'smooth', block: 'start'}});
      }}

      function manualQuizPayload(sourceMode = 'manual') {{
        const data = new FormData(manualQuizForm);
        const useHotspot = sourceMode === 'hotspot';
        return {{
          title: useHotspot ? '' : String(data.get('title') || ''),
          keyword: useHotspot ? '' : String(data.get('keyword') || ''),
          quiz_domain: useHotspot ? '' : String(data.get('quiz_domain') || 'custom'),
          quiz_tone: useHotspot ? '' : String(data.get('quiz_tone') || ''),
          generation_mode: String(data.get('generation_mode') || 'preview'),
          source_mode: sourceMode,
          use_llm: manualQuizForm.use_llm.checked,
          force_regenerate: manualQuizForm.force_regenerate.checked,
          local_hotspot: useHotspot ? false : manualQuizForm.local_hotspot.checked,
          allow_fallback: manualQuizForm.allow_fallback.checked
        }};
      }}

      async function startManualQuizGeneration(payload, button) {{
        const activeButton = button || manualGenerateButton;
        activeButton.disabled = true;
        activeButton.textContent = payload.source_mode === 'hotspot' ? 'Picking hotspot...' : 'Generating...';
        manualGenerateButton.disabled = true;
        if (hotspotGenerateButton) hotspotGenerateButton.disabled = true;
        manualQuizStatus.textContent = payload.source_mode === 'hotspot' ? 'Picking a hotspot and starting generation...' : 'Starting generation...';
        updateManualLogs([]);
        manualQuizResult.innerHTML = '';
        try {{
          const response = await fetch('/dashboard/api/quiz-generation/start', {{
            method: 'POST',
            headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify(payload)
          }});
          const responsePayload = await response.json();
          const data = responsePayload.data || responsePayload;
          if (!response.ok || data.ok === false) {{
            throw new Error(responsePayload.error || data.error_message || 'Failed to start generation.');
          }}
          manualQuizStatus.textContent = `Status: running · job_id: ${{data.job_id}}`;
          renderRunningJob({{job_id: data.job_id, status: data.status || 'queued', generation_mode: payload.generation_mode || 'preview', current_stage: 'queued', elapsed_seconds: 0, estimated_progress: 0, created_at: new Date().toISOString(), logs: ['queued']}});
          pollManualQuizJob(data.job_id);
        }} catch (error) {{
          manualGenerateButton.disabled = false;
          if (hotspotGenerateButton) hotspotGenerateButton.disabled = false;
          manualGenerateButton.textContent = 'Generate Quiz';
          if (hotspotGenerateButton) hotspotGenerateButton.textContent = 'Generate from Hotspot';
          manualQuizStatus.textContent = 'Failed to start generation.';
          updateManualLogs([String(error)]);
        }}
      }}

      function generateQuizFromRandomHotspot() {{
        startManualQuizGeneration(manualQuizPayload('hotspot'), hotspotGenerateButton);
      }}

      async function pollManualQuizJob(jobId) {{
        const response = await fetch(`/dashboard/api/quiz-generation/${{jobId}}`);
        const payload = await response.json();
        const job = payload.data || payload;
        manualQuizStatus.textContent = `Status: ${{job.status}} · Mode: ${{job.generation_mode || 'preview'}} · Stage: ${{job.progress_stage || ''}} · Progress: ${{job.estimated_progress || 0}}%`;
        updateManualLogs(job.logs || []);
        renderRunningJob(job);
        if (job.status === 'running' || job.status === 'queued') {{
          window.setTimeout(() => pollManualQuizJob(jobId), 2000);
          return;
        }}
        manualGenerateButton.disabled = false;
        manualGenerateButton.textContent = 'Generate Quiz';
        if (hotspotGenerateButton) {{
          hotspotGenerateButton.disabled = false;
          hotspotGenerateButton.textContent = 'Generate from Hotspot';
        }}
        if (job.status === 'success') {{
          renderManualQuizResult(job.result || {{}});
        }} else {{
          manualQuizResult.innerHTML = `<pre>${{escapeHtml(job.error_message || 'Generation failed.')}}</pre>`;
        }}
      }}

      function updateManualLogs(logs) {{
        const items = Array.isArray(logs) ? logs : [];
        manualQuizLogs.textContent = items.slice(-8).join('\\n') || 'No recent logs.';
        manualQuizFullLogs.textContent = items.join('\\n') || 'No job yet.';
      }}

      function renderRunningJob(job) {{
        const list = document.getElementById('manualQuizJobList');
        if (!list || !job) return;
        list.innerHTML = `<article class="job-card">
          <div class="quiz-head"><strong>${{escapeHtml(job.job_id || '')}}</strong><span class="badge">${{escapeHtml(job.status || 'queued')}}</span></div>
          <div class="result-grid">
            ${{resultCell('mode', job.generation_mode || 'preview')}}
            ${{resultCell('actual_model', job.actual_model || '')}}
            ${{resultCell('current_stage', job.current_stage || job.progress_stage || 'queued')}}
            ${{resultCell('current_item', job.current_item || '')}}
            ${{resultCell('elapsed_seconds', job.elapsed_seconds || 0)}}
            ${{resultCell('timeout_seconds', job.timeout_seconds || '')}}
            ${{resultCell('degraded', Boolean(job.degraded))}}
            ${{resultCell('progress', `${{job.estimated_progress || 0}}%`)}}
            ${{resultCell('artifacts', (job.artifacts || []).length)}}
            ${{resultCell('created_at', job.created_at || job.started_at || '')}}
            ${{resultCell('error', job.error_message || '')}}
          </div>
          <div class="actions"><button class="secondary" type="button" onclick="cancelManualQuizJob('${{escapeAttr(job.job_id || '')}}')" ${{['success','failed','timeout','cancelled'].includes(job.status) ? 'disabled' : ''}}>Cancel</button></div>
          <pre class="log-preview">${{escapeHtml((job.logs || []).slice(-8).join('\\n'))}}</pre>
          <details><summary>Show full logs</summary><pre>${{escapeHtml((job.logs || []).join('\\n'))}}</pre></details>
          <details><summary>Artifacts</summary><pre>${{escapeHtml(JSON.stringify((job.artifacts || []).map(item => ({{stage:item.stage, agent:item.agent, source:item.source, success:item.success, validation_errors:item.validation_errors || []}})), null, 2))}}</pre></details>
        </article>`;
      }}

      async function cancelManualQuizJob(jobId) {{
        if (!jobId) return;
        const response = await fetch(`/dashboard/api/quiz-generation/${{jobId}}/cancel`, {{method: 'POST'}});
        const job = await response.json();
        manualGenerateButton.disabled = false;
        manualGenerateButton.textContent = 'Generate Quiz';
        if (hotspotGenerateButton) {{
          hotspotGenerateButton.disabled = false;
          hotspotGenerateButton.textContent = 'Generate from Hotspot';
        }}
        manualQuizStatus.textContent = `Status: ${{job.status}} · Stage: ${{job.current_stage || ''}}`;
        updateManualLogs(job.logs || []);
        renderRunningJob(job);
      }}

      function renderManualQuizResult(result) {{
        const metadata = result.generation_metadata || {{}};
        manualQuizResult.innerHTML = `
          <div class="actions" style="margin-top:12px">
            <a class="button primary" href="${{escapeAttr(result.quiz_url || '#')}}" target="_blank" rel="noreferrer">Open Quiz</a>
            <button class="secondary" type="button" onclick="navigator.clipboard?.writeText('${{escapeAttr(result.access_code || '')}}')">Copy Access Code</button>
            <button class="secondary" type="button" onclick="navigator.clipboard?.writeText(document.getElementById('manualFulfillment').innerText)">Copy Fulfillment Message</button>
            <a class="button secondary" href="${{escapeAttr(result.dashboard_url || '/dashboard')}}">View in Dashboard</a>
          </div>
          <div class="result-grid">
            ${{resultCell('quiz_product_id', result.quiz_product_id)}}
            ${{resultCell('title', result.title)}}
            ${{resultCell('slug', result.slug)}}
            ${{resultCell('access_code', result.access_code)}}
            ${{resultCell('used_llm', result.used_llm)}}
            ${{resultCell('used_fallback', result.used_fallback)}}
            ${{resultCell('model', result.model)}}
            ${{resultCell('actual_model', result.actual_model || result.model)}}
            ${{resultCell('generation_mode', metadata.generation_mode || result.generation_mode || '')}}
            ${{resultCell('degraded', Boolean(metadata.degraded || result.degraded))}}
            ${{resultCell('degraded_stage', (metadata.degraded_stage || result.degraded_stage || []).join(', '))}}
            ${{resultCell('self_review_score', result.self_review_score)}}
            ${{resultCell('internet_sense_score', result.internet_sense_score)}}
            ${{resultCell('fun_score', result.fun_score)}}
            ${{resultCell('shareability_score', result.shareability_score)}}
            ${{resultCell('ai_taste_risk', result.ai_taste_risk)}}
            ${{resultCell('repair_count', result.repair_count)}}
            ${{resultCell('stages_run', (result.stages_run || []).join(', '))}}
            ${{resultCell('total_prompt_chars', result.total_prompt_chars)}}
            ${{resultCell('total_response_chars', result.total_response_chars)}}
          </div>
          <h3>Fulfillment Message</h3>
          <pre id="manualFulfillment">${{escapeHtml(result.fulfillment_message || '')}}</pre>
          <h3>generation_metadata</h3>
          <pre>${{escapeHtml(JSON.stringify(metadata, null, 2))}}</pre>
        `;
      }}

      function resultCell(label, value) {{
        return `<div class="result-cell"><span>${{escapeHtml(label)}}</span><strong>${{escapeHtml(String(value ?? ''))}}</strong></div>`;
      }}

      function escapeHtml(value) {{
        return String(value).replace(/[&<>"']/g, char => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[char]));
      }}

      function escapeAttr(value) {{
        return escapeHtml(value).replace(/`/g, '&#96;');
      }}

      manualQuizForm?.addEventListener('submit', async event => {{
        event.preventDefault();
        startManualQuizGeneration(manualQuizPayload('manual'), manualGenerateButton);
      }});

      async function generateThemeIdeas() {{
        const result = document.getElementById('themeIdeasResult');
        result.innerHTML = '<p class="muted">Generating theme ideas...</p>';
        try {{
          const response = await fetch('/dashboard/api/theme-ideas/generate', {{
            method: 'POST',
            headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify({{
              domain: document.getElementById('themeIdeaDomain').value || null,
              keyword: document.getElementById('themeIdeaKeyword').value || null,
              count: 8,
              source: 'mixed'
            }})
          }});
          const ideas = await response.json();
          result.innerHTML = (ideas || []).map(idea => `
            <article class="idea-card">
              <div class="quiz-title">${{escapeHtml(idea.theme_title || '')}}</div>
              <div class="slug">${{escapeHtml(idea.domain || 'custom')}} · ${{escapeHtml(idea.quiz_tone || '')}} · shareability ${{escapeHtml(String(idea.estimated_shareability ?? ''))}}</div>
              <p class="compact-row">${{escapeHtml(idea.why_it_may_work || '')}}</p>
              <p class="compact-row">${{escapeHtml(idea.xhs_angle || '')}}</p>
              <button class="secondary" type="button" onclick="fillManualQuizFromTheme('${{escapeAttr(idea.theme_title || '')}}','${{escapeAttr(idea.domain || 'custom')}}','${{escapeAttr(idea.quiz_tone || '')}}','${{escapeAttr(idea.theme_title || '')}}')">Use this theme to generate quiz</button>
            </article>
          `).join('') || '<p class="muted">No ideas returned.</p>';
        }} catch (error) {{
          result.innerHTML = `<pre>${{escapeHtml(String(error))}}</pre>`;
        }}
      }}
      function collapseAllDetails() {{
        document.querySelectorAll('details[open]').forEach(item => item.removeAttribute('open'));
      }}
    </script>
    """


def _render_quiz_generation_actions(hotspots: list[dict[str, Any]]) -> str:
    if not hotspots:
        return "<p class='muted'>No hotspots available for quiz generation.</p>"
    rows = []
    for hotspot in hotspots:
        rows.append(
            "<tr>"
            f"<td>{escape(str(hotspot.get('keyword') or hotspot.get('raw_title') or '')[:120])}</td>"
            f"<td>{escape(str(hotspot.get('final_hotspot_score') or ''))}</td>"
            "<td>"
            f"<form method='post' action='/dashboard/quiz-products/generate?hotspot_id={escape(str(hotspot.get('id')))}'>"
            "<button type='submit'>Generate Quiz</button>"
            "</form>"
            "</td>"
            "</tr>"
        )
    return "<h3>Generate from Hotspot</h3><table><thead><tr><th>hotspot</th><th>score</th><th>action</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>"


def _render_debug_metadata(
    *,
    top_hotspots: str,
    quiz_generation_actions: str,
    latest_hotspots: str,
    ready_packages: str,
    latest_metrics: str,
    strategy_memory: str,
    next_topics: str,
    latest_content: str,
) -> str:
    return (
        "<details class='collapsible-section'><summary>Debug Metadata</summary>"
        "<div class='panel'>"
        f"<details><summary>Top Hotspots</summary>{top_hotspots}</details>"
        f"<details><summary>Generate from Hotspot</summary>{quiz_generation_actions}</details>"
        f"<details><summary>Latest Hotspots</summary>{latest_hotspots}</details>"
        f"<details><summary>Ready Publish Packages</summary>{ready_packages}</details>"
        f"<details><summary>Latest Metrics</summary>{latest_metrics}</details>"
        f"<details><summary>Strategy Memory</summary>{strategy_memory}</details>"
        f"<details><summary>Next Topics</summary>{next_topics}</details>"
        f"<details><summary>Latest Content</summary>{latest_content}</details>"
        "</div></details>"
    )


def _render_summary_cards(cards: list[tuple[str, Any, str]]) -> str:
    return "".join(
        f"<div class='summary-card {'latest' if str(label) == 'Latest Generated' else ''}'>"
        f"<span>{escape(str(label))}</span>"
        f"<strong>{escape(str(value))}</strong>"
        f"<em>{escape(description)}</em>"
        "</div>"
        for label, value, description in cards
    )


def _render_provider_chips(provider: str | None, min_score: float | None, category: str | None) -> str:
    providers = ["mediacrawler_xhs", "manual", "mock"]
    chips = [
        f"<a class='badge {'ok' if provider == item else ''}' href='/dashboard?provider={item}'>{item}</a>"
        for item in providers
    ]
    if min_score is not None:
        chips.append(f"<span class='badge warn'>min_score {escape(str(min_score))}</span>")
    else:
        chips.append("<a class='badge' href='/dashboard?provider=mediacrawler_xhs&min_score=70'>min_score 70</a>")
    if category:
        chips.append(f"<span class='badge warn'>category {escape(category)}</span>")
    return "".join(chips)


def _render_raw_hotspot_cards(items: list[dict[str, Any]]) -> str:
    if not items:
        return "<details class='collapsible-section'><summary>Raw Hotspots</summary><p class='muted'>No raw hotspots match the current filters.</p></details>"
    cards = []
    visible = items[:5]
    for item in visible:
        source_url = str(item.get("source_url") or "")
        generated_class = "ok" if item.get("generated") == "yes" else "warn"
        source_link = f"<a href='{escape(source_url)}' target='_blank' rel='noreferrer'>source</a>" if source_url else "<span class='muted'>no source url</span>"
        cards.append(
            "<article class='raw-card'>"
            "<div>"
            f"<span class='badge'>{escape(str(item.get('provider') or 'unknown'))}</span> "
            f"<span class='badge {generated_class}'>generated {escape(str(item.get('generated') or 'no'))}</span>"
            "</div>"
            f"<div class='raw-title'>{escape(str(item.get('raw_title') or item.get('source_keyword') or 'Untitled hotspot')[:160])}</div>"
            "<div class='raw-meta'>"
            f"<span>author: {escape(str(item.get('raw_author_name') or '-'))}</span>"
            f"<span>category: {escape(str(item.get('category') or '-'))} · score: {escape(str(item.get('score') or '-'))}</span>"
            f"<span>collected: {escape(str(item.get('collected_at') or '-'))} · {source_link}</span>"
            "</div>"
            f"<div class='payload'>{escape(str(item.get('raw_payload_preview') or '')[:500])}</div>"
            "</article>"
        )
    more = f"<p class='muted'>Showing 5 of {len(items)} raw hotspots.</p>" if len(items) > 5 else ""
    return "<details class='collapsible-section'><summary>Raw Hotspots</summary>" + more + "<section class='raw-grid'>" + "".join(cards) + "</section></details>"


def _render_recent_sessions(products: list[dict[str, Any]]) -> str:
    rows = []
    for product in products:
        session_id = product.get("latest_session_id")
        if not session_id:
            continue
        rows.append(
            "<tr>"
            f"<td>{escape(str(product.get('title') or 'Untitled'))}</td>"
            f"<td>{escape(str(product.get('session_count') or 0))}</td>"
            f"<td><a href='/quiz/result/{escape(str(session_id))}'>latest result</a></td>"
            "</tr>"
        )
    rows = rows[:5]
    if not rows:
        return "<details class='collapsible-section'><summary>Recent Sessions</summary><p class='muted'>No recent sessions.</p></details>"
    return "<details class='collapsible-section'><summary>Recent Sessions</summary><table><thead><tr><th>quiz</th><th>sessions</th><th>latest</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></details>"


def _render_quiz_products(products: list[dict[str, Any]], show_archived: bool = False) -> str:
    if not products:
        return "<section class='dashboard-section panel'><div class='section-title'><h2>Quiz Products</h2></div><p class='muted'>No quiz products yet.</p></section>"
    active_products = [item for item in products if str(item.get("status") or "active") == "active"]
    visible_products = products if show_archived else active_products
    visible_products = visible_products[:6]
    hidden_count = max(0, len(active_products if not show_archived else products) - len(visible_products))
    cards = []
    for product in visible_products:
        metadata = product.get("generation_metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        delivery = ""
        if product.get("latest_access_code"):
            delivery = _delivery_message_from_product(product, str(product["latest_access_code"]))
        slug = str(product.get("slug") or "")
        product_id = str(product.get("id") or "")
        result_link = ""
        if product.get("latest_session_id"):
            result_link = f"<a class='button secondary' href='/quiz/result/{escape(str(product.get('latest_session_id')))}'>Result preview</a>"
        questions = product.get("question_summaries") or []
        profiles = product.get("result_profile_summaries") or []
        promotion = product.get("xhs_promotion_package") if isinstance(product.get("xhs_promotion_package"), dict) else {}
        full_xhs_copy = str(product.get("xhs_promotion_full_copy") or _xhs_full_copy_from_package(promotion, str(product.get("title") or "")))
        title_candidates = _copy_lines(promotion.get("note_title_candidates"))
        cover_candidates = _copy_lines(promotion.get("cover_text_candidates"))
        hashtags = " ".join(f"#{str(tag).lstrip('#')}" for tag in (promotion.get("hashtags") or []) if str(tag).strip())
        question_preview = "".join(
            f"<div class='compact-row'>{escape(str(item.get('question_order') or ''))}. {escape(str(item.get('question_text') or '')[:120])} <span class='muted'>({escape(str(item.get('option_count') or 0))} options)</span></div>"
            for item in questions[:5]
        ) or "<p class='muted'>No question summaries.</p>"
        all_questions = "".join(
            f"<div class='compact-row'>{escape(str(item.get('question_order') or ''))}. {escape(str(item.get('question_text') or '')[:160])}</div>"
            for item in questions
        ) or "<p class='muted'>No questions.</p>"
        profile_preview = "".join(
            f"<div class='compact-row'><strong>{escape(str(item.get('name') or 'Untitled'))}</strong> · {escape(str(item.get('subtitle') or ''))} · {escape(', '.join(str(tag) for tag in (item.get('tags') or [])))}</div>"
            for item in profiles
        ) or "<p class='muted'>No result profiles.</p>"
        domain = metadata.get("quiz_domain") or product.get("quiz_domain") or "unknown"
        cards.append(
            "<article class='quiz-card'>"
            "<div class='quiz-head'>"
            "<div>"
            f"<div class='quiz-title'>{escape(str(product.get('title') or 'Untitled quiz'))}</div>"
            f"<div class='slug'>{escape(slug)} · {escape(str(domain))}</div>"
            "</div>"
            f"<span class='badge ok'>{escape(str(product.get('status') or 'draft'))}</span>"
            "</div>"
            "<div class='metric-grid'>"
            f"<div class='metric'><span>questions</span><strong>{escape(str(product.get('question_count') or 0))}</strong></div>"
            f"<div class='metric'><span>profiles</span><strong>{escape(str(product.get('result_profile_count') or 0))}</strong></div>"
            f"<div class='metric'><span>used_llm</span><strong>{escape(str(metadata.get('used_llm', 'unknown')))}</strong></div>"
            f"<div class='metric'><span>model</span><strong>{escape(str(metadata.get('model') or 'unknown'))}</strong></div>"
            f"<div class='metric'><span>self_review</span><strong>{escape(str(metadata.get('self_review_score') or '-'))}</strong></div>"
            f"<div class='metric'><span>dimensions</span><strong>{escape(str(product.get('dimension_count') or 0))}</strong></div>"
            f"<div class='metric'><span>codes</span><strong>{escape(str(product.get('access_code_count') or 0))}</strong></div>"
            f"<div class='metric'><span>sessions</span><strong>{escape(str(product.get('session_count') or 0))}</strong></div>"
            f"<div class='metric'><span>created</span><strong>{escape(str(product.get('created_at') or '-')[:10])}</strong></div>"
            "</div>"
            f"<div class='slug'>quiz_url: {escape(str(product.get('quiz_url') or ''))}</div>"
            "<div class='actions'>"
            f"<a class='button primary' href='/quiz/{escape(slug)}'>Open quiz</a>"
            f"{result_link}"
            f"<form method='post' action='/dashboard/quiz-products/{escape(str(product.get('id')))}/access-code'>"
            "<button class='secondary' type='submit'>Generate access code</button>"
            "</form>"
            f"<button class='secondary' type='button' onclick=\"copyTextById('access-{escape(product_id)}')\">Copy Access Code</button>"
            f"<button class='secondary' type='button' onclick=\"copyTextById('fulfillment-{escape(product_id)}')\">Copy fulfillment message</button>"
            f"<button class='secondary' type='button' onclick=\"copyTextById('xhs-copy-{escape(product_id)}')\">Copy XHS note</button>"
            f"<button class='secondary' type='button' onclick=\"regenerateProduct('{escape(str(product.get('title') or ''))}')\">Regenerate</button>"
            "<button class='secondary' type='button' disabled title='TODO: Final-mode copy refinement endpoint reserved'>Enhance Result Copy</button>"
            f"<button class='secondary' type='button' onclick=\"quizProductAction('{escape(product_id)}','archive')\">Archive</button>"
            f"<button class='secondary' type='button' onclick=\"quizProductAction('{escape(product_id)}','restore')\">Restore</button>"
            f"<button class='secondary' type='button' onclick=\"quizProductAction('{escape(product_id)}','delete')\">Delete</button>"
            "</div>"
            f"<span id='access-{escape(product_id)}' style='display:none'>{escape(str(product.get('latest_access_code') or ''))}</span>"
            f"<pre id='fulfillment-{escape(product_id)}'>{escape(delivery or 'Generate an access code to create fulfillment message.')}</pre>"
            "<details><summary>XHS Promotion Copy</summary>"
            "<div class='result-grid'>"
            f"<div class='result-cell'><span>title_candidates</span><strong>{escape(title_candidates)}</strong></div>"
            f"<div class='result-cell'><span>cover_text</span><strong>{escape(cover_candidates)}</strong></div>"
            f"<div class='result-cell'><span>hashtags</span><strong>{escape(hashtags)}</strong></div>"
            "</div>"
            f"<pre id='xhs-copy-{escape(product_id)}'>{escape(full_xhs_copy)}</pre>"
            f"<button class='secondary' type='button' onclick=\"copyTextById('xhs-copy-{escape(product_id)}')\">Copy full note</button>"
            "</details>"
            f"<details><summary>Show Questions</summary><div class='question-list'>{question_preview}<details><summary>Show all</summary>{all_questions}</details></div></details>"
            f"<details><summary>Show Result Profiles</summary><div class='profile-list'>{profile_preview}</div></details>"
            f"<details><summary>generation_metadata / stage_metrics / raw JSON</summary><pre>{escape(_json_preview(metadata))}</pre></details>"
            "</article>"
        )
    toolbar = (
        "<div class='section-title'><h2>Quiz Products</h2>"
        "<div class='section-actions'>"
        "<span class='badge'>latest 6 active</span>"
        "<a class='button secondary' href='/dashboard?show_archived=true'>Show archived</a>"
        "<button class='secondary' type='button' onclick='collapseAllDetails()'>Collapse all</button>"
        "</div></div>"
    )
    more = f"<details><summary>Show more products ({hidden_count})</summary><p class='muted'>Use Show archived or JSON summary for the complete list.</p></details>" if hidden_count else ""
    return (
        "<section class='dashboard-section'>"
        + toolbar
        + "<section class='quiz-grid'>"
        + "".join(cards)
        + "</section>"
        + more
        + "</section>"
        "<script>"
        "function copyTextById(id){const el=document.getElementById(id); if(!el) return; navigator.clipboard?.writeText(el.innerText || el.textContent || '');}"
        "function regenerateProduct(title){const form=document.getElementById('manualQuizForm'); if(!form) return; form.title.value=title; form.keyword.value=title; form.force_regenerate.checked=true; document.getElementById('manual-quiz-generation')?.scrollIntoView({behavior:'smooth'});}"
        "async function quizProductAction(id,action){if(action==='delete'&&!confirm('Archive this quiz product? DELETE is currently soft delete.')) return; const method=action==='delete'?'DELETE':'POST'; const path=action==='delete'?`/dashboard/api/quiz-products/${id}`:`/dashboard/api/quiz-products/${id}/${action}`; await fetch(path,{method}); location.reload();}"
        "</script>"
    )


def _json_preview(value: Any) -> str:
    import json

    return json.dumps(value or {}, ensure_ascii=False, indent=2)


def _copy_lines(value: Any) -> str:
    if isinstance(value, list):
        return " / ".join(str(item) for item in value if str(item).strip())
    return str(value or "")


def _xhs_full_copy_from_package(package: dict[str, Any], title: str) -> str:
    titles = package.get("note_title_candidates") or [title]
    cover = package.get("cover_text_candidates") or []
    hashtags = package.get("hashtags") or []
    hashtag_text = " ".join(f"#{str(tag).lstrip('#')}" for tag in hashtags if str(tag).strip())
    parts = [
        f"标题：{titles[0]}",
        f"封面：{cover[0]}" if cover else "",
        "",
        str(package.get("note_opening") or ""),
        "",
        str(package.get("note_body") or ""),
        "",
        str(package.get("soft_product_hook") or ""),
        "",
        str(package.get("comment_bait") or ""),
        "",
        hashtag_text,
    ]
    return "\n".join(part for part in parts if part != "").strip()


def _delivery_message_from_product(product: dict[str, Any], access_code: str) -> str:
    quiz_url = f"{get_settings().app_base_url.rstrip('/')}/quiz/{str(product.get('slug') or '')}"
    return (
        "商品已发货\n\n"
        f"发货链接：\n{quiz_url}\n\n"
        f"验证码：\n{access_code}\n\n"
        "复制到浏览器，即可开始测试。\n"
        "请注意验证码不能有空格。\n"
        "测试不限使用次数和时间。\n"
        "有任何问题请第一时间联系客服。"
    )
