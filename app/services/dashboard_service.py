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
from app.services.quiz_generation_runner import active_quiz_generation_job_count, list_quiz_generation_jobs
from app.services.quiz_product_service import list_quiz_products


TABLES = ["raw_hotspots", "hotspots", "topics", "content_packages", "assets", "posts", "metrics", "strategy_memory"]
APP_VERSION = "dashboard-local-2026-05-23"
STARTED_AT = datetime.now(UTC).isoformat()


def _count_rows(table: str) -> int:
    try:
        return len(select_rows(table, limit=1000))
    except Exception:
        return 0


def _data_issue(source: str, exc: Exception) -> dict[str, str]:
    return {"source": source, "message": str(exc)[:240]}


def _safe_select_result(
    table: str,
    filters: dict[str, str] | None = None,
    limit: int | None = None,
    order: str = "created_at.asc",
) -> dict[str, Any]:
    try:
        return {"rows": select_rows(table, filters=filters, limit=limit, order=order), "issue": None}
    except Exception as exc:
        return {"rows": [], "issue": _data_issue(table, exc)}


def _safe_ready_packages_result(limit: int = 20) -> dict[str, Any]:
    try:
        return {"rows": get_ready_publish_packages(limit=limit), "issue": None}
    except Exception as exc:
        return {"rows": [], "issue": _data_issue("ready_publish_packages", exc)}


def _safe_quiz_products_result(limit: int = 20, show_archived: bool = False) -> dict[str, Any]:
    try:
        return {"rows": list_quiz_products(limit=limit, show_archived=show_archived), "issue": None}
    except Exception as exc:
        return {"rows": [], "issue": _data_issue("quiz_products", exc)}


def get_dashboard_summary(
    provider: str | None = None,
    min_score: float | None = None,
    category: str | None = None,
    show_archived: bool = False,
) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=8) as executor:
        raw_filters = {"provider": f"eq.{provider}"} if provider else None
        raw_future = executor.submit(_safe_select_result, "raw_hotspots", filters=raw_filters, limit=20, order="collected_at.desc")
        hotspot_future = executor.submit(_safe_select_result, "hotspots", limit=1000, order="created_at.desc")
        topics_future = executor.submit(
            _safe_select_result,
            "topics",
            filters={"status": "eq.ready_to_generate"},
            limit=20,
            order="created_at.desc",
        )
        content_future = executor.submit(_safe_select_result, "content_packages", limit=5, order="created_at.desc")
        quiz_future = executor.submit(_safe_quiz_products_result, 20, show_archived)
        metrics_future = executor.submit(_safe_select_result, "metrics", limit=5, order="created_at.desc")
        strategy_future = executor.submit(_safe_select_result, "strategy_memory", limit=5, order="created_at.desc")
        ready_future = executor.submit(_safe_ready_packages_result, 20)

        results = {
            "raw_hotspots": raw_future.result(),
            "hotspots": hotspot_future.result(),
            "topics": topics_future.result(),
            "content_packages": content_future.result(),
            "quiz_products": quiz_future.result(),
            "metrics": metrics_future.result(),
            "strategy_memory": strategy_future.result(),
            "ready_publish_packages": ready_future.result(),
        }
        data_issues = [result["issue"] for result in results.values() if result.get("issue")]
        raw_items = results["raw_hotspots"]["rows"]
        hotspot_rows = results["hotspots"]["rows"]
        next_topics = results["topics"]["rows"]
        latest_content = results["content_packages"]["rows"]
        quiz_products = results["quiz_products"]["rows"]
        latest_metrics = results["metrics"]["rows"]
        latest_strategy_memory = results["strategy_memory"]["rows"]
        ready_packages = results["ready_publish_packages"]["rows"]

    all_hotspots = _with_hotspot_score(hotspot_rows)
    hotspot_pool = _filter_hotspots(
        all_hotspots,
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
            "hotspots": len(all_hotspots),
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
        "data_source_status": {
            "ok": not data_issues,
            "issues": data_issues,
            "core_counts": {
                "raw_hotspots": len(raw_items),
                "hotspots": len(all_hotspots),
                "quiz_products": len(quiz_products),
            },
        },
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
        return "<p class='muted'>No optional rows in this table yet.</p>"
    rows = []
    for item in items:
        cells = "".join(f"<td>{escape(str(item.get(field, ''))[:140])}</td>" for field in fields)
        rows.append(f"<tr>{cells}</tr>")
    headers = "".join(f"<th>{escape(field)}</th>" for field in fields)
    return f"<table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def _render_data_source_status(status: dict[str, Any]) -> str:
    issues = status.get("issues") if isinstance(status.get("issues"), list) else []
    core_counts = status.get("core_counts") if isinstance(status.get("core_counts"), dict) else {}
    has_core_data = any(int(core_counts.get(key) or 0) > 0 for key in ("raw_hotspots", "hotspots", "quiz_products"))
    if issues:
        issue_rows = "".join(
            f"<li><strong>{escape(str(issue.get('source') or 'source'))}</strong>: {escape(str(issue.get('message') or 'unknown error'))}</li>"
            for issue in issues
            if isinstance(issue, dict)
        )
        return (
            "<div class='data-status warn'>"
            "<div><strong>Data source needs attention</strong><span>Some Supabase queries failed; loaded tables still render below.</span></div>"
            f"<ul>{issue_rows}</ul>"
            "</div>"
        )
    label = "Supabase connected" if has_core_data else "Supabase reachable, no core rows returned"
    detail = (
        f"raw_hotspots {escape(str(core_counts.get('raw_hotspots') or 0))} · "
        f"hotspots {escape(str(core_counts.get('hotspots') or 0))} · "
        f"quiz_products {escape(str(core_counts.get('quiz_products') or 0))}"
    )
    return (
        "<div class='data-status ok'>"
        f"<div><strong>{label}</strong><span>{detail}</span></div>"
        "</div>"
    )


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
            ("Hotspots", counts.get("hotspots", 0), "Trending topics ready for generation"),
            ("Quiz Products", quiz_product_count, "Interactive quiz demos generated"),
            ("Sessions", quiz_session_count, "Quiz sessions created by users"),
            ("Access Codes", access_code_count, "Fulfillment codes issued"),
        ]
    )
    data_source_status = _render_data_source_status(summary.get("data_source_status") or {})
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
    manual_generation = _render_manual_quiz_generation_panel(provider_chips)
    generation_jobs = _render_generation_jobs_panel(summary.get("generation_jobs") or [])
    recent_sessions = _render_recent_sessions(summary["quiz_products"])
    access_codes = _render_access_codes(summary["quiz_products"])
    demo_mode = _render_demo_mode_badge(config)
    debug_metadata = _render_debug_metadata(
        top_hotspots=top_hotspots,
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
    :root {{
      --bg: #f4f8ff;
      --bg-2: #ffffff;
      --text: #102033;
      --muted: #607086;
      --primary: #0A66FF;
      --success: #2e9b63;
      --warning: #b7791f;
      --glass-bg: rgba(255,255,255,0.70);
      --glass-bg-strong: rgba(255,255,255,0.86);
      --glass-border: rgba(210,225,245,0.90);
      --hairline: rgba(30,70,120,0.12);
      --shadow: 0 16px 44px rgba(36, 80, 130, 0.10);
      --shadow-soft: 0 8px 26px rgba(36, 80, 130, 0.08);
      --radius-sm: 14px;
      --radius-md: 20px;
      --radius-lg: 26px;
    }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI", sans-serif;
      margin: 0;
      color: var(--text);
      background:
        radial-gradient(circle at 10% 0%, rgba(207,232,255,.8), transparent 30%),
        linear-gradient(180deg, var(--bg), var(--bg-2) 44%, #ffffff);
      min-height: 100vh;
      letter-spacing: 0;
    }}
    h1 {{ margin: 0 0 8px; font-size: 34px; letter-spacing: 0; font-weight: 780; }}
    h2 {{ margin: 0; font-size: 20px; letter-spacing: 0; }}
    h3 {{ margin: 14px 0 8px; font-size: 14px; }}
    a {{ color: var(--primary); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    button:hover, .button:hover {{ transform: translateY(-1px); text-decoration: none; }}
    .muted {{ color: var(--muted); }}
    .app-shell {{ display: grid; grid-template-columns: 190px minmax(0, 1fr); min-height: 100vh; }}
    .sidebar {{
      position: sticky;
      top: 0;
      height: 100vh;
      padding: 18px 14px;
      display: flex;
      flex-direction: column;
      gap: 18px;
      background: rgba(255,255,255,.72);
      border-right: 1px solid var(--glass-border);
      backdrop-filter: blur(22px) saturate(160%);
      box-shadow: inset -1px 0 0 rgba(255,255,255,.35);
    }}
    .brand {{ display: flex; align-items: center; gap: 10px; padding: 8px; }}
    .brand-mark {{ width: 34px; height: 34px; border-radius: 12px; display: grid; place-items: center; color: white; font-weight: 800; background: linear-gradient(135deg, #6bb7ff, var(--primary)); box-shadow: 0 12px 26px rgba(10,102,255,.22); }}
    .brand-title {{ font-size: 13px; font-weight: 760; line-height: 1.2; }}
    .nav-group {{ display: grid; gap: 4px; }}
    .nav-item {{ display: flex; align-items: center; gap: 9px; padding: 9px 11px; border-radius: 999px; color: #42546b; font-size: 13px; font-weight: 680; }}
    .nav-item.active {{ background: rgba(10,102,255,.11); color: #064fbf; border: 1px solid rgba(10,102,255,.14); }}
    .nav-dot {{ width: 7px; height: 7px; border-radius: 999px; background: rgba(10,102,255,.42); }}
    .sidebar-bottom {{ margin-top: auto; display: grid; gap: 8px; padding: 8px; }}
    .sidebar-links {{ display: flex; gap: 10px; flex-wrap: wrap; font-size: 12px; }}
    .system-card {{ border: 1px solid var(--glass-border); border-radius: var(--radius-md); background: var(--glass-bg); padding: 12px; box-shadow: var(--shadow-soft); backdrop-filter: blur(22px) saturate(160%); font-size: 13px; }}
    .system-card span {{ display: block; color: var(--muted); font-size: 11px; margin-top: 4px; }}
    .content-shell {{ min-width: 0; padding: 22px 26px 48px; }}
    .content-inner {{ max-width: 1240px; margin: 0 auto; display: grid; gap: 24px; }}
    .hero {{
      position: relative;
      overflow: hidden;
      border-radius: 28px;
      padding: 34px 36px;
      background: linear-gradient(135deg, rgba(255,255,255,.78), rgba(207,230,255,.62) 52%, rgba(255,255,255,.66));
      border: 1px solid var(--glass-border);
      box-shadow: var(--shadow);
      backdrop-filter: blur(22px) saturate(160%);
    }}
    .hero:before {{ content: ""; position: absolute; inset: 0; background: linear-gradient(115deg, rgba(255,255,255,.72), transparent 34%, rgba(255,255,255,.28) 58%, transparent 74%); pointer-events: none; }}
    .hero > * {{ position: relative; }}
    .topline {{ display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; }}
    .hero-subtitle {{ color: var(--muted); font-size: 16px; max-width: 720px; line-height: 1.55; }}
    .hero-tools {{ display: flex; align-items: center; gap: 8px; }}
    .round-icon {{ width: 34px; height: 34px; border-radius: 999px; border: 1px solid var(--glass-border); background: rgba(255,255,255,.62); color: #3d536c; display: grid; place-items: center; box-shadow: var(--shadow-soft); }}
    .user-chip {{ height: 34px; display: inline-flex; align-items: center; gap: 8px; padding: 0 11px; border-radius: 999px; border: 1px solid var(--glass-border); background: rgba(255,255,255,.62); font-size: 12px; font-weight: 720; color: #3d536c; }}
    .env {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .pill, .badge {{ display: inline-flex; align-items: center; gap: 6px; border-radius: 999px; padding: 6px 10px; font-size: 12px; font-weight: 700; }}
    .pill, .badge {{ white-space: nowrap; word-break: normal; }}
    .pill {{ background: rgba(255,255,255,.48); color: #456078; border: 1px solid var(--glass-border); backdrop-filter: blur(18px) saturate(150%); }}
    .badge {{ background: rgba(10,102,255,.08); color: #0b5ed7; border: 1px solid rgba(10,102,255,.11); }}
    .badge.ok {{ background: rgba(46,155,99,.10); color: #147448; border-color: rgba(46,155,99,.16); }}
    .badge.warn {{ background: #fff7ed; color: #c2410c; }}
    .dashboard-layout {{ display: grid; grid-template-columns: minmax(0, 1fr) 280px; gap: 22px; align-items: start; }}
    .main-column, .side-column {{ display: grid; gap: 22px; min-width: 0; }}
    .bottom-accordions {{ display: grid; gap: 12px; }}
    .summary-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; }}
    .summary-card, .glass-panel, .quiz-card, .raw-card, .job-card, .idea-card, .collapsible-section {{
      background: var(--glass-bg-strong);
      border: 1px solid var(--glass-border);
      border-radius: var(--radius-md);
      box-shadow: var(--shadow-soft);
      backdrop-filter: blur(22px) saturate(160%);
      overflow: hidden;
      word-break: break-word;
      min-width: 0;
    }}
    .summary-card {{ padding: 20px; min-height: 132px; transition: border-color .16s ease, box-shadow .16s ease, transform .16s ease; }}
    .summary-card:hover {{ transform: translateY(-1px); border-color: rgba(10,102,255,.22); }}
    .summary-card span {{ display: block; color: var(--muted); font-size: 13px; font-weight: 720; }}
    .summary-card strong {{ display: block; font-size: 34px; margin: 8px 0 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .summary-card em {{ color: #7d8da1; font-size: 13px; font-style: normal; line-height: 1.45; }}
    .data-status {{ margin-top: 12px; border: 1px solid var(--glass-border); border-radius: var(--radius-sm); padding: 12px 14px; background: rgba(255,255,255,.72); color: #40556d; display: grid; gap: 8px; }}
    .data-status strong {{ display: block; font-size: 13px; color: #19324f; }}
    .data-status span {{ display: block; margin-top: 2px; color: var(--muted); font-size: 12px; }}
    .data-status.ok {{ border-color: rgba(46,155,99,.18); background: rgba(46,155,99,.07); }}
    .data-status.warn {{ border-color: rgba(183,121,31,.24); background: rgba(255,247,237,.88); }}
    .data-status ul {{ margin: 0; padding-left: 18px; color: #8a5200; font-size: 12px; line-height: 1.5; }}
    .glass-panel {{ padding: 22px; }}
    .generation-toolbar {{ display: grid; grid-template-columns: minmax(260px, 1fr) auto; gap: 18px; align-items: center; }}
    .toolbar-title {{ font-size: 20px; font-weight: 780; margin-bottom: 6px; }}
    .toolbar-meta {{ color: var(--muted); font-size: 13px; line-height: 1.45; }}
    .filters {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
    .toolbar-links {{ display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }}
    .mode-control {{ display: inline-grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; padding: 4px; border: 1px solid rgba(10,102,255,.13); border-radius: 999px; background: rgba(255,255,255,.58); }}
    .mode-control label {{ position: relative; display: inline-flex; align-items: center; justify-content: center; min-width: 78px; padding: 7px 12px; border-radius: 999px; color: #59708a; font-size: 13px; font-weight: 760; cursor: pointer; }}
    .mode-control input {{ position: absolute; opacity: 0; pointer-events: none; }}
    .mode-control label:has(input:checked) {{ background: var(--primary); color: white; box-shadow: 0 8px 20px rgba(10,102,255,.20); }}
    .quiz-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 18px; align-items: stretch; }}
    .quiz-card {{ padding: 22px; display: flex; flex-direction: column; gap: 16px; min-height: 0; overflow: visible; transition: border-color .16s ease, box-shadow .16s ease, transform .16s ease; }}
    .quiz-card:hover {{ transform: translateY(-1px); border-color: rgba(10,102,255,.22); }}
    .quiz-head {{ display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }}
    .quiz-head > div {{ min-width: 0; }}
    .quiz-title {{ font-size: 18px; font-weight: 780; line-height: 1.38; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
    .slug, .quiz-url {{ color: var(--muted); font-size: 12px; word-break: break-all; }}
    .quiz-url {{ display: flex; gap: 8px; align-items: center; justify-content: space-between; padding: 9px 10px; border: 1px solid var(--hairline); border-radius: var(--radius-sm); background: rgba(255,255,255,.42); }}
    .stats-row {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }}
    .metric {{ background: rgba(248,251,255,.86); border: 1px solid var(--hairline); border-radius: var(--radius-sm); padding: 12px; min-width: 0; overflow: hidden; }}
    .metric span {{ display: block; color: var(--muted); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; word-break: normal; }}
    .metric strong {{ display: block; margin-top: 4px; font-size: 22px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .actions {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
    .primary-actions {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
    button, .button, .menu summary {{
      border: 1px solid transparent;
      border-radius: 999px;
      padding: 8px 11px;
      font-weight: 740;
      cursor: pointer;
      font-size: 13px;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: transform .16s ease, border-color .16s ease, box-shadow .16s ease;
      font-family: inherit;
    }}
    .button.primary, button.primary {{ background: var(--primary); color: white; box-shadow: 0 10px 24px rgba(10,102,255,.22); }}
    .button.secondary, button.secondary, .menu summary {{ background: rgba(255,255,255,.58); color: #1559c7; border-color: rgba(10,102,255,.13); }}
    .icon-button {{ width: 30px; height: 30px; padding: 0; justify-content: center; border-radius: 999px; }}
    .icon-button svg {{ width: 14px; height: 14px; }}
    .menu {{ position: relative; display: inline-block; overflow: visible; border: 0; background: transparent; padding: 0; }}
    .menu > summary {{ list-style: none; }}
    .menu > summary::-webkit-details-marker {{ display: none; }}
    .menu-panel {{ position: absolute; right: 0; top: calc(100% + 8px); z-index: 20; min-width: 230px; display: grid; gap: 6px; padding: 8px; border-radius: var(--radius-md); border: 1px solid var(--glass-border); background: rgba(255,255,255,.88); box-shadow: 0 24px 70px rgba(36,80,130,.18); backdrop-filter: blur(22px) saturate(160%); }}
    .menu-panel button, .menu-panel .button {{ width: 100%; justify-content: flex-start; background: transparent; box-shadow: none; color: #274761; border-color: transparent; }}
    .menu-panel form {{ margin: 0; }}
    pre {{ white-space: pre-wrap; word-break: break-word; margin: 0; background: rgba(11,26,48,.92); color: #eaf2ff; border-radius: 14px; padding: 12px; font-size: 12px; line-height: 1.5; max-height: 180px; overflow: auto; }}
    .log-preview {{ max-height: 118px; }}
    .raw-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }}
    .section-title {{ display: flex; justify-content: space-between; gap: 12px; align-items: center; margin: 0 0 12px; min-width: 0; }}
    .section-title h2 {{ margin: 0; }}
    .section-actions {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .job-list, .idea-grid {{ display: grid; gap: 10px; }}
    .idea-grid {{ grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); }}
    .idea-card, .job-card {{ padding: 12px; }}
    .job-card {{ display: grid; gap: 10px; }}
    .job-title {{ font-weight: 780; font-size: 14px; word-break: normal; }}
    .job-mini-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 8px; }}
    .job-empty {{ min-height: 160px; display: grid; place-items: center; text-align: center; color: var(--muted); }}
    details {{ border: 1px solid var(--hairline); border-radius: var(--radius-sm); padding: 10px 12px; background: rgba(255,255,255,.42); overflow: hidden; min-width: 0; }}
    details.collapsible-section {{ padding: 0; }}
    details.collapsible-section > summary {{ display: flex; align-items: center; justify-content: space-between; padding: 14px 16px; }}
    details.collapsible-section > summary:after {{ content: "⌄"; color: var(--muted); }}
    details.collapsible-section[open] > summary:after {{ transform: rotate(180deg); }}
    details summary {{ cursor: pointer; font-weight: 740; color: #344054; }}
    .accordion-body {{ padding: 0 16px 16px; }}
    .question-list, .profile-list {{ display: grid; gap: 8px; margin-top: 10px; }}
    .compact-row {{ color: #475467; font-size: 13px; line-height: 1.45; }}
    .xhs-variant-grid {{ display: grid; grid-template-columns: 1fr; gap: 12px; margin-top: 12px; }}
    .xhs-variant-card {{ border: 1px solid rgba(148,163,184,.28); border-radius: 16px; padding: 14px; background: #fff; display: grid; gap: 10px; }}
    .xhs-variant-card h3 {{ margin: 0; font-size: 14px; color: #102033; }}
    .xhs-variant-card pre {{ max-height: 260px; overflow: auto; margin: 0; white-space: pre-wrap; word-break: break-word; line-height: 1.55; }}
    .status-line {{ color: #456078; font-size: 12px; }}
    .result-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(126px, 1fr)); gap: 8px; margin-top: 10px; }}
    .result-cell {{ background: rgba(255,255,255,.46); border: 1px solid var(--hairline); border-radius: var(--radius-sm); padding: 8px; font-size: 12px; min-width: 0; overflow: hidden; }}
    .result-cell span {{ display: block; color: var(--muted); margin-bottom: 4px; }}
    .result-cell strong {{ word-break: break-word; overflow: hidden; text-overflow: ellipsis; }}
    .raw-card {{ padding: 14px; }}
    .raw-title {{ font-weight: 800; line-height: 1.4; margin: 10px 0; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
    .raw-meta {{ display: grid; gap: 6px; color: var(--muted); font-size: 12px; }}
    .payload {{ background: rgba(255,255,255,.46); border: 1px solid var(--hairline); border-radius: 12px; padding: 10px; margin-top: 12px; color: #475467; font-size: 12px; word-break: break-word; }}
    .debug-badge {{ margin-top: 14px; display: none; gap: 8px; flex-wrap: wrap; font-size: 11px; }}
    .debug-badge span {{ border: 1px solid var(--glass-border); border-radius: 999px; padding: 5px 8px; background: rgba(255,255,255,.38); color: #4b6682; }}
    table {{ width: 100%; border-collapse: collapse; background: rgba(255,255,255,.52); border: 1px solid var(--hairline); border-radius: 14px; overflow: hidden; }}
    th, td {{ padding: 10px 11px; border-bottom: 1px solid var(--hairline); text-align: left; vertical-align: top; font-size: 13px; }}
    th {{ background: rgba(255,255,255,.58); font-weight: 750; color: #344054; }}
    code {{ background: rgba(10,102,255,.08); padding: 2px 6px; border-radius: 6px; }}
    .links a {{ display: inline-block; margin: 0 12px 8px 0; }}
    @media (max-width: 1180px) {{
      .summary-grid {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
      .dashboard-layout {{ grid-template-columns: 1fr; }}
      .side-column {{ order: 3; }}
      .quiz-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .generation-toolbar {{ grid-template-columns: 1fr; }}
      .toolbar-links {{ justify-content: flex-start; }}
    }}
    @media (max-width: 760px) {{
      .app-shell {{ grid-template-columns: 1fr; }}
      .sidebar {{ position: relative; height: auto; flex-direction: row; align-items: center; overflow-x: auto; border-right: 0; border-bottom: 1px solid var(--glass-border); }}
      .brand-title, .sidebar-bottom {{ display: none; }}
      .nav-group {{ display: flex; min-width: max-content; }}
      .content-shell {{ padding: 16px; }}
      .summary-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .quiz-grid {{ grid-template-columns: 1fr; }}
      .xhs-variant-grid {{ grid-template-columns: 1fr; }}
      .topline {{ display: grid; }}
    }}
  </style>
</head>
<body>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand"><div class="brand-mark">AI</div><div class="brand-title">Content<br>Workflow</div></div>
      <nav class="nav-group" aria-label="Dashboard navigation">
        <a class="nav-item active" data-nav-section="overview" href="#overview"><span class="nav-dot"></span>Dashboard</a>
        <a class="nav-item" data-nav-section="raw-hotspots" href="#raw-hotspots"><span class="nav-dot"></span>Hotspots</a>
        <a class="nav-item" data-nav-section="quiz-products" href="#quiz-products"><span class="nav-dot"></span>Quiz Products</a>
        <a class="nav-item" data-nav-section="recent-sessions" href="#recent-sessions"><span class="nav-dot"></span>Sessions</a>
        <a class="nav-item" data-nav-section="access-codes" href="#access-codes"><span class="nav-dot"></span>Access Codes</a>
      </nav>
      <div class="sidebar-bottom">
        <div class="system-card">
          <strong>Local Demo</strong>
          <span>AI workflow preview</span>
        </div>
        <div class="sidebar-links">
          <a href="/docs">API Docs</a>
          <a href="/health">Health</a>
        </div>
      </div>
    </aside>
    <main class="content-shell">
      <div class="content-inner">
        <header class="hero">
          <div class="topline">
            <div>
              <h1>AI Content Workflow</h1>
              <div class="hero-subtitle">Generate interactive quiz products from trending topics with an AI workflow.</div>
            </div>
            <div class="hero-tools">{demo_mode}</div>
          </div>
          <div class="env" style="margin-top:16px">
            <span class="pill">Hotspots → Quiz generation → Access code → Session result</span>
          </div>
        </header>
        <section id="overview">
          <div class="section-title"><h2>Overview</h2></div>
          <div class="summary-grid">{summary_cards}</div>
          {data_source_status}
        </section>
        <div class="dashboard-layout">
          <div class="main-column">
            {manual_generation}
            {quiz_products}
          </div>
          <aside class="side-column">
            {generation_jobs}
          </aside>
        </div>
        <section class="bottom-accordions">
          {latest_raw_hotspots}
          {recent_sessions}
          {access_codes}
          {debug_metadata}
          <details class="collapsible-section" id="api-links"><summary>API Links</summary><div class="accordion-body">
            <p class="links">
              <a href="/health">/health</a>
              <a href="/dashboard/summary">/dashboard/summary</a>
              <a href="/dashboard/strategy-memory">/dashboard/strategy-memory</a>
              <a href="/dashboard/ready-packages">/dashboard/ready-packages</a>
              <a href="/docs">/docs</a>
            </p>
          </div></details>
          <details class="collapsible-section" id="demo-commands"><summary>Demo Commands</summary><div class="accordion-body">
            <p><code>make run</code> in terminal 1, then <code>make demo</code> in terminal 2.</p>
          </div></details>
        </section>
      </div>
    </main>
  </div>
  <script>
    (() => {{
      window.copyTextById = function(id) {{
        const el = document.getElementById(id);
        if (!el) return;
        const text = el.textContent || el.innerText || '';
        window.__lastCopiedText = text;
        document.body.dataset.lastCopiedTextLength = String(text.length);
        document.body.dataset.lastCopiedTextPreview = text.slice(0, 80);
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(text).catch(() => {{}});
        }}
      }};
      window.quizProductAction = async function(id, action) {{
        if (action === 'delete' && !confirm('Archive this quiz product? DELETE is currently soft delete.')) return;
        const method = action === 'delete' ? 'DELETE' : 'POST';
        const path = action === 'delete' ? `/dashboard/api/quiz-products/${{id}}` : `/dashboard/api/quiz-products/${{id}}/${{action}}`;
        await fetch(path, {{method}});
        location.reload();
      }};
      const navItems = Array.from(document.querySelectorAll('.nav-item[data-nav-section]'));
      const sections = Array.from(new Set(navItems.map(item => item.dataset.navSection)))
        .map(id => document.getElementById(id))
        .filter(Boolean);
      function setActive(id) {{
        navItems.forEach(item => item.classList.toggle('active', item.dataset.navSection === id));
      }}
      function updateActiveFromScroll() {{
        const anchorY = window.innerHeight * 0.7;
        let current = sections[0]?.id || '';
        for (const section of sections) {{
          const rect = section.getBoundingClientRect();
          if (rect.top <= anchorY && rect.bottom >= 0) current = section.id;
        }}
        if (current) setActive(current);
      }}
      if ('IntersectionObserver' in window && sections.length) {{
        const observer = new IntersectionObserver(entries => {{
          const visible = entries
            .filter(entry => entry.isIntersecting)
            .sort((left, right) => right.intersectionRatio - left.intersectionRatio)[0];
          if (visible?.target?.id) setActive(visible.target.id);
        }}, {{rootMargin: '-22% 0px -62% 0px', threshold: [0.08, 0.18, 0.32]}});
        sections.forEach(section => observer.observe(section));
      }}
      let navTicking = false;
      window.addEventListener('scroll', () => {{
        if (navTicking) return;
        navTicking = true;
        window.requestAnimationFrame(() => {{
          updateActiveFromScroll();
          navTicking = false;
        }});
      }}, {{passive: true}});
      window.addEventListener('hashchange', () => {{
        const id = location.hash.replace('#', '');
        if (id) setActive(id);
      }});
      if (location.hash) setActive(location.hash.replace('#', ''));
      else updateActiveFromScroll();
    }})();
  </script>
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
        f"<span>port {escape(str(current_port))}</span>"
        "</div>"
    )


def _render_demo_mode_badge(config: dict[str, Any]) -> str:
    return (
        "<span class='pill'>Demo mode"
        f" · {escape(str(config['app_env']))}"
        f" · storage {escape(str(config['enabled_providers']['storage']))}"
        "</span>"
    )


def _latest_generated(products: list[dict[str, Any]]) -> str:
    if not products:
        return "None"
    return str(products[0].get("created_at") or products[0].get("title") or "-")[:18]


def _render_generation_jobs_panel(jobs: list[dict[str, Any]]) -> str:
    visible_jobs = jobs[:3]
    if not jobs:
        body = "<div class='job-empty' id='manualQuizEmptyState'>No job yet.</div>"
    else:
        body = "<div class='job-list'>" + "".join(_render_job_card(job) for job in visible_jobs) + "</div>"
    return f"""
    <section class="glass-panel" id="generation-jobs">
      <div class="section-title"><h2>Generation Jobs</h2><div class="section-actions"><span class="badge">Latest 3</span></div></div>
      <div id="manualQuizJobList">{body}</div>
    </section>
    """


def _render_job_card(job: dict[str, Any]) -> str:
    job_id = str(job.get("job_id") or "")
    short_id = f"{job_id[:6]}..." if len(job_id) > 6 else job_id
    status = str(job.get("status") or "queued")
    return (
        "<article class='job-card'>"
        f"<div class='quiz-head'><div class='job-title'>Job {escape(short_id)}</div><span class='badge {'ok' if status == 'success' else ''}'>{escape(status)}</span></div>"
        "<div class='job-mini-grid'>"
        f"<div class='result-cell'><span>model</span><strong>{escape(str(job.get('actual_model') or '-'))}</strong></div>"
        f"<div class='result-cell'><span>elapsed</span><strong>{escape(str(job.get('elapsed_seconds') or 0))}s</strong></div>"
        f"<div class='result-cell'><span>progress</span><strong>{escape(str(job.get('estimated_progress') or 0))}%</strong></div>"
        f"<div class='result-cell'><span>mode</span><strong>{escape(str(job.get('generation_mode') or 'preview'))}</strong></div>"
        "</div>"
        f"<div class='actions'><button class='secondary' type='button' onclick=\"cancelManualQuizJob('{escape(str(job.get('job_id') or ''))}')\" {'disabled' if job.get('status') not in {'queued', 'running'} else ''}>Cancel</button></div>"
        "</article>"
    )


def _render_manual_quiz_generation_panel(provider_chips: str) -> str:
    return f"""
    <section class="glass-panel generation-toolbar" id="manual-quiz-generation">
      <div>
        <div class="toolbar-title">Generate a Quiz Product</div>
        <div class="toolbar-meta">Select a hotspot and generate an interactive quiz using the AI workflow.</div>
        <div class="toolbar-meta" id="manualQuizStatus" style="margin-top:8px">Status: idle</div>
      </div>
      <div class="toolbar-links">
        <div class="mode-control" aria-label="Generation mode">
          <label><input type="radio" name="manualGenerationMode" value="preview" checked>Preview</label>
          <label><input type="radio" name="manualGenerationMode" value="final">Final</label>
        </div>
        <button class="primary" type="button" id="manualGenerateButton" onclick="generateQuizFromHottestHotspot()">Generate Next Quiz</button>
      </div>
      <div style="grid-column:1 / -1">
        <details><summary>Advanced</summary>
          <div class="filters" style="margin-top:10px">
            {provider_chips}
            <a class="button secondary" href="/dashboard/summary">JSON summary</a>
            <a class="button secondary" href="/config/check?mode=local">Config check</a>
          </div>
        </details>
        <details><summary>Generation progress</summary>
          <pre id="manualQuizLogs" class="log-preview">No job yet.</pre>
          <details><summary>Show full logs</summary><pre id="manualQuizFullLogs">No job yet.</pre></details>
          <div id="manualQuizResult"></div>
        </details>
      </div>
    </section>
    <script>
      const manualQuizStatus = document.getElementById('manualQuizStatus');
      const manualQuizLogs = document.getElementById('manualQuizLogs');
      const manualQuizFullLogs = document.getElementById('manualQuizFullLogs');
      const manualQuizResult = document.getElementById('manualQuizResult');
      const manualGenerateButton = document.getElementById('manualGenerateButton');

      function manualQuizPayload() {{
        const modeInput = document.querySelector('input[name="manualGenerationMode"]:checked');
        const generationMode = modeInput ? modeInput.value : 'preview';
        return {{
          title: '',
          keyword: '',
          quiz_domain: '',
          quiz_tone: '',
          generation_mode: generationMode,
          source_mode: 'hotspot',
          use_llm: true,
          force_regenerate: true,
          local_hotspot: false,
          allow_fallback: false
        }};
      }}

      async function startManualQuizGeneration(payload) {{
        manualGenerateButton.disabled = true;
        manualGenerateButton.textContent = 'Generating...';
        manualQuizStatus.textContent = 'Status: running · selecting a hotspot and generating quiz content';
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
          manualQuizStatus.textContent = `Status: running · mode: ${{payload.generation_mode || 'preview'}}`;
          renderRunningJob({{job_id: data.job_id, status: data.status || 'queued', generation_mode: payload.generation_mode || 'preview', current_stage: 'queued', elapsed_seconds: 0, estimated_progress: 0, created_at: new Date().toISOString(), logs: ['queued']}});
          pollManualQuizJob(data.job_id);
        }} catch (error) {{
          manualGenerateButton.disabled = false;
          manualGenerateButton.textContent = 'Generate Next Quiz';
          manualQuizStatus.textContent = 'Failed to start generation.';
          updateManualLogs([String(error)]);
        }}
      }}

      function generateQuizFromHottestHotspot() {{
        startManualQuizGeneration(manualQuizPayload());
      }}

      async function pollManualQuizJob(jobId) {{
        const response = await fetch(`/dashboard/api/quiz-generation/${{jobId}}`);
        const payload = await response.json();
        const job = payload.data || payload;
        manualQuizStatus.textContent = `Status: ${{job.status}} · Mode: ${{job.generation_mode || 'preview'}} · Progress: ${{job.estimated_progress || 0}}%`;
        updateManualLogs(job.logs || []);
        renderRunningJob(job);
        if (job.status === 'running' || job.status === 'queued') {{
          window.setTimeout(() => pollManualQuizJob(jobId), 2000);
          return;
        }}
        manualGenerateButton.disabled = false;
        manualGenerateButton.textContent = 'Generate Next Quiz';
        if (job.status === 'success') {{
          renderManualQuizResult(job.result || {{}});
          manualQuizStatus.textContent = 'Generated. Refreshing Quiz Products...';
          window.setTimeout(() => {{
            window.location.href = `/dashboard?generated=${{encodeURIComponent(job.job_id || Date.now())}}#quiz-products`;
          }}, 1200);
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
          <div class="quiz-head"><div class="job-title">Job ${{escapeHtml(shortJobId(job.job_id || ''))}}</div><span class="badge">${{escapeHtml(job.status || 'queued')}}</span></div>
          <div class="job-mini-grid">
            ${{resultCell('model', job.actual_model || '-')}}
            ${{resultCell('elapsed', `${{job.elapsed_seconds || 0}}s`)}}
            ${{resultCell('progress', `${{job.estimated_progress || 0}}%`)}}
            ${{resultCell('mode', job.generation_mode || 'preview')}}
          </div>
          <div class="actions"><button class="secondary" type="button" onclick="cancelManualQuizJob('${{escapeAttr(job.job_id || '')}}')" ${{['success','failed','timeout','cancelled'].includes(job.status) ? 'disabled' : ''}}>Cancel</button></div>
        </article>`;
      }}

      async function cancelManualQuizJob(jobId) {{
        if (!jobId) return;
        const response = await fetch(`/dashboard/api/quiz-generation/${{jobId}}/cancel`, {{method: 'POST'}});
        const job = await response.json();
        manualGenerateButton.disabled = false;
        manualGenerateButton.textContent = 'Generate Next Quiz';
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

      function shortJobId(value) {{
        const text = String(value || '');
        return text.length > 6 ? `${{text.slice(0, 6)}}...` : text;
      }}

      function escapeHtml(value) {{
        return String(value).replace(/[&<>"']/g, char => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[char]));
      }}

      function escapeAttr(value) {{
        return escapeHtml(value).replace(/`/g, '&#96;');
      }}

      function collapseAllDetails() {{
        document.querySelectorAll('details[open]').forEach(item => item.removeAttribute('open'));
        document.querySelectorAll('[data-collapse-target]').forEach(item => item.setAttribute('hidden', 'hidden'));
      }}
    </script>
    """


def _render_debug_metadata(
    *,
    top_hotspots: str,
    latest_hotspots: str,
    ready_packages: str,
    latest_metrics: str,
    strategy_memory: str,
    next_topics: str,
    latest_content: str,
) -> str:
    return (
        "<details class='collapsible-section' id='debug-metadata'><summary>Debug Metadata</summary>"
        "<div class='accordion-body'>"
        f"<details><summary>Top Hotspots</summary>{top_hotspots}</details>"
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
        "<div class='summary-card'>"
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
        return "<details class='collapsible-section' id='raw-hotspots'><summary>Raw Hotspots</summary><div class='accordion-body'><p class='muted'>No raw hotspots match the current filters.</p></div></details>"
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
    return "<details class='collapsible-section' id='raw-hotspots'><summary>Raw Hotspots</summary><div class='accordion-body'>" + more + "<section class='raw-grid'>" + "".join(cards) + "</section></div></details>"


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
        return "<details class='collapsible-section' id='recent-sessions'><summary>Recent Sessions</summary><div class='accordion-body'><p class='muted'>No recent sessions.</p></div></details>"
    return "<details class='collapsible-section' id='recent-sessions'><summary>Recent Sessions</summary><div class='accordion-body'><table><thead><tr><th>quiz</th><th>sessions</th><th>latest</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div></details>"


def _render_access_codes(products: list[dict[str, Any]]) -> str:
    rows = []
    for product in products:
        code_count = int(product.get("access_code_count") or 0)
        latest_code = str(product.get("latest_access_code") or "")
        if not code_count and not latest_code:
            continue
        product_id = str(product.get("id") or product.get("slug") or "")
        copy_id = f"access-code-row-{product_id}"
        rows.append(
            "<tr>"
            f"<td>{escape(str(product.get('title') or 'Untitled'))}</td>"
            f"<td>{escape(str(code_count))}</td>"
            f"<td><code id='{escape(copy_id)}'>{escape(latest_code or '-')}</code></td>"
            f"<td><button class='secondary' type='button' onclick=\"copyTextById('{escape(copy_id)}')\" {'disabled' if not latest_code else ''}>Copy</button></td>"
            "</tr>"
        )
    rows = rows[:8]
    if not rows:
        return "<details class='collapsible-section' id='access-codes'><summary>Access Codes</summary><div class='accordion-body'><p class='muted'>No access codes yet.</p></div></details>"
    return (
        "<details class='collapsible-section' id='access-codes'><summary>Access Codes</summary><div class='accordion-body'>"
        "<table><thead><tr><th>quiz</th><th>codes</th><th>latest code</th><th>copy</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div></details>"
    )


def _render_quiz_products(products: list[dict[str, Any]], show_archived: bool = False) -> str:
    if not products:
        return "<section class='dashboard-section panel'><div class='section-title'><h2>Quiz Products</h2></div><p class='muted'>No quiz products yet.</p></section>"
    active_products = [item for item in products if str(item.get("status") or "active") == "active"]
    display_products = products if show_archived else active_products
    visible_products = display_products[:4]
    hidden_products = display_products[4:]
    hidden_count = len(hidden_products)
    cards = []
    hidden_cards = []
    for index, product in enumerate(visible_products + hidden_products):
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
            result_link = f"<a class='button secondary' href='/quiz/result/{escape(str(product.get('latest_session_id')))}'>Preview</a>"
        questions = product.get("question_summaries") or []
        profiles = product.get("result_profile_summaries") or []
        promotion = product.get("xhs_promotion_package") if isinstance(product.get("xhs_promotion_package"), dict) else {}
        full_xhs_copy = str(product.get("xhs_promotion_full_copy") or _xhs_full_copy_from_package(promotion, str(product.get("title") or "")))
        xhs_variants = product.get("xhs_promotion_copy_variants") if isinstance(product.get("xhs_promotion_copy_variants"), list) else []
        if not xhs_variants:
            xhs_variants = _dashboard_xhs_variants(promotion, str(product.get("title") or ""), full_xhs_copy)
        note_title = str(promotion.get("title") or _copy_lines(promotion.get("note_title_candidates")))
        note_style = str(promotion.get("style") or "")
        hashtags = " ".join(f"#{str(tag).lstrip('#')}" for tag in (promotion.get("hashtags") or []) if str(tag).strip())
        xhs_variant_cards = _render_xhs_variant_cards(product_id, xhs_variants)
        all_questions = "".join(
            f"<div class='compact-row'>{escape(str(item.get('question_order') or ''))}. {escape(str(item.get('question_text') or '')[:160])}</div>"
            for item in questions
        ) or "<p class='muted'>No questions.</p>"
        profile_preview = "".join(
            f"<div class='compact-row'><strong>{escape(str(item.get('name') or 'Untitled'))}</strong> · {escape(str(item.get('subtitle') or ''))} · {escape(', '.join(str(tag) for tag in (item.get('tags') or [])))}</div>"
            for item in profiles
        ) or "<p class='muted'>No result profiles.</p>"
        domain = metadata.get("quiz_domain") or product.get("quiz_domain") or "general"
        source = _quiz_source_label(product, metadata)
        quiz_url = str(product.get("quiz_url") or f"/quiz/{slug}")
        result_link = result_link or "<button class='secondary' type='button' disabled>Preview</button>"
        card_html = (
            "<article class='quiz-card'>"
            "<div class='quiz-head'>"
            "<div>"
            f"<div class='quiz-title'>{escape(str(product.get('title') or 'Untitled quiz'))}</div>"
            f"<div class='slug'>{escape(str(source))} · {escape(str(domain))}</div>"
            "</div>"
            f"<span class='badge ok'>{escape(str(product.get('status') or 'draft'))}</span>"
            "</div>"
            "<div class='stats-row'>"
            f"<div class='metric'><span>Questions</span><strong>{escape(str(product.get('question_count') or 0))}</strong></div>"
            f"<div class='metric'><span>Profiles</span><strong>{escape(str(product.get('result_profile_count') or 0))}</strong></div>"
            f"<div class='metric'><span>Dimensions</span><strong>{escape(str(product.get('dimension_count') or 0))}</strong></div>"
            "</div>"
            f"<div class='quiz-url'><span>{escape(quiz_url)}</span><button class='secondary icon-button' type='button' onclick=\"copyTextById('quiz-url-{escape(product_id)}')\" aria-label='Copy quiz URL'>{_copy_icon_svg()}</button></div>"
            f"<span id='quiz-url-{escape(product_id)}' style='display:none'>{escape(quiz_url)}</span>"
            "<div class='primary-actions'>"
            f"<a class='button primary' href='/quiz/{escape(slug)}'>Open quiz</a>"
            f"{result_link}"
            "<details class='menu'><summary>More</summary><div class='menu-panel'>"
            f"<form method='post' action='/dashboard/quiz-products/{escape(str(product.get('id')))}/access-code'><button type='submit'>Generate access code</button></form>"
            f"<button type='button' onclick=\"copyTextById('access-{escape(product_id)}')\">Copy Access Code</button>"
            f"<button type='button' onclick=\"copyTextById('fulfillment-{escape(product_id)}')\">Copy fulfillment message</button>"
            f"<button type='button' onclick=\"copyTextById('xhs-copy-{escape(product_id)}-1')\">Copy XHS note</button>"
            "<button type='button' disabled title='TODO: Final-mode copy refinement endpoint reserved'>Enhance Result Copy</button>"
            f"<button type='button' onclick=\"quizProductAction('{escape(product_id)}','archive')\">Archive</button>"
            f"<button type='button' onclick=\"quizProductAction('{escape(product_id)}','restore')\">Restore</button>"
            f"<button type='button' onclick=\"quizProductAction('{escape(product_id)}','delete')\">Delete</button>"
            "</div></details>"
            "</div>"
            f"<span id='access-{escape(product_id)}' style='display:none'>{escape(str(product.get('latest_access_code') or ''))}</span>"
            "<details><summary>Details</summary>"
            "<div class='result-grid'>"
            f"<div class='result-cell'><span>slug</span><strong>{escape(slug)}</strong></div>"
            f"<div class='result-cell'><span>model</span><strong>{escape(str(metadata.get('model') or 'unknown'))}</strong></div>"
            f"<div class='result-cell'><span>used_llm</span><strong>{escape(str(metadata.get('used_llm', 'unknown')))}</strong></div>"
            f"<div class='result-cell'><span>codes</span><strong>{escape(str(product.get('access_code_count') or 0))}</strong></div>"
            f"<div class='result-cell'><span>sessions</span><strong>{escape(str(product.get('session_count') or 0))}</strong></div>"
            f"<div class='result-cell'><span>created</span><strong>{escape(str(product.get('created_at') or '-')[:10])}</strong></div>"
            "</div>"
            f"<h3>Fulfillment message</h3><pre id='fulfillment-{escape(product_id)}'>{escape(delivery or 'Generate an access code to create fulfillment message.')}</pre>"
            "</details>"
            "<details><summary>XHS notes</summary>"
            "<div class='result-grid'>"
            f"<div class='result-cell'><span>title</span><strong>{escape(note_title)}</strong></div>"
            f"<div class='result-cell'><span>style</span><strong>{escape(note_style)}</strong></div>"
            f"<div class='result-cell'><span>hashtags</span><strong>{escape(hashtags)}</strong></div>"
            "</div>"
            f"{xhs_variant_cards}"
            "</details>"
            f"<details><summary>Questions</summary><div class='question-list'>{all_questions}</div></details>"
            f"<details><summary>Profiles</summary><div class='profile-list'>{profile_preview}</div></details>"
            f"<details><summary>Debug JSON</summary><pre>{escape(_json_preview(metadata))}</pre></details>"
            "</article>"
        )
        if index < 4:
            cards.append(card_html)
        else:
            hidden_cards.append(card_html)
    toolbar = (
        "<section id='quiz-products'><div class='section-title'><h2>Quiz Products</h2>"
        "<div class='section-actions'>"
        "<span class='badge'>Generated results</span>"
        "<a class='button secondary' href='/dashboard?show_archived=true'>Show archived</a>"
        "</div></div>"
    )
    more = (
        "<details class='collapsible-section' data-product-overflow><summary>"
        f"Show more products ({hidden_count})"
        "</summary><section class='quiz-grid'>"
        + "".join(hidden_cards)
        + "</section></details>"
        if hidden_count
        else ""
    )
    return (
        ""
        + toolbar
        + "<section class='quiz-grid'>"
        + "".join(cards)
        + "</section>"
        + more
        + "</section>"
        "<script>"
        "function copyTextById(id){const el=document.getElementById(id); if(!el) return; const text=el.textContent || el.innerText || ''; window.__lastCopiedText=text; document.body.dataset.lastCopiedTextLength=String(text.length); document.body.dataset.lastCopiedTextPreview=text.slice(0,80); navigator.clipboard?.writeText(text).catch(()=>{});}"
        "async function quizProductAction(id,action){if(action==='delete'&&!confirm('Archive this quiz product? DELETE is currently soft delete.')) return; const method=action==='delete'?'DELETE':'POST'; const path=action==='delete'?`/dashboard/api/quiz-products/${id}`:`/dashboard/api/quiz-products/${id}/${action}`; await fetch(path,{method}); location.reload();}"
        "</script>"
    )


def _render_xhs_variant_cards(product_id: str, variants: list[dict[str, Any]]) -> str:
    cards = []
    for index, variant in enumerate(variants[:3], start=1):
        copy_id = f"xhs-copy-{product_id}-{index}"
        label = str(variant.get("label") or f"文案 {index}")
        title = str(variant.get("title") or "")
        style = str(variant.get("style") or "")
        full_copy = str(variant.get("full_copy") or "")
        cards.append(
            "<article class='xhs-variant-card'>"
            f"<span class='badge'>{escape(label)}</span>"
            f"<h3>{escape(title)}</h3>"
            f"<div class='muted'>{escape(style)}</div>"
            f"<pre id='{escape(copy_id)}'>{escape(full_copy)}</pre>"
            f"<button class='secondary' type='button' onclick=\"copyTextById('{escape(copy_id)}')\">Copy {escape(label)}</button>"
            "</article>"
        )
    return "<div class='xhs-variant-grid'>" + "".join(cards) + "</div>"


def _dashboard_xhs_variants(package: dict[str, Any], title: str, full_copy: str) -> list[dict[str, str]]:
    variants = package.get("variants") if isinstance(package.get("variants"), list) else []
    rows: list[dict[str, str]] = []
    for index, item in enumerate(variants[:3], start=1):
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "label": str(item.get("label") or f"文案 {index}"),
                "title": str(item.get("title") or title),
                "style": str(item.get("style") or package.get("style") or ""),
                "full_copy": _xhs_full_copy_from_package(item, title),
            }
        )
    fallback_title = str(package.get("title") or title or "最近才发现这件小事很耗人")
    fallback_style = str(package.get("style") or "生活观察")
    fallback_rows = [
        {
            "label": "共鸣版",
            "title": fallback_title,
            "style": fallback_style,
            "full_copy": full_copy,
        },
        {
            "label": "讨论版",
            "title": "有些反应不是矫情，是你真的被消耗到了",
            "style": fallback_style,
            "full_copy": (
                "有些反应不是矫情，是你真的被消耗到了\n\n"
                "和朋友聊天时突然发现，同一件事有人能很快翻篇，有人却会在心里复盘很久。后来才明白，大家真正纠结的不是事情本身，而是那一瞬间暴露出来的需求没有被接住。\n\n"
                "我把那个小入口放最后，感兴趣可以自取。"
            ),
        },
        {
            "label": "生活版",
            "title": "原来我在关系里的第一反应这么固定",
            "style": fallback_style,
            "full_copy": (
                "原来我在关系里的第一反应这么固定\n\n"
                "最近开始留意自己遇到压力时的反应：有时候先解释，有时候先沉默，有时候明明心里不舒服也会先把场面维持住。看见这个规律之后，反而没那么急着责怪自己了。\n\n"
                "最后留了个小入口，无聊的时候可以看看。"
            ),
        },
    ]
    existing = {row["full_copy"] for row in rows}
    rows.extend(row for row in fallback_rows if row["full_copy"] not in existing)
    return rows[:3]


def _copy_icon_svg() -> str:
    return (
        "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' "
        "stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
        "<rect x='9' y='9' width='13' height='13' rx='2'></rect>"
        "<path d='M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1'></path>"
        "</svg>"
    )


def _quiz_source_label(product: dict[str, Any], metadata: dict[str, Any]) -> str:
    for key in ("source_keyword", "hotspot_keyword", "keyword", "refined_theme"):
        value = str(metadata.get(key) or "").strip()
        if value:
            return value[:18]
    title = str(product.get("title") or product.get("slug") or "").strip()
    if title:
        for separator in ("：", ":", "——", "-", "｜", "|"):
            if separator in title:
                title = title.split(separator, 1)[0].strip()
                break
        return title[:18]
    return "local product"


def _json_preview(value: Any) -> str:
    import json

    return json.dumps(value or {}, ensure_ascii=False, indent=2)


def _copy_lines(value: Any) -> str:
    if isinstance(value, list):
        return " / ".join(str(item) for item in value if str(item).strip())
    return str(value or "")


def _xhs_full_copy_from_package(package: dict[str, Any], title: str) -> str:
    package = _normalize_xhs_note_package(package, title)
    hashtags = package.get("hashtags") or []
    hashtag_text = " ".join(f"#{str(tag).lstrip('#')}" for tag in hashtags if str(tag).strip())
    parts = [
        str(package.get("title") or title),
        str(package.get("body_main") or ""),
        str(package.get("link_hint") or ""),
        hashtag_text,
    ]
    return "\n\n".join(part for part in parts if part).strip()


def _normalize_xhs_note_package(package: dict[str, Any], fallback_title: str) -> dict[str, Any]:
    if package.get("title") or package.get("body_main") or package.get("link_hint"):
        return {
            "title": str(package.get("title") or fallback_title),
            "body_main": str(package.get("body_main") or ""),
            "link_hint": str(package.get("link_hint") or "相关小入口放最后了，想顺手看看也可以。"),
            "hashtags": package.get("hashtags") or [],
            "style": str(package.get("style") or "生活观察"),
        }
    titles = package.get("note_title_candidates") or []
    body_parts = [str(package.get("note_opening") or "").strip(), str(package.get("note_body") or "").strip()]
    return {
        "title": str(titles[0] if isinstance(titles, list) and titles else fallback_title),
        "body_main": "\n\n".join(part for part in body_parts if part),
        "link_hint": str(package.get("soft_product_hook") or "相关小入口放最后了，想顺手看看也可以。"),
        "hashtags": package.get("hashtags") or [],
        "style": "legacy",
    }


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
