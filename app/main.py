from __future__ import annotations

from typing import Any
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.auth import DashboardAuthError, require_dashboard_auth
from app.config_validation import validate_runtime_config
from app.models import MetricsInsertRequest, SeedHotspotsRequest
from app.providers.deepseek import DeepSeekProvider
from app.responses import failure, success
from app.services.asset_service import generate_cover_assets
from app.services.content_service import generate_content_packages
from app.services.dashboard_service import (
    get_dashboard_summary,
    get_ready_packages,
    get_strategy_memory,
    render_dashboard_html,
)
from app.services.hotspot_aggregation_service import aggregate_hotspots as aggregate_hotspots_fn
from app.services.hotspot_service import seed_hotspots
from app.services.hotspot_collection_service import collect_hotspots_from_provider
from app.services.metrics_service import insert_metrics
from app.services.publish_service import get_ready_publish_packages
from app.services.review_service import review_content_packages
from app.services.strategy_service import review_strategy
from app.services.topic_service import generate_topics_from_hotspots

app = FastAPI(title="xhs-ai-content-workflow", version="0.2.0")
Path("storage").mkdir(exist_ok=True)
app.mount("/storage", StaticFiles(directory="storage"), name="storage")


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content=failure(str(exc)))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content=failure(str(exc)))


@app.exception_handler(DashboardAuthError)
async def dashboard_auth_exception_handler(request: Request, exc: DashboardAuthError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=failure(str(exc)))


def _ok(data: Any = None) -> dict[str, Any]:
    return success(data)


@app.get("/health")
def health() -> dict[str, Any]:
    return _ok({"status": "ok"})


@app.get("/config/check")
def config_check(mode: str = Query(default="local", pattern="^(local|production|storage-supabase|image-openai)$")) -> dict[str, Any]:
    return _ok(validate_runtime_config(mode))


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request) -> HTMLResponse:
    require_dashboard_auth(request)
    return HTMLResponse(render_dashboard_html())


@app.get("/dashboard/summary")
def api_dashboard_summary(request: Request) -> dict[str, Any]:
    require_dashboard_auth(request)
    return _ok(get_dashboard_summary())


@app.get("/dashboard/strategy-memory")
def api_dashboard_strategy_memory(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    require_dashboard_auth(request)
    return _ok(get_strategy_memory(limit))


@app.get("/dashboard/ready-packages")
def api_dashboard_ready_packages(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    require_dashboard_auth(request)
    return _ok(get_ready_packages(limit))


@app.post("/hotspots/seed")
def api_seed_hotspots(payload: SeedHotspotsRequest) -> dict[str, Any]:
    return _ok(seed_hotspots(payload.keywords, payload.source))


@app.post("/hotspots/collect")
def api_collect_hotspots(
    provider: str | None = Query(default=None, pattern="^(manual|mock|apify)$"),
    limit: int = Query(default=10, ge=1, le=100),
) -> dict[str, Any]:
    return _ok(collect_hotspots_from_provider(provider, limit))


@app.post("/hotspots/aggregate")
def api_aggregate_hotspots(
    sources: str = Query(default="mock"),
    limit: int = Query(default=20, ge=1, le=100),
    min_score: float | None = Query(default=None, ge=0, le=100),
) -> dict[str, Any]:
    return _ok(aggregate_hotspots_fn(sources=sources.split(","), limit=limit, min_score=min_score))


@app.get("/hotspots/schema-check")
def api_hotspots_schema_check() -> dict[str, Any]:
    from app.db import select_rows

    required_fields = ["final_hotspot_score", "score_breakdown", "score_reasons", "source_count", "source_detail"]
    try:
        select_rows("hotspots", limit=1, order="final_hotspot_score.desc")
    except Exception as exc:
        raise RuntimeError(
            "Hotspot scoring schema is not ready. Run sql/003_add_hotspot_scoring_fields.sql in Supabase."
        ) from exc
    return _ok({"required_fields": required_fields, "migration": "sql/003_add_hotspot_scoring_fields.sql"})


@app.post("/topics/generate-from-hotspots")
def api_generate_topics_from_hotspots(limit: int = Query(default=5, ge=1, le=50)) -> dict[str, Any]:
    return _ok(generate_topics_from_hotspots(DeepSeekProvider(), limit))


@app.post("/content/generate")
def api_generate_content(limit: int = Query(default=3, ge=1, le=20)) -> dict[str, Any]:
    return _ok(generate_content_packages(DeepSeekProvider(), limit))


@app.post("/content/review")
def api_review_content(limit: int = Query(default=5, ge=1, le=50)) -> dict[str, Any]:
    return _ok(review_content_packages(limit))


@app.post("/assets/generate-cover")
def api_generate_cover_assets(
    limit: int = Query(default=3, ge=1, le=20),
    force: bool = Query(default=False),
) -> dict[str, Any]:
    return _ok(generate_cover_assets(limit, force=force))


@app.get("/publish-packages/ready")
def api_ready_publish_packages(limit: int = Query(default=5, ge=1, le=50)) -> dict[str, Any]:
    return _ok(get_ready_publish_packages(limit))


@app.post("/metrics/insert")
def api_insert_metrics(payload: MetricsInsertRequest) -> dict[str, Any]:
    return _ok(insert_metrics(payload))


@app.post("/strategy/review")
def api_strategy_review(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    return _ok(review_strategy(limit))


@app.post("/workflow/run-daily")
def api_run_daily_workflow(
    collect_hotspots: bool = Query(default=False),
    hotspot_provider: str = Query(default="mock", pattern="^(mock|apify)$"),
    aggregate_hotspots: bool = Query(default=False),
    hotspot_sources: str = Query(default="mock"),
    hotspot_min_score: float | None = Query(default=50, ge=0, le=100),
    limit: int | None = Query(default=None, ge=1, le=5),
) -> dict[str, Any]:
    topic_limit = limit or 5
    content_limit = limit or 3
    review_limit = limit or 5
    asset_limit = limit or 3
    failed_steps: list[dict[str, str]] = []

    def run_step(name: str, fn: Any) -> Any:
        try:
            return fn()
        except Exception as exc:
            failed_steps.append({"step": name, "error": str(exc)})
            return None

    hotspot_aggregation = run_step(
        "hotspot_aggregation",
        lambda: aggregate_hotspots_fn(hotspot_sources.split(","), limit or 20, hotspot_min_score),
    ) if aggregate_hotspots else None
    hotspot_collection = run_step(
        "hotspot_collection",
        lambda: collect_hotspots_from_provider(hotspot_provider, limit=limit or 20),
    ) if collect_hotspots and not aggregate_hotspots else None
    topics = run_step("topics", lambda: generate_topics_from_hotspots(DeepSeekProvider(), limit=topic_limit)) or {}
    content = run_step("content", lambda: generate_content_packages(DeepSeekProvider(), limit=content_limit)) or {}
    review = run_step("review", lambda: review_content_packages(limit=review_limit)) or {}
    assets = run_step("assets", lambda: generate_cover_assets(limit=asset_limit, force=False)) or {}
    ready_publish_packages = run_step("ready_publish_packages", lambda: get_ready_publish_packages(limit=5)) or []
    summary = {
        "hotspot_aggregation": hotspot_aggregation,
        "hotspot_collection": hotspot_collection,
        "topics": topics,
        "content": content,
        "review": review,
        "assets": assets,
        "topics_generated": topics.get("created", 0),
        "content_generated": content.get("created", 0),
        "content_reviewed": review.get("processed", 0),
        "assets_generated": assets.get("created", 0),
        "reused_assets": assets.get("reused", 0),
        "skipped_existing_assets": assets.get("reused", 0),
        "ready_publish_packages": len(ready_publish_packages),
        "failed_steps": failed_steps,
        "auto_publish": False,
    }
    return _ok(summary)


@app.post("/workflow/run-feedback-loop")
def api_run_feedback_loop(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    result = review_strategy(limit)
    return _ok(
        {
            "metrics_count": result.get("metrics_count", 0),
            "strategy_memory_created": result.get("strategy_memory_created", 0),
            "next_topics_created": result.get("next_topics_created", 0),
            "review": result.get("review", {}),
        }
    )
