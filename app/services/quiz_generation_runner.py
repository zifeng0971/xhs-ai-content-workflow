from __future__ import annotations

import threading
import uuid
import re
from datetime import UTC, datetime
from typing import Any, Callable

from app.db import insert_rows, select_rows
from app.config import get_settings
from app.services.quiz_product_generator import _fallback_spec, _slugify, generate_quiz_product_from_hotspot
from app.services.quiz_product_service import build_delivery_message, create_access_code, get_quiz_questions


QUIZ_DOMAINS = [
    "family_origin",
    "relationship",
    "workplace",
    "pet",
    "cyber_fortune",
    "city_lifestyle",
    "consumption",
    "emotion_state",
    "social_style",
    "lifestyle",
    "custom",
]

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


ProgressCallback = Callable[[str], None]


def start_quiz_generation_job(payload: dict[str, Any], *, base_url: str) -> dict[str, Any]:
    payload = _prepare_generation_payload(payload)
    job_id = uuid.uuid4().hex
    now = _now()
    generation_mode = _generation_mode_from_payload(payload)
    job = {
        "job_id": job_id,
        "status": "queued",
        "progress_stage": "queued",
        "current_stage": "queued",
        "created_at": now,
        "started_at": now,
        "finished_at": None,
        "elapsed_seconds": 0,
        "timeout_seconds": _job_timeout_seconds(generation_mode),
        "actual_model": _actual_model_for_mode(generation_mode),
        "degraded": False,
        "estimated_progress": 0,
        "generation_mode": generation_mode,
        "payload": dict(payload),
        "artifacts": _resume_artifacts_from_payload(payload),
        "current_item": "",
        "result": None,
        "error_message": "",
        "logs": ["queued"],
    }
    with JOBS_LOCK:
        JOBS[job_id] = job

    thread = threading.Thread(target=_run_job, args=(job_id, payload, base_url), daemon=True)
    thread.start()
    return {"ok": True, "job_id": job_id, "status": "queued"}


def get_quiz_generation_job(job_id: str) -> dict[str, Any] | None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job:
            _expire_job_if_needed(job)
        return _public_job(job) if job else None


def list_quiz_generation_jobs(limit: int = 10) -> list[dict[str, Any]]:
    with JOBS_LOCK:
        for job in JOBS.values():
            _expire_job_if_needed(job)
        jobs = sorted(JOBS.values(), key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return [_public_job(job) for job in jobs[:limit]]


def cancel_quiz_generation_job(job_id: str) -> dict[str, Any] | None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        if job.get("status") not in {"success", "failed", "timeout", "cancelled"}:
            job["status"] = "cancelled"
            job["finished_at"] = _now()
            job["error_message"] = "cancelled by user"
            job["logs"] = [*job.get("logs", []), "cancelled by user"]
        return _public_job(job)


def active_quiz_generation_job_count() -> int:
    with JOBS_LOCK:
        return sum(1 for job in JOBS.values() if job.get("status") in {"queued", "running"})


def run_quiz_generation_from_dashboard(
    *,
    title: str,
    keyword: str,
    quiz_domain: str,
    quiz_tone: str = "",
    use_llm: bool = True,
    force_regenerate: bool = True,
    local_hotspot: bool = True,
    allow_fallback: bool = False,
    generation_mode: str | None = None,
    source_mode: str = "manual",
    hotspot_id: str | None = None,
    selected_hotspot: dict[str, Any] | None = None,
    resume_artifacts: list[dict[str, Any]] | None = None,
    artifact_callback: Callable[[dict[str, Any]], None] | None = None,
    base_url: str = "http://127.0.0.1:8001",
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    base_url = base_url.rstrip("/")
    selected_hotspot = selected_hotspot or {}
    if source_mode == "hotspot":
        title = title.strip() or str(selected_hotspot.get("raw_title") or selected_hotspot.get("keyword") or "")
        keyword = keyword.strip() or str(selected_hotspot.get("keyword") or selected_hotspot.get("raw_title") or title)
        quiz_domain = quiz_domain.strip() or str(selected_hotspot.get("quiz_domain") or selected_hotspot.get("recommended_test_type") or selected_hotspot.get("category") or "custom")
        quiz_tone = quiz_tone.strip() or str(selected_hotspot.get("quiz_tone") or "")
    title = title.strip()
    keyword = keyword.strip() or title
    quiz_domain = quiz_domain.strip() or "custom"
    quiz_tone = quiz_tone.strip()
    if quiz_domain not in QUIZ_DOMAINS:
        quiz_domain = "custom"
    generation_mode = _generation_mode_from_payload({"generation_mode": generation_mode})

    _progress(progress_callback, "prepare")
    existing_product = None if force_regenerate else _find_quiz_by_title(title)
    if existing_product:
        product = existing_product
        questions = get_quiz_questions(str(product["id"]))
        generation_metadata = dict(product.get("generation_metadata") or {})
    else:
        if source_mode == "hotspot" and selected_hotspot:
            hotspot = _hotspot_from_selected(selected_hotspot, title=title, keyword=keyword, quiz_domain=quiz_domain, quiz_tone=quiz_tone)
            local_hotspot = False if selected_hotspot.get("id") else True
        else:
            hotspot = _local_hotspot(title=title, keyword=keyword, quiz_domain=quiz_domain, quiz_tone=quiz_tone) if local_hotspot else _get_or_create_hotspot(title, keyword, quiz_domain, quiz_tone)
        if use_llm:
            _progress(progress_callback, "generate")
            generated = generate_quiz_product_from_hotspot(
                hotspot if local_hotspot else str(hotspot["id"]),
                allow_fallback=allow_fallback,
                generation_mode=generation_mode,
                resume_artifacts=resume_artifacts,
                artifact_callback=artifact_callback,
                progress_callback=progress_callback,
            )
            product = generated["quiz_product"]
            questions = generated["questions"]
            generation_metadata = dict(generated.get("generation_metadata") or product.get("generation_metadata") or {})
        else:
            _progress(progress_callback, "fallback_fixture")
            product, questions, generation_metadata = _create_fallback_product(hotspot, title)

    _progress(progress_callback, "access_code")
    access_code = create_access_code(str(product["id"]))
    fulfillment_message = build_delivery_message(str(product["id"]), str(access_code["access_code"]))
    slug = str(product["slug"])
    quiz_url = f"{base_url}/quiz/{slug}"
    dashboard_url = f"{base_url}/dashboard"
    result = {
        "quiz_product_id": str(product["id"]),
        "title": str(product.get("title") or title),
        "slug": slug,
        "access_code": str(access_code["access_code"]),
        "quiz_url": quiz_url,
        "dashboard_url": dashboard_url,
        "fulfillment_message": fulfillment_message,
        "question_count": len(questions),
        "hotspot_source": "local" if local_hotspot else "supabase",
        "source_mode": source_mode,
        "source_hotspot_id": str(hotspot.get("id") or hotspot_id or ""),
        "source_keyword": str(hotspot.get("keyword") or keyword),
        "source_title": str(hotspot.get("raw_title") or hotspot.get("title") or title),
        "used_llm": bool(generation_metadata.get("used_llm", use_llm)),
        "used_fallback": bool(generation_metadata.get("used_fallback", False)),
        "provider": generation_metadata.get("provider"),
        "model": generation_metadata.get("model"),
        "actual_model": generation_metadata.get("actual_model") or generation_metadata.get("model") or _actual_model_for_mode(generation_mode),
        "generation_mode": generation_metadata.get("generation_mode") or generation_mode,
        "degraded": bool(generation_metadata.get("degraded", False)),
        "degraded_stage": generation_metadata.get("degraded_stage") or [],
        "self_review_score": generation_metadata.get("self_review_score"),
        "internet_sense_score": generation_metadata.get("internet_sense_score"),
        "fun_score": generation_metadata.get("fun_score"),
        "shareability_score": generation_metadata.get("shareability_score"),
        "ai_taste_risk": generation_metadata.get("ai_taste_risk"),
        "repair_count": generation_metadata.get("repair_count"),
        "stages_run": generation_metadata.get("stages_run", []),
        "total_prompt_chars": generation_metadata.get("total_prompt_chars") or generation_metadata.get("prompt_chars_total"),
        "total_response_chars": generation_metadata.get("total_response_chars") or generation_metadata.get("response_chars_total"),
        "generation_metadata": generation_metadata,
    }
    _progress(progress_callback, "final")
    return result


def _run_job(job_id: str, payload: dict[str, Any], base_url: str) -> None:
    def artifact(artifact_payload: dict[str, Any]) -> None:
        _append_job_artifact(job_id, artifact_payload)

    def progress(stage: str) -> None:
        _raise_if_job_stopped(job_id)
        if stage.startswith("log:"):
            _update_job(job_id, status="running", log=stage.removeprefix("log:"))
            return
        current_stage, current_item = _stage_and_item(stage)
        _update_job(
            job_id,
            status="running",
            progress_stage=current_stage,
            current_stage=current_stage,
            current_item=current_item,
            estimated_progress=_estimated_progress(current_stage, current_item),
            log=stage,
        )

    try:
        generation_mode = _generation_mode_from_payload(payload)
        resume_artifacts = _job_artifacts(job_id)
        _update_job(
            job_id,
            status="running",
            started_at=_now(),
            generation_mode=generation_mode,
            timeout_seconds=_job_timeout_seconds(generation_mode),
            actual_model=_actual_model_for_mode(generation_mode),
        )
        result = run_quiz_generation_from_dashboard(
            title=str(payload.get("title") or ""),
            keyword=str(payload.get("keyword") or ""),
            quiz_domain=str(payload.get("quiz_domain") or "custom"),
            quiz_tone=str(payload.get("quiz_tone") or ""),
            use_llm=bool(payload.get("use_llm", True)),
            force_regenerate=bool(payload.get("force_regenerate", True)),
            local_hotspot=bool(payload.get("local_hotspot", True)),
            allow_fallback=bool(payload.get("allow_fallback", False)),
            generation_mode=generation_mode,
            source_mode=str(payload.get("source_mode") or "manual"),
            hotspot_id=str(payload.get("hotspot_id") or ""),
            selected_hotspot=payload.get("selected_hotspot") if isinstance(payload.get("selected_hotspot"), dict) else None,
            resume_artifacts=resume_artifacts,
            artifact_callback=artifact,
            base_url=base_url,
            progress_callback=progress,
        )
    except Exception as exc:
        job = get_quiz_generation_job(job_id) or {}
        if job.get("status") in {"cancelled", "timeout"}:
            return
        stage = str(job.get("current_stage") or job.get("progress_stage") or "failed")
        _update_job(job_id, status="failed", progress_stage=stage, current_stage=stage, finished_at=_now(), error_message=str(exc), log=f"failed at {stage}: {exc}")
        return
    _update_job(
        job_id,
        status="success",
        progress_stage="success",
        current_stage="success",
        estimated_progress=100,
        finished_at=_now(),
        result=result,
        actual_model=result.get("actual_model") or result.get("model") or _actual_model_for_mode(str(result.get("generation_mode") or "")),
        degraded=bool(result.get("degraded") or (result.get("generation_metadata") or {}).get("degraded")),
        log="success",
    )


def _update_job(job_id: str, **updates: Any) -> None:
    log = updates.pop("log", None)
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        if job.get("status") in {"success", "failed", "timeout", "cancelled"} and updates.get("status") not in {None, job.get("status")}:
            return
        job.update(updates)
        if log:
            job.setdefault("logs", []).append(str(log))


def _append_job_artifact(job_id: str, artifact: dict[str, Any]) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        artifacts = list(job.get("artifacts") or [])
        artifacts.append(artifact)
        job["artifacts"] = artifacts
        job["artifact_count"] = len(artifacts)
        job["last_artifact_stage"] = artifact.get("stage")
        if artifact.get("source") == "degraded":
            job["degraded"] = True


def _job_artifacts(job_id: str) -> list[dict[str, Any]]:
    with JOBS_LOCK:
        job = JOBS.get(job_id) or {}
        return list(job.get("artifacts") or [])


def _resume_artifacts_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    resume_from_job_id = str(payload.get("resume_from_job_id") or "").strip()
    if not resume_from_job_id:
        return []
    with JOBS_LOCK:
        source = JOBS.get(resume_from_job_id) or {}
        return list(source.get("artifacts") or [])


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    item = dict(job)
    item["elapsed_seconds"] = _elapsed_seconds(item)
    item["generation_mode"] = _generation_mode_from_payload(item)
    item["timeout_seconds"] = int(item.get("timeout_seconds") or _job_timeout_seconds(str(item.get("generation_mode") or "preview")))
    item["actual_model"] = item.get("actual_model") or _actual_model_for_mode(str(item.get("generation_mode") or "preview"))
    item["degraded"] = bool(item.get("degraded") or ((item.get("result") or {}).get("generation_metadata") or {}).get("degraded"))
    item["current_stage"] = item.get("current_stage") or item.get("progress_stage") or "queued"
    item["estimated_progress"] = min(100, max(0, int(item.get("estimated_progress") or _estimated_progress(str(item["current_stage"]), str(item.get("current_item") or "")))))
    item["artifact_count"] = len(item.get("artifacts") or [])
    return item


def _elapsed_seconds(job: dict[str, Any]) -> int:
    started = _parse_time(str(job.get("started_at") or job.get("created_at") or ""))
    finished = _parse_time(str(job.get("finished_at") or "")) or datetime.now(UTC)
    if not started:
        return 0
    return max(0, int((finished - started).total_seconds()))


def _parse_time(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _prepare_generation_payload(payload: dict[str, Any]) -> dict[str, Any]:
    prepared = dict(payload)
    if str(prepared.get("source_mode") or "manual") != "hotspot":
        return prepared
    selected = _select_hotspot_for_generation(str(prepared.get("hotspot_id") or ""))
    if selected:
        prepared["selected_hotspot"] = selected
        prepared["hotspot_id"] = str(selected.get("id") or prepared.get("hotspot_id") or "")
        prepared["title"] = str(prepared.get("title") or selected.get("raw_title") or selected.get("keyword") or "热点互动测试")
        prepared["keyword"] = str(prepared.get("keyword") or selected.get("keyword") or selected.get("raw_title") or prepared["title"])
        prepared["quiz_domain"] = str(prepared.get("quiz_domain") or _domain_from_hotspot(selected))
        prepared["local_hotspot"] = False
    elif not str(prepared.get("title") or "").strip():
        prepared["title"] = "热点互动测试"
        prepared["keyword"] = "小红书热点"
        prepared["quiz_domain"] = str(prepared.get("quiz_domain") or _random_quiz_domain())
        prepared["local_hotspot"] = True
    return prepared


def _select_hotspot_for_generation(hotspot_id: str = "") -> dict[str, Any] | None:
    if hotspot_id:
        rows = select_rows("hotspots", filters={"id": f"eq.{hotspot_id}"}, limit=1)
        return rows[0] if rows else None
    try:
        rows = select_rows("hotspots", filters={"status": "neq.quiz_generated"}, limit=20, order="final_hotspot_score.desc")
    except Exception:
        rows = select_rows("hotspots", limit=20, order="created_at.desc")
    candidates = [row for row in rows if row.get("keyword") or row.get("raw_title")]
    if not candidates:
        return None
    return candidates[0]


def _domain_from_hotspot(hotspot: dict[str, Any]) -> str:
    for key in ("quiz_domain", "recommended_test_type", "category"):
        value = str(hotspot.get(key) or "").strip()
        if value in QUIZ_DOMAINS:
            return value
    return _random_quiz_domain()


def _random_quiz_domain() -> str:
    domains = [domain for domain in QUIZ_DOMAINS if domain != "custom"]
    return domains[uuid.uuid4().int % len(domains)]


def _hotspot_from_selected(selected: dict[str, Any], *, title: str, keyword: str, quiz_domain: str, quiz_tone: str) -> dict[str, Any]:
    hotspot = dict(selected)
    hotspot.setdefault("title", title)
    hotspot["keyword"] = str(hotspot.get("keyword") or keyword or title)
    hotspot["raw_title"] = str(hotspot.get("raw_title") or title)
    hotspot["raw_text"] = str(hotspot.get("raw_text") or f"Dashboard 从热点库一键生成：{title}。关键词：{keyword}。")
    hotspot["quiz_domain"] = quiz_domain
    hotspot["quiz_tone"] = quiz_tone
    return hotspot


def _normalize_stage(stage: str) -> str:
    return {
        "topic_strategist": "plan",
        "programmatic_validation": "validation",
        "repair_if_needed": "repair",
        "access_code": "save",
        "generate": "plan",
    }.get(stage, stage)


def _stage_and_item(stage: str) -> tuple[str, str]:
    if ":" not in stage:
        return _normalize_stage(stage), ""
    raw_stage, item = stage.split(":", 1)
    return _normalize_stage(raw_stage), item.strip()


def _estimated_progress(stage: str, current_item: str = "") -> int:
    stage_progress = {
        "queued": 0,
        "prepare": 5,
        "plan": 15,
        "questions": 35,
        "result_profiles": 45,
        "promotion": 78,
        "assemble": 86,
        "validation": 90,
        "repair": 94,
        "save": 97,
        "final": 99,
        "success": 100,
    }
    if stage == "result_profiles":
        match = re.search(r"(\d+)\s*/\s*(\d+)", current_item)
        if match:
            done = int(match.group(1))
            total = max(1, int(match.group(2)))
            return min(77, 45 + int((done / total) * 32))
    return stage_progress.get(stage, 10)


def _generation_mode_from_payload(payload: dict[str, Any]) -> str:
    mode = str(payload.get("generation_mode") or getattr(get_settings(), "quiz_generation_default_mode", "preview") or "preview").strip().lower()
    return mode if mode in {"preview", "final"} else "preview"


def _job_timeout_seconds(generation_mode: str | None = None) -> int:
    settings = get_settings()
    mode = str(generation_mode or getattr(settings, "quiz_generation_default_mode", "preview") or "preview").strip().lower()
    if mode == "final":
        return int(getattr(settings, "quiz_final_job_timeout_seconds", 1200) or 1200)
    return int(getattr(settings, "quiz_preview_job_timeout_seconds", 300) or 300)


def _actual_model_for_mode(generation_mode: str | None = None) -> str:
    settings = get_settings()
    mode = str(generation_mode or getattr(settings, "quiz_generation_default_mode", "preview") or "preview").strip().lower()
    if mode == "final":
        return str(getattr(settings, "quiz_final_model", "deepseek-v4-pro") or "deepseek-v4-pro")
    return str(getattr(settings, "quiz_preview_model", "deepseek-v4-flash") or "deepseek-v4-flash")


def _expire_job_if_needed(job: dict[str, Any]) -> None:
    if job.get("status") not in {"queued", "running"}:
        return
    timeout_seconds = int(job.get("timeout_seconds") or _job_timeout_seconds())
    if _elapsed_seconds(job) <= timeout_seconds:
        return
    job["status"] = "timeout"
    job["finished_at"] = _now()
    job["error_message"] = f"timeout after {timeout_seconds}s"
    job["logs"] = [*job.get("logs", []), f"timeout after {timeout_seconds}s"]


def _raise_if_job_stopped(job_id: str) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise RuntimeError("job not found")
        _expire_job_if_needed(job)
        status = str(job.get("status") or "")
    if status == "cancelled":
        raise RuntimeError("job cancelled")
    if status == "timeout":
        raise RuntimeError("job timeout")


def _progress(callback: ProgressCallback | None, stage: str) -> None:
    if callback:
        callback(stage)


def _local_hotspot(*, title: str, keyword: str, quiz_domain: str, quiz_tone: str) -> dict[str, Any]:
    return {
        "id": f"dashboard-local-{uuid.uuid4().hex[:8]}",
        "title": title,
        "keyword": keyword or title,
        "category": quiz_domain,
        "source": "local",
        "raw_title": title,
        "raw_text": f"Dashboard 手动生成热点：{title}。关键词：{keyword}。",
        "final_hotspot_score": 88,
        "score_breakdown": {"dashboard_manual": 88},
        "recommended_test_type": quiz_domain,
        "quiz_domain": quiz_domain,
        "quiz_tone": quiz_tone,
    }


def _get_or_create_hotspot(title: str, keyword: str, quiz_domain: str, quiz_tone: str) -> dict[str, Any]:
    rows = select_rows("hotspots", filters={"source": "eq.dashboard_manual", "keyword": f"eq.{keyword or title}"}, limit=1)
    if rows:
        return rows[0]
    return insert_rows(
        "hotspots",
        [
            {
                "keyword": keyword or title,
                "source": "dashboard_manual",
                "raw_title": title,
                "raw_text": f"Dashboard 手动生成热点：{title}。关键词：{keyword}。",
                "heat_score": 88,
                "final_hotspot_score": 88,
                "score_breakdown": {"dashboard_manual": 88},
                "source_count": 1,
                "source_detail": {"dashboard_manual": True},
                "category": quiz_domain,
                "status": "ready",
                "recommended_test_type": quiz_domain,
                "quiz_domain": quiz_domain,
                "quiz_tone": quiz_tone,
            }
        ],
    )[0]


def _find_quiz_by_title(title: str) -> dict[str, Any] | None:
    slug = _slugify(title)
    if not slug:
        return None
    rows = select_rows("quiz_products", filters={"slug": f"eq.{slug}"}, limit=1)
    return rows[0] if rows else None


def _create_fallback_product(hotspot: dict[str, Any], title: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    spec = _fallback_spec(hotspot)
    if title:
        spec.title = title
        spec.product_title = f"{title}专属报告"
    slug = f"{_slugify(spec.title) or 'dashboard-quiz'}-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}"
    metadata = {
        "used_llm": False,
        "used_fallback": True,
        "provider": None,
        "model": None,
        "stages_run": ["fallback_fixture"],
        "stage_metrics": [],
        "repair_count": 0,
    }
    product = insert_rows(
        "quiz_products",
        [
            {
                "hotspot_id": None if hotspot.get("source") == "local" else hotspot.get("id"),
                "title": spec.title,
                "subtitle": spec.subtitle,
                "product_title": spec.product_title,
                "product_description": spec.product_description,
                "slug": slug,
                "status": "active",
                "dimensions_json": spec.dimensions,
                "result_profiles_json": [profile.model_dump() for profile in spec.result_profiles],
                "generation_metadata": metadata,
            }
        ],
    )[0]
    questions = insert_rows(
        "quiz_questions",
        [
            {
                "quiz_product_id": product["id"],
                "question_order": index + 1,
                "question_text": question.question_text,
                "options_json": [option.model_dump() for option in question.options],
            }
            for index, question in enumerate(spec.questions)
        ],
    )
    return product, questions, metadata


def _now() -> str:
    return datetime.now(UTC).isoformat()
