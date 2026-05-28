from __future__ import annotations

from typing import Any
from pathlib import Path

from fastapi import Body, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.auth import DashboardAuthError, require_dashboard_auth
from app.config_validation import validate_runtime_config
from app.models import (
    MetricsInsertRequest,
    QuizAccessCodeRequest,
    DashboardQuizGenerationRequest,
    QuizGenerateRequest,
    QuizSubmitRequest,
    QuizVerifyRequest,
    RawHotspotsIngestRequest,
    SeedHotspotsRequest,
    ThemeIdeasRequest,
)
from app.providers.deepseek import DeepSeekProvider
from app.providers.playwright_hotspot import PlaywrightHotspotProvider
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
from app.services.hotspot_collection_service import collect_hotspots_from_items, collect_hotspots_from_provider
from app.services.metrics_service import insert_metrics
from app.services.publish_service import get_ready_publish_packages
from app.services.quiz_pages import render_quiz_landing, render_quiz_result, render_quiz_take
from app.services.quiz_generation_runner import cancel_quiz_generation_job, get_quiz_generation_job, list_quiz_generation_jobs, start_quiz_generation_job
from app.services.quiz_product_generator import generate_quiz_product_from_hotspot
from app.services.quiz_product_service import (
    archive_quiz_product,
    build_delivery_message,
    create_access_code,
    get_quiz_by_slug,
    get_quiz_questions,
    get_result,
    restore_quiz_product,
    soft_delete_quiz_product,
    submit_quiz,
    verify_access_code,
)
from app.services.raw_hotspot_service import RawHotspotAuthError, ingest_raw_hotspots, require_raw_hotspot_ingest_auth
from app.services.review_service import review_content_packages
from app.services.strategy_service import review_strategy
from app.services.theme_discovery_service import generate_theme_ideas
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


@app.exception_handler(RawHotspotAuthError)
async def raw_hotspot_auth_exception_handler(request: Request, exc: RawHotspotAuthError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=failure(str(exc)))


def _ok(data: Any = None) -> dict[str, Any]:
    return success(data)


def _parse_url_inputs(urls_query: str | None, urls_body: list[str] | None) -> list[str] | None:
    values: list[str] = []
    if urls_body:
        values.extend(str(url).strip() for url in urls_body)
    if urls_query:
        values.extend(part.strip() for part in urls_query.split(","))
    cleaned = [url for url in values if url]
    return cleaned or None


@app.get("/health")
def health() -> dict[str, Any]:
    return _ok({"status": "ok"})


@app.get("/config/check")
def config_check(mode: str = Query(default="local", pattern="^(local|production|storage-supabase|image-openai)$")) -> dict[str, Any]:
    return _ok(validate_runtime_config(mode))


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(
    request: Request,
    provider: str | None = Query(default="mediacrawler_xhs", pattern="^(mediacrawler_xhs|manual|mock)$"),
    min_score: float | None = Query(default=None, ge=0, le=100),
    category: str | None = Query(default=None),
    show_archived: bool = Query(default=False),
) -> HTMLResponse:
    require_dashboard_auth(request)
    return HTMLResponse(render_dashboard_html(provider, min_score=min_score, category=category, show_archived=show_archived))


@app.get("/dashboard/summary")
def api_dashboard_summary(
    request: Request,
    provider: str | None = Query(default="mediacrawler_xhs", pattern="^(mediacrawler_xhs|manual|mock)$"),
    min_score: float | None = Query(default=None, ge=0, le=100),
    category: str | None = Query(default=None),
    show_archived: bool = Query(default=False),
) -> dict[str, Any]:
    require_dashboard_auth(request)
    try:
        summary = get_dashboard_summary(provider, min_score=min_score, category=category, show_archived=show_archived)
    except TypeError:
        summary = get_dashboard_summary(provider, min_score=min_score, category=category)
    return _ok(summary)


@app.get("/dashboard/strategy-memory")
def api_dashboard_strategy_memory(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    require_dashboard_auth(request)
    return _ok(get_strategy_memory(limit))


@app.get("/dashboard/ready-packages")
def api_dashboard_ready_packages(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    require_dashboard_auth(request)
    return _ok(get_ready_packages(limit))


@app.post("/dashboard/api/quiz-generation/start")
def dashboard_quiz_generation_start(request: Request, payload: DashboardQuizGenerationRequest) -> dict[str, Any]:
    require_dashboard_auth(request)
    base_url = str(request.base_url).rstrip("/")
    return start_quiz_generation_job(payload.model_dump(), base_url=base_url)


@app.get("/dashboard/api/quiz-generation/jobs")
def dashboard_quiz_generation_jobs(request: Request, limit: int = Query(default=10, ge=1, le=50)) -> list[dict[str, Any]]:
    require_dashboard_auth(request)
    return list_quiz_generation_jobs(limit=limit)


@app.get("/dashboard/api/quiz-generation/{job_id}")
def dashboard_quiz_generation_status(request: Request, job_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    job = get_quiz_generation_job(job_id)
    if not job:
        return {"job_id": job_id, "status": "not_found", "error_message": "Job not found.", "logs": []}
    return job


@app.post("/dashboard/api/quiz-generation/{job_id}/cancel")
def dashboard_quiz_generation_cancel(request: Request, job_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    job = cancel_quiz_generation_job(job_id)
    if not job:
        return {"job_id": job_id, "status": "not_found", "error_message": "Job not found.", "logs": []}
    return job


@app.post("/dashboard/api/quiz-generation/{job_id}/resume")
def dashboard_quiz_generation_resume(request: Request, job_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    source = get_quiz_generation_job(job_id)
    if not source:
        return {"job_id": job_id, "status": "not_found", "error_message": "Job not found.", "logs": []}
    payload = dict(source.get("payload") or {})
    payload["resume_from_job_id"] = job_id
    base_url = str(request.base_url).rstrip("/")
    return start_quiz_generation_job(payload, base_url=base_url)


@app.post("/dashboard/api/theme-ideas/generate")
def dashboard_theme_ideas_generate(request: Request, payload: ThemeIdeasRequest) -> list[dict[str, Any]]:
    require_dashboard_auth(request)
    return generate_theme_ideas(domain=payload.domain, count=payload.count, source=payload.source, keyword=payload.keyword)


@app.post("/dashboard/api/quiz-products/{quiz_product_id}/archive")
def dashboard_archive_quiz_product(request: Request, quiz_product_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    return {"ok": True, "quiz_product": archive_quiz_product(quiz_product_id)}


@app.post("/dashboard/api/quiz-products/{quiz_product_id}/restore")
def dashboard_restore_quiz_product(request: Request, quiz_product_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    return {"ok": True, "quiz_product": restore_quiz_product(quiz_product_id)}


@app.delete("/dashboard/api/quiz-products/{quiz_product_id}")
def dashboard_delete_quiz_product(request: Request, quiz_product_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    return {"ok": True, **soft_delete_quiz_product(quiz_product_id)}


@app.post("/dashboard/api/quiz-products/{quiz_product_id}/enhance-copy")
def dashboard_enhance_quiz_product_copy(request: Request, quiz_product_id: str) -> dict[str, Any]:
    require_dashboard_auth(request)
    return {"ok": False, "quiz_product_id": quiz_product_id, "status": "todo", "message": "Enhance Result Copy is reserved for a future Final-mode refinement job."}


@app.post("/hotspots/seed")
def api_seed_hotspots(payload: SeedHotspotsRequest) -> dict[str, Any]:
    return _ok(seed_hotspots(payload.keywords, payload.source))


@app.post("/api/hotspots/raw/ingest")
def api_ingest_raw_hotspots(request: Request, payload: RawHotspotsIngestRequest) -> dict[str, Any]:
    require_raw_hotspot_ingest_auth(request)
    return _ok(ingest_raw_hotspots(payload))


@app.post("/quiz-products/generate")
def api_generate_quiz_product(payload: QuizGenerateRequest) -> dict[str, Any]:
    return _ok(generate_quiz_product_from_hotspot(payload.hotspot_id))


@app.post("/dashboard/quiz-products/generate")
def dashboard_generate_quiz_product(request: Request, hotspot_id: str = Query(...)) -> RedirectResponse:
    require_dashboard_auth(request)
    generate_quiz_product_from_hotspot(hotspot_id)
    return RedirectResponse(url="/dashboard", status_code=303)


@app.post("/quiz-products/{quiz_product_id}/access-codes")
def api_create_quiz_access_code(quiz_product_id: str, payload: QuizAccessCodeRequest | None = None) -> dict[str, Any]:
    payload = payload or QuizAccessCodeRequest()
    code = create_access_code(quiz_product_id, max_uses=payload.max_uses)
    return _ok({"access_code": code, "delivery_message": build_delivery_message(quiz_product_id, code["access_code"])})


@app.post("/dashboard/quiz-products/{quiz_product_id}/access-code")
def dashboard_create_quiz_access_code(request: Request, quiz_product_id: str) -> RedirectResponse:
    require_dashboard_auth(request)
    create_access_code(quiz_product_id)
    return RedirectResponse(url="/dashboard", status_code=303)


@app.get("/quiz/{slug}", response_class=HTMLResponse)
def quiz_landing(slug: str) -> HTMLResponse:
    quiz = get_quiz_by_slug(slug)
    if not quiz:
        return HTMLResponse(render_quiz_landing({"title": "测试不存在", "slug": slug}, "测试不存在"), status_code=404)
    return HTMLResponse(render_quiz_landing(quiz))


@app.post("/quiz/{slug}/verify")
def quiz_verify(slug: str, payload: QuizVerifyRequest) -> dict[str, Any]:
    result = verify_access_code(slug, payload.access_code)
    return _ok({"session_id": result["session"]["id"]})


@app.get("/quiz/{slug}/take", response_class=HTMLResponse)
def quiz_take(slug: str, session_id: str = Query(...)) -> HTMLResponse:
    quiz = get_quiz_by_slug(slug)
    if not quiz:
        return HTMLResponse("Quiz not found", status_code=404)
    questions = get_quiz_questions(quiz["id"])
    return HTMLResponse(render_quiz_take(quiz, questions, session_id))


@app.post("/quiz/{slug}/submit")
def quiz_submit(slug: str, payload: QuizSubmitRequest) -> dict[str, Any]:
    return _ok(submit_quiz(payload.session_id, payload.answers))


@app.get("/quiz/result/{session_id}", response_class=HTMLResponse)
def quiz_result(session_id: str) -> HTMLResponse:
    return HTMLResponse(render_quiz_result(get_result(session_id)))


@app.post("/hotspots/collect")
def api_collect_hotspots(
    provider: str | None = Query(default=None, pattern="^(manual|mock|playwright_local|mediacrawler_xhs)$"),
    limit: int = Query(default=10, ge=1, le=100),
    yes_fetch_public_page: bool = Query(default=False),
) -> dict[str, Any]:
    if provider == "playwright_local" and not yes_fetch_public_page:
        return _ok(PlaywrightHotspotProvider().dry_run(limit=limit))
    return _ok(collect_hotspots_from_provider(provider, limit))


@app.post("/hotspots/collect-playwright")
def api_collect_playwright_hotspots(
    urls_query: str | None = Query(default=None, alias="urls"),
    limit: int = Query(default=20, ge=1, le=100),
    yes_fetch_public_page: bool = Query(default=False),
    urls_body: list[str] | None = Body(default=None, embed=True, alias="urls"),
) -> dict[str, Any]:
    urls = _parse_url_inputs(urls_query, urls_body)
    provider = PlaywrightHotspotProvider()
    if not yes_fetch_public_page:
        return _ok(provider.dry_run(urls=urls, limit=limit))
    raw_items = provider.collect(limit=limit, urls=urls)
    return _ok(collect_hotspots_from_items(raw_items, "playwright_local", limit=limit))


@app.post("/hotspots/aggregate")
def api_aggregate_hotspots(
    sources: str = Query(default="mock"),
    limit: int = Query(default=20, ge=1, le=100),
    min_score: float | None = Query(default=None, ge=0, le=100),
    yes_fetch_public_page: bool = Query(default=False),
) -> dict[str, Any]:
    if "playwright_local" in {source.strip().lower() for source in sources.split(",")} and not yes_fetch_public_page:
        return _ok(PlaywrightHotspotProvider().dry_run(limit=limit))
    return _ok(
        aggregate_hotspots_fn(
            sources=sources.split(","),
            limit=limit,
            min_score=min_score,
            allow_public_fetch=yes_fetch_public_page,
        )
    )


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
    hotspot_provider: str = Query(default="mock", pattern="^(mock|playwright_local|mediacrawler_xhs)$"),
    aggregate_hotspots: bool = Query(default=False),
    hotspot_sources: str = Query(default="mock"),
    hotspot_min_score: float | None = Query(default=50, ge=0, le=100),
    yes_fetch_public_page: bool = Query(default=False),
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
        lambda: aggregate_hotspots_fn(
            hotspot_sources.split(","),
            limit or 20,
            hotspot_min_score,
            allow_public_fetch=yes_fetch_public_page,
        ),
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
