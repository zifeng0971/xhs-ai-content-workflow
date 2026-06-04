from __future__ import annotations

import json
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from pydantic import ValidationError

from app.config import get_settings, normalize_deepseek_model_name
from app.db import DatabaseError, insert_rows, select_rows, update_row
from app.models import QuizProductSpec
from app.quiz_content_safety import sanitize_result_content
from app.prompts.quiz_generation_prompts import QUIZ_GENERATION_SYSTEM_PROMPT, stage_prompt
from app.providers.deepseek import DeepSeekProvider
from app.providers.llm_base import LLMProvider
from app.services.quiz_agents import AGENT_SYSTEM_PROMPTS, assemble_quiz_product
from app.services import local_quiz_store


DOMAIN_TONE_DEFAULTS = {
    "relationship": ("gentle_insight", 18),
    "family_origin": ("gentle_insight", 18),
    "workplace": ("meme_profile", 18),
    "pet": ("cute_pet", 15),
    "cyber_fortune": ("cyber_fortune", 16),
    "city_lifestyle": ("lifestyle_editorial", 18),
    "consumption": ("meme_profile", 18),
    "emotion_state": ("meme_profile", 18),
    "social_style": ("meme_profile", 18),
    "lifestyle": ("lifestyle_editorial", 18),
    "custom": ("gentle_insight", 18),
}

QUESTION_BATCH_SIZE = 2
PROFILE_BATCH_SIZE = 1
OPTION_LABELS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GENERATION_MODES = {"preview", "final"}
PREVIEW_QUESTION_COUNT = 15
PREVIEW_PROFILE_COUNT = 6
ArtifactCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class QuizGeneration:
    spec: QuizProductSpec
    metadata: dict[str, Any]


class AgentOutputNormalizationError(RuntimeError):
    pass


def generate_quiz_product_from_hotspot(
    hotspot_id: str | dict[str, Any],
    llm: LLMProvider | None = None,
    *,
    allow_fallback: bool = False,
    generation_mode: str | None = None,
    resume_artifacts: list[dict[str, Any]] | None = None,
    artifact_callback: ArtifactCallback | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    hotspot_is_local = isinstance(hotspot_id, dict)
    if hotspot_is_local:
        hotspot = hotspot_id
    else:
        hotspots = select_rows("hotspots", filters={"id": f"eq.{hotspot_id}"}, limit=1)
        if not hotspots:
            raise RuntimeError(f"Hotspot not found: {hotspot_id}")
        hotspot = hotspots[0]
    generation = _generate_spec(
        hotspot,
        llm or _quiz_generation_llm(generation_mode),
        allow_fallback=allow_fallback,
        generation_mode=generation_mode,
        resume_artifacts=resume_artifacts,
        artifact_callback=artifact_callback,
        progress_callback=progress_callback,
    )
    spec = generation.spec
    slug = _unique_slug(spec.title or hotspot.get("keyword") or "quiz")
    product_id = str(uuid.uuid4())
    product_payload = {
        "id": product_id,
        "hotspot_id": None if hotspot_is_local else hotspot.get("id"),
        "title": spec.title,
        "subtitle": spec.subtitle,
        "product_title": spec.product_title,
        "product_description": spec.product_description,
        "slug": slug,
        "status": "active",
        "dimensions_json": spec.dimensions,
        "result_profiles_json": [profile.model_dump() for profile in spec.result_profiles],
        "xhs_promotion_package_json": spec.xhs_promotion_package.model_dump(),
        "generation_metadata": generation.metadata,
    }
    question_rows = [
        {
            "id": str(uuid.uuid4()),
            "quiz_product_id": product_id,
            "question_order": index + 1,
            "question_text": question.question_text,
            "options_json": [option.model_dump() for option in question.options],
        }
        for index, question in enumerate(spec.questions)
    ]
    try:
        product = insert_rows("quiz_products", [product_payload], retry_count=2, idempotent=True)[0]
        questions = insert_rows("quiz_questions", question_rows, retry_count=2, idempotent=True)
        if not hotspot_is_local:
            update_row("hotspots", hotspot["id"], {"status": "quiz_generated"})
    except DatabaseError as exc:
        generation.metadata["local_persistence"] = True
        generation.metadata["local_persistence_reason"] = str(exc)
        product_payload["generation_metadata"] = generation.metadata
        product = local_quiz_store.save_quiz_product(product_payload, question_rows)
        questions = question_rows
    return {"quiz_product": product, "questions": questions, "generation_metadata": generation.metadata}


def _generate_spec(
    hotspot: dict[str, Any],
    llm: LLMProvider,
    *,
    allow_fallback: bool = False,
    generation_mode: str | None = None,
    resume_artifacts: list[dict[str, Any]] | None = None,
    artifact_callback: ArtifactCallback | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> QuizGeneration:
    generation_mode = _normalize_generation_mode(generation_mode)
    _apply_generation_mode(llm, generation_mode)
    provider = _provider_name(llm)
    settings = get_settings()
    requested_model = _requested_model_for_mode(generation_mode)
    model = str(getattr(llm, "model", "") or requested_model or getattr(settings, "deepseek_model_fast", "") or "")
    max_tokens = _quiz_generation_max_tokens(generation_mode)
    kwargs: dict[str, Any] = {"temperature": 0.72}
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    started = time.perf_counter()
    stage_metrics: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    def record_artifact(artifact: dict[str, Any]) -> None:
        artifacts.append(artifact)
        if artifact_callback:
            artifact_callback(artifact)

    try:
        spec, review, repair_count = _run_staged_generation(
            hotspot,
            llm,
            kwargs,
            stage_metrics,
            progress_callback,
            generation_mode=generation_mode,
            resume_artifacts=resume_artifacts,
            artifact_callback=record_artifact,
        )
    except Exception as exc:
        elapsed_ms = _elapsed_ms(started)
        if stage_metrics:
            last = stage_metrics[-1]
            _log_llm_call(
                stage=str(last.get("stage") or "generate"),
                agent=str(last.get("agent") or _stage_agent(str(last.get("stage") or "generate"))),
                provider=provider,
                model=model,
                prompt_chars=int(last.get("prompt_chars") or 0),
                response_chars=int(last.get("response_chars") or 0),
                elapsed_ms=int(last.get("elapsed_ms") or elapsed_ms),
                usage=last.get("usage"),
                request_config=last,
            )
        else:
            _log_llm_call(stage="generate", agent="generate", provider=provider, model=model, prompt_chars=0, response_chars=0, elapsed_ms=elapsed_ms, usage=None, request_config={})
        if not allow_fallback:
            raise
        fallback_reason = f"{type(exc).__name__}: {exc}"
        print(f"[LLM][quiz_generation][fallback] reason={fallback_reason} fallback=true")
        return QuizGeneration(
            spec=_fallback_spec(hotspot),
            metadata=_generation_metadata(
                llm=llm,
                provider=provider,
                model=model,
                requested_model=requested_model,
                stage_metrics=stage_metrics,
                elapsed_ms_total=elapsed_ms,
                used_fallback=True,
                fallback_reason=fallback_reason,
                review={},
                repair_count=0,
                quality_issues=[fallback_reason],
                generation_mode=generation_mode,
                artifacts=artifacts,
            ),
        )
    elapsed_ms = _elapsed_ms(started)
    for metric in stage_metrics:
        _log_llm_call(
            stage=str(metric["stage"]),
            agent=str(metric.get("agent") or _stage_agent(str(metric["stage"]))),
            provider=provider,
            model=model,
            prompt_chars=int(metric["prompt_chars"]),
            response_chars=int(metric["response_chars"]),
            elapsed_ms=int(metric["elapsed_ms"]),
            usage=metric.get("usage"),
            request_config=metric,
        )
    return QuizGeneration(
        spec=spec,
        metadata=_generation_metadata(
            llm=llm,
            provider=provider,
            model=model,
            requested_model=requested_model,
            stage_metrics=stage_metrics,
            elapsed_ms_total=elapsed_ms,
            used_fallback=False,
            fallback_reason=None,
            review=review,
            repair_count=repair_count,
            quality_issues=[],
            generation_mode=generation_mode,
            artifacts=artifacts,
        ),
    )


def _run_staged_generation(
    hotspot: dict[str, Any],
    llm: LLMProvider,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None] | None = None,
    generation_mode: str = "final",
    resume_artifacts: list[dict[str, Any]] | None = None,
    artifact_callback: ArtifactCallback | None = None,
) -> tuple[QuizProductSpec, dict[str, Any], int]:
    generation_mode = _normalize_generation_mode(generation_mode)
    if generation_mode == "preview":
        return _run_preview_generation(
            hotspot,
            llm,
            kwargs,
            stage_metrics,
            progress_callback,
            resume_artifacts=resume_artifacts,
            artifact_callback=artifact_callback,
        )
    resumed = _resume_artifacts_by_stage(resume_artifacts)
    context = _user_prompt(hotspot)
    try:
        theme = _stage_output_or_call(
            "topic_strategist",
            llm,
            stage_prompt(
                "topic_strategist",
                context,
                "输出 JSON object，字段：refined_theme,target_user,content_angle,emotional_hook,xhs_discussion_angle,risk_notes。",
            ),
            kwargs,
            stage_metrics,
            progress_callback,
            agent="topic_strategist",
            artifact_callback=artifact_callback,
            resume_artifacts=resumed,
        )
    except Exception as exc:
        theme = _preview_fallback_theme(hotspot, str(exc))
        _record_artifact(artifact_callback, "topic_strategist", raw_output_json={"error": str(exc)}, normalized_json=theme, validation_errors=[str(exc)], source="degraded")
        _record_degraded_metric(stage_metrics, llm, "topic_strategist", "topic_strategist", str(exc))
        if progress_callback:
            progress_callback(f"log:degraded stage=topic_strategist agent=topic_strategist reason={exc}")
    try:
        plan = _stage_output_or_call(
            "plan",
            llm,
            stage_prompt(
                "plan",
                context,
                f"topic_strategy JSON：{json.dumps(theme, ensure_ascii=False)}\n"
                "输出 JSON object，字段：title, subtitle, quiz_domain, quiz_tone, dimensions(6个), "
                "result_profile_blueprints(8个), xhs_promotion_angle, visual_style, scoring_strategy。",
            ),
            kwargs,
            stage_metrics,
            progress_callback,
            agent="product_designer",
            artifact_callback=artifact_callback,
            resume_artifacts=resumed,
        )
    except Exception as exc:
        plan = _preview_fallback_plan(hotspot, str(exc))
        _record_artifact(artifact_callback, "plan", raw_output_json={"error": str(exc)}, normalized_json=plan, validation_errors=[str(exc)], source="degraded")
        _record_degraded_metric(stage_metrics, llm, "plan", "product_designer", str(exc))
        if progress_callback:
            progress_callback(f"log:degraded stage=plan agent=product_designer reason={exc}")
    plan = _with_profile_blueprints(plan, artifact_callback=artifact_callback, resume_artifacts=resumed)
    resumed_questions = resumed.get("questions")
    if resumed_questions and isinstance(resumed_questions.get("normalized_json"), dict):
        questions_payload = {"questions": list(resumed_questions["normalized_json"].get("questions") or [])}
        _record_artifact(artifact_callback, "questions", raw_output_json=resumed_questions.get("raw_output_json") or questions_payload, normalized_json=questions_payload, source="resumed")
    else:
        try:
            questions_payload = {"questions": _generate_questions_in_batches(hotspot, plan, context, llm, kwargs, stage_metrics, progress_callback, generation_mode=generation_mode)}
        except Exception as exc:
            if generation_mode != "preview":
                raise
            questions_payload = {"questions": [question.model_dump() for question in _fallback_spec(hotspot).questions]}
            _record_artifact(artifact_callback, "questions", raw_output_json={"error": str(exc)}, normalized_json=questions_payload, validation_errors=[str(exc)], source="degraded")
        _record_artifact(
            artifact_callback,
            "questions",
            raw_output_json=questions_payload,
            normalized_json={"questions": _normalize_questions(questions_payload["questions"], _normalize_dimensions(plan.get("dimensions")))},
            source="generated",
        )
    resumed_profiles = resumed.get("result_profiles")
    if resumed_profiles and isinstance(resumed_profiles.get("normalized_json"), dict):
        profiles_payload = {"result_profiles": list(resumed_profiles["normalized_json"].get("result_profiles") or [])}
        _record_artifact(artifact_callback, "result_profiles", raw_output_json=resumed_profiles.get("raw_output_json") or profiles_payload, normalized_json=profiles_payload, source="resumed")
    else:
        profiles_payload = {
            "result_profiles": _generate_profiles_in_batches(
                plan,
                context,
                llm,
                kwargs,
                stage_metrics,
                progress_callback,
                generation_mode=generation_mode,
                artifact_callback=artifact_callback,
                resume_artifacts=resumed,
            )
        }
        _record_artifact(artifact_callback, "result_profiles", raw_output_json=profiles_payload, normalized_json=profiles_payload, source="generated")
    try:
        with _bulk_generation_stage_overrides(llm, generation_mode, _promotion_timeout_seconds(generation_mode), _promotion_max_retries(generation_mode)):
            promotion = _stage_output_or_call(
                "promotion",
                llm,
                stage_prompt(
                    "promotion",
                    context,
                    f"根据 plan 生成小红书推广包。plan JSON：{json.dumps(plan, ensure_ascii=False)}\n"
                    "为同一套测试写 3 篇角度不同的正常小红书笔记，再在最后轻轻挂测试入口。"
                    "输出 JSON object：{\"xhs_promotion_package\":{title,body_main,link_hint,hashtags,style,variants}}。"
                    "variants 必须刚好 3 个，每个含 label,title,body_main,link_hint,hashtags,style，角度分别偏共鸣故事、冲突讨论、轻生活观察。"
                    "title 像普通小红书笔记标题，围绕生活痛点、情绪共鸣、关系困惑、性格观察或职场状态。"
                    "body_main 是正常笔记正文，包含具体生活场景或情绪观察，不包含链接提示，也不要提测试/链接/点击/入口/体验/产品/平台/我们。"
                    "link_hint 是最后一句低调入口提示，不要硬广，不要快来测、超准、立即测试；三篇不能只是换标题。",
                ),
                kwargs,
                stage_metrics,
                progress_callback,
                agent="xhs_promotion_writer",
                artifact_callback=artifact_callback,
                resume_artifacts=resumed,
                normalizer=lambda raw: {"xhs_promotion_package": _normalize_promotion(raw)},
                max_retries=_promotion_max_retries(generation_mode),
            )
    except Exception as exc:
        promotion = _preview_safe_promotion_payload({"xhs_promotion_package": {}}, hotspot)
        _record_artifact(artifact_callback, "promotion", raw_output_json={"error": str(exc)}, normalized_json=promotion, validation_errors=[str(exc)], source="degraded")
        _record_degraded_metric(stage_metrics, llm, "promotion", "xhs_promotion_writer", str(exc))
        if progress_callback:
            progress_callback(f"log:degraded stage=promotion agent=xhs_promotion_writer reason={exc}")
    _record_stage("assemble", llm, stage_metrics, progress_callback=progress_callback)
    assembled = _assemble_quiz_product(plan, questions_payload, profiles_payload, promotion)
    validation_errors: list[str] = []
    try:
        spec = QuizProductSpec.model_validate(assembled)
    except ValidationError as exc:
        validation_errors = _validation_error_lines(exc)
        _record_artifact(artifact_callback, "assemble", raw_output_json=assembled, normalized_json=assembled, validation_errors=validation_errors, source="generated")
        raise AgentOutputNormalizationError(_quiz_spec_validation_error_message(exc, assembled)) from exc
    _apply_product_text_guardrails(spec)
    _record_artifact(artifact_callback, "assemble", raw_output_json=assembled, normalized_json=assembled, validation_errors=validation_errors, source="generated")
    _record_stage("programmatic_validation", llm, stage_metrics, progress_callback=progress_callback)
    question_ux_issues = _apply_question_ux_guardrails(spec)
    issues = _validate_quiz_quality(spec, generation_mode=generation_mode)
    issues = [*question_ux_issues, *issues]
    _record_critic_artifact(artifact_callback, "programmatic_schema_critic", issues)
    product_logic_issues = _product_logic_issues(spec)
    safety_style_issues = _safety_style_issues(spec)
    _record_critic_artifact(artifact_callback, "product_logic_critic", product_logic_issues)
    _record_critic_artifact(artifact_callback, "safety_style_critic", safety_style_issues)
    issues = [*issues, *product_logic_issues, *safety_style_issues]
    review = {}
    if generation_mode == "final":
        review = _self_review(llm, kwargs, stage_metrics, spec, issues, progress_callback, generation_mode=generation_mode)
        _record_artifact(artifact_callback, "internet_sense_critic", raw_output_json=review, normalized_json=review, validation_errors=[], source="generated")
        _record_stage("repair_if_needed", llm, stage_metrics, progress_callback=progress_callback)
    gate_issues = _final_quality_gate_issues(issues, review) if generation_mode == "final" else []
    repair_count = 0
    max_repairs = 1 if generation_mode == "final" else 0
    while gate_issues and repair_count < max_repairs:
        repair_count += 1
        try:
            with _bulk_generation_stage_overrides(llm, generation_mode, _repair_timeout_seconds(generation_mode), _repair_max_retries(generation_mode)):
                repaired = _call_stage(
                    "repair",
                    llm,
                    stage_prompt(
                        "repair",
                        context,
                        "修复完整 quiz product JSON。只输出完整 QuizProductSpec JSON object。\n"
                        f"issues={json.dumps(issues[:30], ensure_ascii=False)}\n"
                        f"self_review={json.dumps(_compact_review_for_repair(review), ensure_ascii=False)}\n"
                        f"quiz_review_packet={json.dumps(_compact_review_payload(spec), ensure_ascii=False)}\n"
                        "保留原 schema 字段，重点改 title/subtitle/questions/options/result_profiles/xhs_promotion_package。",
                    ),
                    kwargs,
                    stage_metrics,
                    progress_callback,
                    agent="repair_agent",
                )
        except Exception as exc:
            reason = str(exc)
            _record_artifact(artifact_callback, "repair", raw_output_json={"error": reason}, normalized_json=spec.model_dump(), validation_errors=[reason], source="degraded")
            _record_degraded_metric(stage_metrics, llm, "repair", "repair_agent", reason)
            if progress_callback:
                progress_callback(f"log:degraded stage=repair agent=repair_agent reason={reason}")
            break
        normalized_repaired = normalize_quiz_agent_outputs(repaired)
        try:
            spec = QuizProductSpec.model_validate(normalized_repaired)
        except ValidationError as exc:
            reason = _quiz_spec_validation_error_message(exc, normalized_repaired)
            _record_artifact(artifact_callback, "repair", raw_output_json=repaired, normalized_json=normalized_repaired, validation_errors=[reason], source="degraded")
            _record_degraded_metric(stage_metrics, llm, "repair", "repair_agent", reason)
            if progress_callback:
                progress_callback(f"log:degraded stage=repair agent=repair_agent reason={reason}")
            break
        _apply_product_text_guardrails(spec)
        _record_stage("programmatic_validation", llm, stage_metrics, progress_callback=progress_callback)
        issues = _validate_quiz_quality(spec, generation_mode=generation_mode)
        review = _self_review(llm, kwargs, stage_metrics, spec, issues, progress_callback, generation_mode=generation_mode)
        gate_issues = _final_quality_gate_issues(issues, review)
    _record_stage("final_quality_gate", llm, stage_metrics, progress_callback=progress_callback)
    if gate_issues:
        review["final_quality_gate_warnings"] = gate_issues
        _record_artifact(artifact_callback, "final_quality_gate", raw_output_json={"issues": gate_issues, "self_review": review}, normalized_json={"accepted_with_warnings": True, "issues": gate_issues}, validation_errors=gate_issues, source="degraded")
        _record_degraded_metric(stage_metrics, llm, "final_quality_gate", "quality_gate", "; ".join(gate_issues[:5]))
    return spec, review, repair_count


def _call_stage(
    stage: str,
    llm: LLMProvider,
    user_prompt: str,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None] | None = None,
    agent: str | None = None,
) -> dict[str, Any]:
    if progress_callback:
        progress_callback(stage)
    started = time.perf_counter()
    system_prompt = AGENT_SYSTEM_PROMPTS.get(agent or stage, QUIZ_GENERATION_SYSTEM_PROMPT)
    prompt_chars = len(system_prompt) + len(user_prompt)
    started_at = _now_iso()
    try:
        result = llm.generate_json(system_prompt, user_prompt, stage=stage, agent=agent or _stage_agent(stage), batch_index=kwargs.pop("_batch_index", None), **kwargs)
    except Exception as exc:
        metric = _stage_metric(stage, llm, prompt_chars, 0, _elapsed_ms(started), None, False, agent=agent, started_at=started_at, reason=str(exc))
        stage_metrics.append(metric)
        if progress_callback:
            progress_callback(f"log:{_format_stage_log(metric)}")
        raise RuntimeError(f"LLM stage {stage} failed: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"LLM stage {stage} did not return a JSON object.")
    metric = _stage_metric(stage, llm, prompt_chars, _response_chars(llm, result), _elapsed_ms(started), getattr(llm, "last_usage", None), True, agent=agent, started_at=started_at)
    stage_metrics.append(metric)
    if progress_callback:
        progress_callback(f"log:{_format_stage_log(metric)}")
    return result


def _stage_output_or_call(
    stage: str,
    llm: LLMProvider,
    user_prompt: str,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None] | None = None,
    agent: str | None = None,
    *,
    artifact_callback: ArtifactCallback | None = None,
    resume_artifacts: dict[str, dict[str, Any]] | None = None,
    normalizer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    max_retries: int = 0,
) -> dict[str, Any]:
    resumed = (resume_artifacts or {}).get(stage)
    if resumed and resumed.get("normalized_json"):
        _record_artifact(
            artifact_callback,
            stage,
            raw_output_json=resumed.get("raw_output_json") or resumed.get("normalized_json"),
            normalized_json=resumed.get("normalized_json") or {},
            validation_errors=resumed.get("validation_errors") or [],
            source="resumed",
        )
        _record_stage(stage, llm, stage_metrics, progress_callback=progress_callback)
        return dict(resumed.get("normalized_json") or {})
    last_error = ""
    for attempt in range(max(0, max_retries) + 1):
        validation_errors: list[str] = []
        try:
            raw = _call_stage(stage, llm, user_prompt, kwargs, stage_metrics, progress_callback, agent=agent)
        except Exception as exc:
            raw = {"error": str(exc)}
            normalized = {}
            validation_errors = [str(exc)]
            last_error = str(exc)
            _record_artifact(
                artifact_callback,
                stage,
                raw_output_json=raw,
                normalized_json=normalized,
                validation_errors=validation_errors,
                source="generated",
            )
            if attempt < max_retries and progress_callback:
                progress_callback(f"log:retry stage={stage} agent={agent} retry_count={attempt + 1} reason={validation_errors[0]}")
            continue
        try:
            normalized = normalizer(raw) if normalizer else dict(raw)
        except Exception as exc:
            normalized = {}
            validation_errors = [str(exc)]
            last_error = str(exc)
        _record_artifact(
            artifact_callback,
            stage,
            raw_output_json=raw,
            normalized_json=normalized,
            validation_errors=validation_errors,
            source="generated",
        )
        if not validation_errors:
            return normalized
        if attempt < max_retries and progress_callback:
            progress_callback(f"log:retry stage={stage} agent={agent} retry_count={attempt + 1} reason={validation_errors[0]}")
    raise AgentOutputNormalizationError(f"stage={stage} normalization failed: {last_error}")


def _call_preview_stage(
    stage: str,
    llm: LLMProvider,
    user_prompt: str,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None],
    *,
    agent: str,
    fallback: Callable[[str], dict[str, Any]],
    artifact_callback: ArtifactCallback | None = None,
    normalizer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bool]:
    last_error: Exception | None = None
    retry_count = _promotion_retry_count() if stage == "promotion" else _llm_stage_max_retries()
    for attempt in range(retry_count + 1):
        try:
            # Preview owns retry at this wrapper level so LLM_STAGE_MAX_RETRIES
            # is the total stage retry count, not provider retries multiplied
            # by wrapper retries.
            with _llm_stage_overrides(llm, _llm_stage_timeout_seconds(), 0):
                raw = _call_stage(stage, llm, user_prompt, kwargs, stage_metrics, progress_callback, agent=agent)
            normalized = normalizer(raw) if normalizer else raw
            _record_artifact(artifact_callback, stage, raw_output_json=raw, normalized_json=normalized, validation_errors=[], source="generated")
            return normalized, False
        except Exception as exc:
            last_error = exc
            if attempt < retry_count:
                if progress_callback:
                    progress_callback(f"log:retry preview stage={stage} agent={agent} retry_count={attempt + 1} reason={exc}")
                continue
    reason = str(last_error or "unknown preview stage failure")
    degraded = fallback(reason)
    _record_artifact(
        artifact_callback,
        stage,
        raw_output_json={"error": reason},
        normalized_json=degraded,
        validation_errors=[reason],
        source="degraded",
    )
    _record_degraded_metric(stage_metrics, llm, stage, agent, reason)
    if progress_callback:
        progress_callback(f"log:degraded stage={stage} agent={agent} actual_model={getattr(llm, 'model', '')} reason={reason}")
    return degraded, True


def _record_degraded_metric(stage_metrics: list[dict[str, Any]], llm: LLMProvider, stage: str, agent: str, reason: str) -> None:
    stage_metrics.append(_stage_metric(stage, llm, 0, 0, 0, None, True, agent=agent, degraded=True, reason=reason))


def _record_artifact(
    artifact_callback: ArtifactCallback | None,
    stage: str,
    *,
    raw_output_json: Any,
    normalized_json: Any,
    validation_errors: list[str] | None = None,
    source: str = "generated",
) -> None:
    if not artifact_callback:
        return
    artifact_callback(
        {
            "stage": stage,
            "agent": _stage_agent(stage),
            "source": source,
            "success": not validation_errors,
            "raw_output_json": raw_output_json,
            "normalized_json": normalized_json,
            "validation_errors": validation_errors or [],
            "created_at": int(time.time()),
        }
    )


def _resume_artifacts_by_stage(artifacts: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    by_stage: dict[str, dict[str, Any]] = {}
    for artifact in artifacts or []:
        if not isinstance(artifact, dict) or artifact.get("success") is False:
            continue
        stage = str(artifact.get("stage") or "")
        if stage:
            by_stage[stage] = artifact
    return by_stage


def _with_profile_blueprints(
    plan: dict[str, Any],
    *,
    artifact_callback: ArtifactCallback | None,
    resume_artifacts: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    resumed = (resume_artifacts or {}).get("result_blueprints")
    if resumed and isinstance(resumed.get("normalized_json"), dict):
        normalized = dict(resumed["normalized_json"])
        if normalized.get("result_profile_blueprints"):
            plan = dict(plan)
            plan["result_profile_blueprints"] = normalized["result_profile_blueprints"]
            _record_artifact(artifact_callback, "result_blueprints", raw_output_json=normalized, normalized_json=normalized, source="resumed")
            return plan
    blueprints = list(plan.get("result_profile_blueprints") or [])
    if not blueprints:
        blueprints = [{"key": f"profile_{index}", "name": f"结果画像 {index}"} for index in range(1, 9)]
    normalized = {"result_profile_blueprints": _normalize_profile_blueprints(blueprints)}
    plan = dict(plan)
    plan["result_profile_blueprints"] = normalized["result_profile_blueprints"]
    _record_artifact(artifact_callback, "result_blueprints", raw_output_json={"result_profile_blueprints": blueprints}, normalized_json=normalized, source="generated")
    return plan


def _normalize_profile_blueprints(items: list[Any]) -> list[dict[str, Any]]:
    blueprints: list[dict[str, Any]] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            item = {"name": str(item)}
        name = str(_first_value(item, ["name", "title", "result_name"], f"结果画像 {index}"))
        key = str(_first_value(item, ["key", "id", "slug"], "") or _slugify(name) or f"profile_{index}")
        blueprints.append({"key": key, "name": name, "subtitle": str(item.get("subtitle") or item.get("tagline") or ""), "tags": _split_tags(item.get("tags") or [])})
    return blueprints[:10]


def _run_preview_generation(
    hotspot: dict[str, Any],
    llm: LLMProvider,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None] | None = None,
    *,
    resume_artifacts: list[dict[str, Any]] | None = None,
    artifact_callback: ArtifactCallback | None = None,
) -> tuple[QuizProductSpec, dict[str, Any], int]:
    callback = progress_callback or (lambda stage: None)
    resumed = _resume_artifacts_by_stage(resume_artifacts)
    context = _user_prompt(hotspot)
    degraded_flags: dict[str, Any] = {}

    theme, degraded = _preview_resume_or_call(
        "topic_strategist",
        resumed,
        llm,
        stage_prompt("topic_strategist", context, "输出短 JSON：refined_theme,target_user,content_angle,emotional_hook,xhs_discussion_angle,risk_notes。"),
        kwargs,
        stage_metrics,
        callback,
        agent="topic_strategist",
        fallback=lambda reason: _preview_fallback_theme(hotspot, reason),
        artifact_callback=artifact_callback,
    )
    if degraded:
        degraded_flags["degraded_topic"] = True

    plan_prompt = (
        f"topic_strategy JSON：{json.dumps(theme, ensure_ascii=False)}\n"
        "Preview 模式：输出 JSON object，字段 title,subtitle,product_title,product_description,quiz_domain,quiz_tone,"
        "dimensions(6个),result_profile_blueprints(只要6个),xhs_promotion_angle,visual_style,scoring_strategy。"
    )
    plan, degraded = _preview_resume_or_call(
        "plan",
        resumed,
        llm,
        stage_prompt("plan", context, plan_prompt),
        kwargs,
        stage_metrics,
        callback,
        agent="product_designer",
        fallback=lambda reason: _preview_fallback_plan(hotspot, reason),
        artifact_callback=artifact_callback,
    )
    if degraded:
        degraded_flags["degraded_plan"] = True
    plan = _preview_plan_shape(plan, hotspot)
    plan = _with_profile_blueprints(plan, artifact_callback=artifact_callback, resume_artifacts=resumed)
    plan["result_profile_blueprints"] = list(plan.get("result_profile_blueprints") or [])[:PREVIEW_PROFILE_COUNT]

    questions_prompt = (
        f"根据 plan 一次生成 {PREVIEW_QUESTION_COUNT} 道题。plan JSON：{json.dumps(_plan_brief(plan), ensure_ascii=False)}\n"
        "输出 JSON object：{\"questions\":[...]}。每题3-5个选项，每个 option 有 label,text,emoji,scores；scores 影响2-3个维度。"
    )
    questions_payload, degraded = _preview_resume_or_call(
        "questions",
        resumed,
        llm,
        stage_prompt("questions", context, questions_prompt),
        kwargs,
        stage_metrics,
        callback,
        agent="question_writer",
        fallback=lambda reason: {"questions": _preview_degraded_questions(hotspot, _normalize_dimensions(plan.get("dimensions")), reason)},
        artifact_callback=artifact_callback,
        normalizer=lambda raw: {"questions": _normalize_questions(list(raw.get("questions") or raw.get("items") or []), _normalize_dimensions(plan.get("dimensions")))[:PREVIEW_QUESTION_COUNT]},
    )
    if degraded:
        degraded_flags["degraded_questions"] = True

    profiles_prompt = (
        f"根据 plan 一次生成 {PREVIEW_PROFILE_COUNT} 个短结果 profile。plan JSON：{json.dumps(_plan_brief(plan), ensure_ascii=False)}\n"
        f"blueprints：{json.dumps(plan.get('result_profile_blueprints') or [], ensure_ascii=False)}\n"
        "输出 JSON object：{\"result_profiles\":[...]}。detailed_description 80-150 中文字符，advice 30-60 中文字符。"
        "dimension_vector 和 dimension_analysis 覆盖全部 dimensions。"
    )
    profiles_payload, degraded = _preview_resume_or_call(
        "result_profiles",
        resumed,
        llm,
        stage_prompt("result_profiles", context, profiles_prompt),
        kwargs,
        stage_metrics,
        callback,
        agent="compact_result_profile_writer",
        fallback=lambda reason: {"result_profiles": _preview_degraded_profiles(plan, reason)},
        artifact_callback=artifact_callback,
        normalizer=lambda raw: {
            "result_profiles": _compact_generated_preview_profiles(
                _normalize_result_profiles(list(raw.get("result_profiles") or raw.get("profiles") or []), _normalize_dimensions(plan.get("dimensions")))[:PREVIEW_PROFILE_COUNT]
            )
        },
    )
    if degraded:
        degraded_flags["degraded_profiles"] = True

    promotion_prompt = (
        f"根据 preview plan 生成短推广包。plan JSON：{json.dumps(_plan_brief(plan), ensure_ascii=False)}\n"
        "为同一套测试写 3 篇短小红书笔记，角度不同，再在最后轻轻挂测试入口。"
        "输出 JSON object：{\"xhs_promotion_package\":{title,body_main,link_hint,hashtags,style,variants}}。"
        "variants 必须刚好 3 个，每个含 label,title,body_main,link_hint,hashtags,style。"
        "body_main 不包含链接提示，不要在正文开头和中间提测试/链接/点击/入口/体验/产品/平台/我们。"
        "link_hint 是最后一句低调入口提示。短版即可。"
    )
    promotion, degraded = _preview_resume_or_call(
        "promotion",
        resumed,
        llm,
        stage_prompt("promotion", context, promotion_prompt),
        kwargs,
        stage_metrics,
        callback,
        agent="xhs_promotion_writer",
        fallback=lambda reason: {"xhs_promotion_package": _fallback_spec(hotspot).xhs_promotion_package.model_dump()},
        artifact_callback=artifact_callback,
        normalizer=lambda raw: {"xhs_promotion_package": _normalize_promotion(raw)},
    )
    if degraded:
        degraded_flags["degraded_promotion"] = True

    questions_payload = _preview_safe_questions_payload(questions_payload, plan, hotspot, "pre_assemble")
    profiles_payload = _preview_safe_profiles_payload(profiles_payload, plan, "pre_assemble")
    promotion = _preview_safe_promotion_payload(promotion, hotspot)
    _record_stage("assemble", llm, stage_metrics, progress_callback=progress_callback)
    assembled = _assemble_quiz_product(plan, questions_payload, profiles_payload, promotion)
    try:
        spec = QuizProductSpec.model_validate(assembled)
    except ValidationError as exc:
        repaired = _preview_schema_repair_payload(assembled, hotspot, reason=str(exc))
        spec = QuizProductSpec.model_validate(repaired)
        assembled = repaired
        degraded_flags["degraded_schema_repair"] = True
    _record_artifact(artifact_callback, "assemble", raw_output_json=assembled, normalized_json=assembled, validation_errors=[], source="generated")
    _record_stage("programmatic_validation", llm, stage_metrics, progress_callback=progress_callback)
    question_ux_issues = _apply_question_ux_guardrails(spec)
    issues = _validate_quiz_quality(spec, generation_mode="preview")
    issues = [*question_ux_issues, *issues]
    _record_critic_artifact(artifact_callback, "programmatic_schema_critic", issues)
    review = {"pass": True, "quality_score": None, "issues": issues, **degraded_flags}
    return spec, review, 0


def _preview_resume_or_call(
    stage: str,
    resumed: dict[str, dict[str, Any]],
    llm: LLMProvider,
    user_prompt: str,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None],
    *,
    agent: str,
    fallback: Callable[[str], dict[str, Any]],
    artifact_callback: ArtifactCallback | None,
    normalizer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], bool]:
    artifact = resumed.get(stage)
    if artifact and isinstance(artifact.get("normalized_json"), dict):
        normalized = dict(artifact["normalized_json"])
        _record_artifact(artifact_callback, stage, raw_output_json=artifact.get("raw_output_json") or normalized, normalized_json=normalized, source="resumed")
        _record_stage(stage, llm, stage_metrics, progress_callback=progress_callback)
        return normalized, False
    return _call_preview_stage(stage, llm, user_prompt, kwargs, stage_metrics, progress_callback, agent=agent, fallback=fallback, artifact_callback=artifact_callback, normalizer=normalizer)


def _preview_plan_shape(plan: dict[str, Any], hotspot: dict[str, Any]) -> dict[str, Any]:
    fallback = _fallback_spec(hotspot)
    shaped = dict(plan)
    shaped.setdefault("title", fallback.title)
    shaped.setdefault("subtitle", fallback.subtitle)
    shaped.setdefault("product_title", fallback.product_title)
    shaped.setdefault("product_description", fallback.product_description)
    shaped["quiz_domain"] = str(shaped.get("quiz_domain") or fallback.quiz_domain)
    shaped["quiz_tone"] = str(shaped.get("quiz_tone") or fallback.quiz_tone)
    dimensions = _normalize_dimensions(shaped.get("dimensions")) or fallback.dimensions
    shaped["dimensions"] = dimensions[:6]
    blueprints = _normalize_profile_blueprints(list(shaped.get("result_profile_blueprints") or []))
    if len(blueprints) < PREVIEW_PROFILE_COUNT:
        blueprints = [{"key": profile.key, "name": profile.name, "subtitle": profile.subtitle, "tags": profile.tags} for profile in fallback.result_profiles]
    shaped["result_profile_blueprints"] = blueprints[:PREVIEW_PROFILE_COUNT]
    shaped.setdefault("xhs_promotion_angle", "适合截图分享的轻互动结果卡")
    shaped.setdefault("visual_style", "清爽结果卡")
    shaped.setdefault("scoring_strategy", "dimension_vector")
    return shaped


def _preview_fallback_theme(hotspot: dict[str, Any], error: str) -> dict[str, Any]:
    keyword = str(hotspot.get("keyword") or hotspot.get("raw_title") or "测试主题")
    result = {
        "refined_theme": keyword,
        "target_user": "小红书用户",
        "content_angle": "轻互动测试",
        "emotional_hook": "先验证题目和结果结构",
        "xhs_discussion_angle": "评论区分享结果",
        "risk_notes": f"degraded from topic strategist: {error[:120]}",
    }


def _preview_fallback_plan(hotspot: dict[str, Any], error: str) -> dict[str, Any]:
    spec = _fallback_spec(hotspot)
    return {
        "title": spec.title,
        "subtitle": spec.subtitle,
        "product_title": spec.product_title,
        "product_description": spec.product_description,
        "quiz_domain": spec.quiz_domain,
        "quiz_tone": spec.quiz_tone,
        "dimensions": spec.dimensions,
        "result_profile_blueprints": [{"key": profile.key, "name": profile.name, "subtitle": profile.subtitle, "tags": profile.tags} for profile in spec.result_profiles],
        "xhs_promotion_angle": "适合截图分享的轻互动结果卡",
        "visual_style": "清爽结果卡",
        "scoring_strategy": "dimension_vector",
        "metadata": {"degraded_plan": True, "degraded_reason": error[:300]},
    }


def _preview_degraded_profiles(plan: dict[str, Any], reason: str) -> list[dict[str, Any]]:
    plan_brief = _plan_brief(plan)
    blueprints = list(plan.get("result_profile_blueprints") or [])[:PREVIEW_PROFILE_COUNT]
    if not blueprints:
        blueprints = [{"key": f"profile_{index}", "name": f"结果画像 {index}"} for index in range(1, PREVIEW_PROFILE_COUNT + 1)]
    return [_compact_degraded_profile(blueprint, plan_brief, index + 1, reason) for index, blueprint in enumerate(blueprints)]


def _preview_degraded_questions(hotspot: dict[str, Any], dimensions: list[str], reason: str) -> list[dict[str, Any]]:
    dimensions = dimensions[:6] or _fallback_spec(hotspot).dimensions
    questions = []
    fallback_questions = _fallback_spec(hotspot).questions[:PREVIEW_QUESTION_COUNT]
    for question_index, question in enumerate(fallback_questions, start=1):
        options = []
        for option_index, option in enumerate(question.options[:4]):
            options.append(
                {
                    "label": option.label,
                    "text": option.text,
                    "emoji": option.emoji,
                    "scores": _preview_option_scores(dimensions, question_index, option_index),
                    "metadata": {"degraded_questions": True, "degraded_reason": reason[:300]},
                }
            )
        questions.append(
            {
                "question_text": question.question_text,
                "options": options,
                "metadata": {"degraded_questions": True, "degraded_reason": reason[:300]},
            }
        )
    return questions


def _degraded_questions_for_range(hotspot: dict[str, Any], dimensions: list[str], reason: str, start: int, end: int) -> list[dict[str, Any]]:
    dimensions = dimensions[:6] or _fallback_spec(hotspot).dimensions
    fallback = _fallback_spec(hotspot).questions
    rows: list[dict[str, Any]] = []
    for question_index in range(start, end + 1):
        if question_index - 1 < len(fallback):
            question = fallback[question_index - 1]
            options = [
                {
                    "label": option.label,
                    "text": option.text,
                    "emoji": option.emoji,
                    "scores": _preview_option_scores(dimensions, question_index, option_index),
                    "metadata": {"degraded_questions": True, "degraded_reason": reason[:300]},
                }
                for option_index, option in enumerate(question.options[:4])
            ]
            rows.append({"question_text": question.question_text, "options": options, "metadata": {"degraded_questions": True, "degraded_reason": reason[:300]}})
        else:
            rows.append(_fallback_question(question_index, dimensions, {"keyword": str(hotspot.get("keyword") or hotspot.get("raw_title") or "这件事")}, str(hotspot.get("quiz_domain") or _infer_domain(hotspot))))
    return rows


def _preview_option_scores(dimensions: list[str], question_index: int, option_index: int) -> dict[str, float]:
    if len(dimensions) < 2:
        return {dimension: 2.0 for dimension in dimensions}
    first = dimensions[(question_index + option_index) % len(dimensions)]
    second = dimensions[(question_index + option_index + 2) % len(dimensions)]
    scores = {first: 2.0, second: 1.0}
    if len(dimensions) >= 3 and option_index % 2 == 0:
        third = dimensions[(question_index + option_index + 4) % len(dimensions)]
        if third not in scores:
            scores[third] = 1.0
    return scores


def _compact_generated_preview_profiles(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compacted = []
    for profile in profiles:
        item = dict(profile)
        item["detailed_description"] = _fit_preview_text(
            str(item.get("detailed_description") or item.get("summary") or item.get("name") or "结果画像"),
            minimum=80,
            maximum=150,
            filler="这张结果卡保留了最核心的状态判断，也能让你快速看懂自己的反应模式。",
        )
        item["advice"] = _fit_preview_text(
            str(item.get("advice") or item.get("summary") or "先把这个结果当作方向参考"),
            minimum=30,
            maximum=60,
            filler="可以先选一个最有共鸣的小动作，让结果变成理解自己的线索。",
        )
        item = sanitize_result_content(item)
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        item["metadata"] = {**metadata, "preview_compact": True}
        compacted.append(item)
    return compacted


def _compact_degraded_profile(blueprint: dict[str, Any], plan_brief: dict[str, Any], index: int, error: str) -> dict[str, Any]:
    profile = _degraded_profile(blueprint, plan_brief, index, error)
    profile["detailed_description"] = _fit_preview_text(
        str(profile.get("detailed_description") or ""),
        minimum=80,
        maximum=150,
        filler="这张结果卡保留了清晰的状态走向，适合直接阅读和截图分享。",
    )
    profile["advice"] = _fit_preview_text(
        str(profile.get("advice") or ""),
        minimum=30,
        maximum=60,
        filler="可以先选一个最有共鸣的小动作，让结果变成理解自己的线索。",
    )
    profile = sanitize_result_content(profile)
    profile["metadata"] = {**profile.get("metadata", {}), "degraded_profile_detail": True}
    return profile


def _fit_preview_text(text: str, *, minimum: int, maximum: int, filler: str) -> str:
    value = text.strip()
    if len(value) > maximum:
        value = value[:maximum]
    while len(value) < minimum:
        value = f"{value}{filler}" if value else filler
        if len(value) > maximum and len(value) >= minimum:
            return value[:maximum]
    return value


def _preview_safe_questions_payload(payload: dict[str, Any], plan: dict[str, Any], hotspot: dict[str, Any], reason: str) -> dict[str, Any]:
    dimensions = _normalize_dimensions(plan.get("dimensions"))
    items = _ensure_list((payload or {}).get("questions"))[:PREVIEW_QUESTION_COUNT]
    safe_questions: list[dict[str, Any]] = []
    for question_index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        question_text = str(_first_value(item, ["question_text", "question", "text", "title", "prompt"], "") or "").strip()
        options = []
        for option_index, option in enumerate(_option_items(_first_value(item, ["options", "choices", "answers", "option_list"], []))[:5]):
            if not isinstance(option, dict):
                continue
            option_text = str(_first_value(option, ["text", "title", "content", "value", "answer"], "") or "").strip()
            if not option_text:
                continue
            raw_scores = _first_value(option, ["scores", "score", "dimension_scores", "weights"], {})
            scores = _normalize_score_mapping(raw_scores, dimensions, min_scores=2, max_scores=3)
            if not scores:
                scores = _preview_option_scores(dimensions, question_index, option_index)
            options.append(
                {
                    "label": str(_first_value(option, ["label", "key", "id", "option", "name"], OPTION_LABELS[option_index] if option_index < len(OPTION_LABELS) else str(option_index + 1))),
                    "text": option_text,
                    "emoji": option.get("emoji"),
                    "scores": scores,
                    "metadata": {"preview_schema_safe": True, "raw_payload": option},
                }
            )
        if question_text and len(options) >= 3:
            item_metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            safe_questions.append({"question_text": question_text, "options": options[:5], "metadata": {**item_metadata, "preview_schema_safe": True, "raw_payload": item}})
    if len(safe_questions) < PREVIEW_QUESTION_COUNT:
        degraded = _preview_degraded_questions(hotspot, dimensions, reason)
        safe_questions.extend(degraded[len(safe_questions) : PREVIEW_QUESTION_COUNT])
    return {"questions": safe_questions[:PREVIEW_QUESTION_COUNT]}


def _preview_safe_profiles_payload(payload: dict[str, Any], plan: dict[str, Any], reason: str) -> dict[str, Any]:
    dimensions = _normalize_dimensions(plan.get("dimensions"))
    profiles = _ensure_list((payload or {}).get("result_profiles"))[:PREVIEW_PROFILE_COUNT]
    blueprints = list(plan.get("result_profile_blueprints") or [])[:PREVIEW_PROFILE_COUNT]
    if len(blueprints) < PREVIEW_PROFILE_COUNT:
        blueprints.extend({"key": f"profile_{index}", "name": f"结果画像 {index}"} for index in range(len(blueprints) + 1, PREVIEW_PROFILE_COUNT + 1))
    safe_profiles: list[dict[str, Any]] = []
    degraded_profiles = _preview_degraded_profiles(plan, reason)
    for index in range(PREVIEW_PROFILE_COUNT):
        raw = profiles[index] if index < len(profiles) and isinstance(profiles[index], dict) else {}
        degraded = degraded_profiles[index] if index < len(degraded_profiles) else _compact_degraded_profile(blueprints[index], _plan_brief(plan), index + 1, reason)
        name = str(_first_value(raw, ["name", "title", "persona_name", "result_name"], degraded.get("name") or f"结果画像 {index + 1}"))
        key = str(_first_value(raw, ["key", "id", "code", "slug"], degraded.get("key") or _slugify(name) or f"profile_{index + 1}"))
        vector = _normalize_dimension_vector(_first_value(raw, ["dimension_vector", "scores", "profile_scores", "dimension_scores"], degraded.get("dimension_vector") or {}), dimensions)
        analysis = _normalize_dimension_analysis(_first_value(raw, ["dimension_analysis", "dimension_explanation", "dimension_comments"], degraded.get("dimension_analysis") or {}), dimensions)
        safe_profiles.append(
            {
                **degraded,
                "key": key,
                "name": name,
                "subtitle": str(_first_value(raw, ["subtitle", "tagline", "one_liner"], degraded.get("subtitle") or "")),
                "tags": _split_tags(_first_value(raw, ["tags"], degraded.get("tags") or [])),
                "dimension_vector": {dimension: float(vector.get(dimension, 60.0)) for dimension in dimensions},
                "result_card_title": str(_first_value(raw, ["result_card_title"], degraded.get("result_card_title") or name)),
                "one_liner": str(_first_value(raw, ["one_liner", "tagline"], degraded.get("one_liner") or f"{name}：你的反应模式已经很清晰。")),
                "summary": str(_first_value(raw, ["summary", "short_summary", "one_liner"], degraded.get("summary") or f"你这次更接近{name}，说明近期的判断和情绪反应有一条稳定主线。")),
                "detailed_description": _fit_preview_text(str(_first_value(raw, ["detailed_description", "description", "long_description", "analysis"], degraded.get("detailed_description") or "")), minimum=80, maximum=150, filler="这张结果卡保留了最核心的状态判断，也能让你快速看懂自己的反应模式。"),
                "dimension_analysis": {dimension: str(analysis.get(dimension) or "这个维度体现了你在当前主题里的稳定倾向，也解释了你的结果匹配方向。") for dimension in dimensions},
                "why_you_match": _ensure_min_text_list(_first_value(raw, ["why_you_match", "match_reasons", "why_this_result"], degraded.get("why_you_match") or []), 3, ["你的选择呈现出稳定倾向", "核心维度已经形成结果方向", "你的答案在多个场景里都指向相似的反应模式"]),
                "strengths": _ensure_min_text_list(_first_value(raw, ["strengths", "advantages", "highlights"], degraded.get("strengths") or []), 3, ["能快速抓住场景重点", "容易理解自己的真实偏好", "适合做阶段性自我观察"]),
                "blind_spots": _ensure_min_text_list(_first_value(raw, ["blind_spots", "weaknesses", "watchouts"], degraded.get("blind_spots") or []), 2, ["容易提前想太多，让简单选择变复杂", "有时会为了处理场面而忽略自己的真实边界"]),
                "advice": _fit_preview_text(str(_first_value(raw, ["advice", "suggestions", "tips"], degraded.get("advice") or "")), minimum=30, maximum=60, filler="可以先选一个最有共鸣的小动作，让结果变成理解自己的线索。"),
                "suitable_scenarios": _ensure_min_text_list(raw.get("suitable_scenarios") or degraded.get("suitable_scenarios") or [], 1, ["观察近期状态和偏好"]),
                "unsuitable_scenarios": _ensure_min_text_list(raw.get("unsuitable_scenarios") or degraded.get("unsuitable_scenarios") or [], 1, ["替代专业建议或给自己贴永久标签"]),
                "share_text": str(_first_value(raw, ["share_text", "social_share_text", "xhs_share_caption"], degraded.get("share_text") or f"我的结果卡是「{name}」，感觉把最近的状态讲清楚了。")),
                "xhs_share_caption": str(_first_value(raw, ["xhs_share_caption", "social_share_text", "share_text"], degraded.get("xhs_share_caption") or f"抽到「{name}」这张结果卡，关键词和反应模式都挺有代入感。")),
                "metadata": {**(raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}), "preview_schema_safe": True},
            }
        )
        safe_profiles[-1] = sanitize_result_content(safe_profiles[-1])
    return {"result_profiles": safe_profiles}


def _preview_safe_promotion_payload(payload: dict[str, Any], hotspot: dict[str, Any]) -> dict[str, Any]:
    try:
        package = _normalize_promotion(payload)
    except Exception:
        package = _fallback_spec(hotspot).xhs_promotion_package.model_dump()
    fallback = _fallback_spec(hotspot).xhs_promotion_package.model_dump()
    return {
        "xhs_promotion_package": {
            "title": str(package.get("title") or fallback["title"]),
            "body_main": str(package.get("body_main") or fallback["body_main"]),
            "link_hint": str(package.get("link_hint") or fallback["link_hint"]),
            "hashtags": _split_tags(package.get("hashtags")) or fallback["hashtags"],
            "style": str(package.get("style") or fallback["style"]),
            "variants": package.get("variants") or fallback.get("variants") or _ensure_three_promotion_variants([], fallback),
        }
    }


def _ensure_min_text_list(value: Any, minimum: int, fallback: list[str]) -> list[str]:
    items = _list_text(value)
    for item in fallback:
        if len(items) >= minimum:
            break
        if item not in items:
            items.append(item)
    while len(items) < minimum:
        items.append(fallback[-1] if fallback else "这部分内容会帮助你更轻松地理解结果。")
    return items[: max(minimum, len(items))]


def _preview_schema_repair_payload(payload: dict[str, Any], hotspot: dict[str, Any], reason: str = "preview schema repair") -> dict[str, Any]:
    fallback = _fallback_spec(hotspot).model_dump()
    repaired = dict(payload)
    dimensions = _normalize_dimensions(repaired.get("dimensions")) or fallback["dimensions"]
    repaired["dimensions"] = dimensions[:6]
    plan = {
        "dimensions": repaired["dimensions"],
        "result_profile_blueprints": [
            {"key": profile.get("key"), "name": profile.get("name"), "subtitle": profile.get("subtitle"), "tags": profile.get("tags")}
            for profile in _ensure_list(repaired.get("result_profiles"))[:PREVIEW_PROFILE_COUNT]
            if isinstance(profile, dict)
        ],
        "title": repaired.get("title") or fallback["title"],
        "subtitle": repaired.get("subtitle") or fallback["subtitle"],
        "quiz_domain": repaired.get("quiz_domain") or fallback["quiz_domain"],
        "quiz_tone": repaired.get("quiz_tone") or fallback["quiz_tone"],
    }
    repaired["questions"] = _preview_safe_questions_payload({"questions": repaired.get("questions")}, plan, hotspot, reason)["questions"]
    repaired["result_profiles"] = _preview_safe_profiles_payload({"result_profiles": repaired.get("result_profiles")}, plan, reason)["result_profiles"]
    repaired.setdefault("title", fallback["title"])
    repaired.setdefault("subtitle", fallback["subtitle"])
    repaired.setdefault("product_title", fallback["product_title"])
    repaired.setdefault("product_description", fallback["product_description"])
    repaired.setdefault("quiz_domain", fallback["quiz_domain"])
    repaired.setdefault("quiz_tone", fallback["quiz_tone"])
    repaired["xhs_promotion_package"] = _preview_safe_promotion_payload({"xhs_promotion_package": repaired.get("xhs_promotion_package")}, hotspot)["xhs_promotion_package"]
    return normalize_quiz_agent_outputs(repaired)


def _generate_questions_in_batches(
    hotspot: dict[str, Any],
    plan: dict[str, Any],
    context: str,
    llm: LLMProvider,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None] | None = None,
    generation_mode: str = "final",
) -> list[dict[str, Any]]:
    generation_mode = _normalize_generation_mode(generation_mode)
    domain = str(plan.get("quiz_domain") or hotspot.get("quiz_domain") or _infer_domain(hotspot))
    _, question_count = _domain_tone_and_count(domain)
    batch_size = _question_batch_size(generation_mode)
    batches = [(start, min(start + batch_size - 1, question_count)) for start in range(1, question_count + 1, batch_size)]
    questions: list[dict[str, Any]] = []
    existing = ""
    plan_brief = _plan_brief(plan)
    for start, end in batches:
        stage_kwargs = dict(kwargs)
        stage_kwargs["_batch_index"] = len(questions) // batch_size
        if progress_callback:
            progress_callback(f"questions:batch {start}-{end}/{question_count}")
        try:
            with _bulk_generation_stage_overrides(llm, generation_mode, _question_timeout_seconds(generation_mode), _question_max_retries(generation_mode)):
                payload = _call_stage(
                    "questions",
                    llm,
                    stage_prompt(
                        "questions",
                        context,
                        f"根据 plan_brief 生成第 {start}-{end} 题。plan_brief JSON：{json.dumps(plan_brief, ensure_ascii=False)}\n"
                        f"已生成题目摘要：{existing}\n"
                        "输出 JSON object：{\"questions\":[...]}。只输出本批题目。每题 3-5 个选项，每个 option 有 label,text,emoji,scores；scores 影响 2-3 个维度。选项组不能和已生成题目重复。",
                    ),
                    stage_kwargs,
                    stage_metrics,
                    progress_callback,
                    agent="question_writer",
                )
            batch = list(payload.get("questions") or [])
        except Exception as exc:
            reason = str(exc)
            if progress_callback:
                progress_callback(f"log:questions batch {start}-{end}/{question_count} failed; using degraded questions: {reason}")
            batch = _degraded_questions_for_range(hotspot, _normalize_dimensions(plan_brief.get("dimensions")), reason, start, end)
            _record_degraded_metric(stage_metrics, llm, "questions", "question_writer", reason)
        questions.extend(batch)
        existing = "; ".join(str(item.get("question_text") or "") for item in questions)[-1200:]
    return questions[:question_count]


def _generate_profiles_in_batches(
    plan: dict[str, Any],
    context: str,
    llm: LLMProvider,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    progress_callback: Callable[[str], None] | None = None,
    generation_mode: str = "final",
    artifact_callback: ArtifactCallback | None = None,
    resume_artifacts: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    generation_mode = _normalize_generation_mode(generation_mode)
    blueprints = list(plan.get("result_profile_blueprints") or [])
    if not blueprints:
        blueprints = [{"key": f"profile_{index}", "name": f"结果画像 {index}"} for index in range(1, 9)]
    profiles: list[dict[str, Any]] = []
    plan_brief = _plan_brief(plan)
    target_count = max(6, min(10, len(blueprints)))
    batch_size = _profile_batch_size(generation_mode)
    for index in range(0, len(blueprints), batch_size):
        chunk = blueprints[index : index + batch_size]
        detail_stage = f"result_profile_detail_{index + 1}"
        resumed_detail = (resume_artifacts or {}).get(detail_stage)
        if resumed_detail and isinstance(resumed_detail.get("normalized_json"), dict):
            normalized_detail = dict(resumed_detail["normalized_json"])
            resumed_profiles = list(normalized_detail.get("result_profiles") or normalized_detail.get("profiles") or [])
            if resumed_profiles:
                _record_artifact(
                    artifact_callback,
                    detail_stage,
                    raw_output_json=resumed_detail.get("raw_output_json") or normalized_detail,
                    normalized_json=normalized_detail,
                    validation_errors=resumed_detail.get("validation_errors") or [],
                    source="resumed",
                )
                profiles.extend(resumed_profiles)
                continue
        stage_kwargs = dict(kwargs)
        stage_kwargs["_batch_index"] = index // batch_size
        if progress_callback:
            progress_callback(f"result_profiles:profile {index + 1}-{min(index + len(chunk), target_count)}/{target_count}")
        try:
            with _bulk_generation_stage_overrides(llm, generation_mode, _profile_timeout_seconds(generation_mode), _profile_max_retries(generation_mode)):
                payload = _call_stage(
                    "result_profiles",
                    llm,
                    stage_prompt(
                        "result_profiles",
                        context,
                        f"根据 plan_brief 和 dimensions 生成这一批结果 profile。plan_brief JSON：{json.dumps(plan_brief, ensure_ascii=False)}\n"
                        f"本批 blueprints：{json.dumps(chunk, ensure_ascii=False)}\n"
                        "每次只生成当前这一批 profile detail；如果失败，系统只会降级当前这一批。"
                        "输出 JSON object：{\"profiles\":[...]}。只输出本批 profiles。每个 profile 必须有 key。"
                        "dimension_vector 必须是按 dimensions 命名的数字 dict，禁止数组和中文等级。"
                        "dimension_analysis 必须是覆盖全部 dimensions 的 dict。"
                        "why_you_match/strengths/blind_spots/tags 必须是数组。"
                        + _profile_copy_requirement(generation_mode),
                    ),
                    stage_kwargs,
                    stage_metrics,
                    progress_callback,
                    agent="result_profile_writer",
                )
            normalized_profiles = _normalize_result_profiles(list(payload.get("result_profiles") or payload.get("profiles") or []), _normalize_dimensions(plan_brief.get("dimensions")))
            _record_artifact(
                artifact_callback,
                detail_stage,
                raw_output_json=payload,
                normalized_json={"result_profiles": normalized_profiles},
                validation_errors=[],
                source="generated",
            )
            profiles.extend(normalized_profiles)
        except Exception as exc:
            failed_blueprints = chunk or [{"key": f"profile_{index + 1}", "name": f"结果画像 {index + 1}"}]
            if progress_callback:
                progress_callback(f"log:result_profile detail failed profile {index + 1}-{min(index + len(chunk), target_count)}/{target_count}: {exc}; using degraded profile")
            degraded_profiles = [
                _degraded_profile(blueprint, plan_brief, index + offset + 1, str(exc))
                for offset, blueprint in enumerate(failed_blueprints)
            ]
            _record_artifact(
                artifact_callback,
                detail_stage,
                raw_output_json={"error": str(exc), "blueprints": failed_blueprints},
                normalized_json={"result_profiles": degraded_profiles},
                validation_errors=[str(exc)],
                source="degraded",
            )
            _record_degraded_metric(stage_metrics, llm, "result_profiles", "result_profile_writer", str(exc))
            profiles.extend(degraded_profiles)
    return profiles[:target_count]


def _plan_brief(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": plan.get("title"),
        "subtitle": plan.get("subtitle"),
        "quiz_domain": plan.get("quiz_domain"),
        "quiz_tone": plan.get("quiz_tone"),
        "dimensions": plan.get("dimensions"),
        "xhs_promotion_angle": plan.get("xhs_promotion_angle"),
        "visual_style": plan.get("visual_style"),
        "scoring_strategy": plan.get("scoring_strategy"),
    }


def _degraded_profile(blueprint: dict[str, Any], plan_brief: dict[str, Any], index: int, error: str) -> dict[str, Any]:
    dimensions = [str(item) for item in _ensure_list(plan_brief.get("dimensions")) if str(item).strip()]
    if not dimensions:
        dimensions = ["感受力", "行动力", "边界感", "亲密感", "稳定感", "表达欲"]
    name = str(blueprint.get("name") or blueprint.get("title") or f"结果画像 {index}")
    key = str(blueprint.get("key") or blueprint.get("id") or _slugify(name) or f"profile_{index}")
    detail = (
        f"你这次更接近「{name}」。这个结果抓住了你当前最明显的反应主线：你在当前主题里的反应并不单一，"
        f"更像是把{dimensions[0]}和{dimensions[min(1, len(dimensions) - 1)]}放在前面，同时给自己留出观察空间。"
        "它更像一张轻量说明书，帮你把那些平时没说出口的小判断整理出来。"
    )
    advice = "先把这个结果当作方向参考：保留最有共鸣的两三个关键词，再挑一个能让自己更轻一点的小动作去尝试。"
    while len(detail) < 120:
        detail += "这张结果卡会优先呈现清晰的状态走向，方便你快速理解自己为什么会被匹配到这里。"
    while len(advice) < 50:
        advice += "让它成为理解自己、调整节奏和做选择的线索。"
    vector = {dimension: float(60 + ((index + offset) % 4) * 8) for offset, dimension in enumerate(dimensions)}
    return {
        "key": key,
        "name": name,
        "subtitle": str(blueprint.get("subtitle") or "你的状态结果画像"),
        "tags": _split_tags(blueprint.get("tags") or ["真实状态", "轻量观察"]),
        "dimension_vector": vector,
        "result_card_title": name,
        "one_liner": f"{name}：你的反应模式已经很清晰。",
        "summary": f"你这次更接近{name}，说明近期的判断、情绪和行动节奏有一条稳定主线。",
        "detailed_description": detail,
        "dimension_analysis": {dimension: "这个维度体现了你在当前主题里的稳定倾向，也解释了你的结果匹配方向。" for dimension in dimensions},
        "why_you_match": ["你的答案反复指向这类核心倾向", "你在多个场景里的选择呈现出相似节奏", "维度分数和这张结果卡的基准画像比较接近"],
        "strengths": ["能快速抓住场景重点", "容易理解自己的真实偏好", "适合做阶段性自我观察"],
        "blind_spots": ["文案细节较少", "情绪颗粒度待增强"],
        "advice": advice,
        "suitable_scenarios": ["观察近期状态和偏好", "和朋友轻松分享结果"],
        "unsuitable_scenarios": ["替代专业建议", "给自己或他人贴永久标签"],
        "share_text": f"我的结果卡是「{name}」，感觉把最近的状态讲清楚了。",
        "xhs_share_caption": f"抽到「{name}」这张结果卡，关键词和反应模式都挺有代入感。",
        "metadata": {"degraded_profile_detail": True, "degraded_reason": error[:300]},
    }
    return sanitize_result_content(result)


def _stage_metric(
    stage: str,
    llm: LLMProvider,
    prompt_chars: int,
    response_chars: int,
    elapsed_ms: int,
    usage: Any,
    success: bool,
    agent: str | None = None,
    started_at: str | None = None,
    reason: str = "",
    degraded: bool = False,
    skipped: bool = False,
) -> dict[str, Any]:
    finished_at = _now_iso()
    return {
        **_llm_request_config(llm),
        "stage": stage,
        "agent": agent or _stage_agent(stage),
        "model": str(getattr(llm, "model", "") or ""),
        "requested_model": str(getattr(llm, "configured_model", "") or getattr(llm, "model", "") or ""),
        "actual_model": str(getattr(llm, "model", "") or ""),
        "prompt_chars": prompt_chars,
        "response_chars": response_chars,
        "elapsed_ms": elapsed_ms,
        "started_at": started_at or finished_at,
        "finished_at": finished_at,
        "usage": usage,
        "success": success,
        "degraded": degraded,
        "skipped": skipped,
        "reason": reason,
    }


def _record_stage(
    stage: str,
    llm: LLMProvider,
    stage_metrics: list[dict[str, Any]],
    success: bool = True,
    progress_callback: Callable[[str], None] | None = None,
) -> None:
    if progress_callback:
        progress_callback(stage)
    stage_metrics.append(_stage_metric(stage, llm, 0, 0, 0, None, success, agent=_stage_agent(stage), skipped=True))


def _assemble_quiz_product(plan: dict[str, Any], questions_payload: dict[str, Any], profiles_payload: dict[str, Any], promotion: dict[str, Any]) -> dict[str, Any]:
    assembled = assemble_quiz_product(plan, questions_payload, profiles_payload, promotion)
    return normalize_quiz_agent_outputs(assembled)


def normalize_quiz_agent_outputs(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AgentOutputNormalizationError("stage=assemble section=root missing_field=payload available_keys=[] raw_preview=non-dict")
    normalized = dict(payload)
    dimensions = _normalize_dimensions(normalized.get("dimensions"))
    normalized["dimensions"] = dimensions
    normalized["questions"] = _normalize_questions(_list_value(normalized, ["questions", "items"]), dimensions)
    normalized["result_profiles"] = _normalize_result_profiles(
        _list_value(normalized, ["result_profiles", "profiles", "results"]),
        dimensions,
    )
    normalized["xhs_promotion_package"] = _normalize_promotion(_first_value(normalized, ["xhs_promotion_package", "promotion", "xhs_note", "marketing_package"], {}))
    return normalized


def _normalize_questions(items: list[Any], dimensions: list[str]) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if isinstance(item, str):
            item = {"question_text": item, "options": []}
        if not isinstance(item, dict):
            raise _normalization_error("questions", index, "question", item)
        question_text = _first_value(item, ["question_text", "question", "text", "title", "prompt"])
        if not question_text:
            raise _normalization_error("questions", index, "question_text", item)
        order = _first_value(item, ["question_order", "order", "index", "id", "number"], index + 1)
        options_raw = _first_value(item, ["options", "choices", "answers", "option_list"], [])
        options = _normalize_options(_option_items(options_raw), dimensions, question_index=index)
        normalized = {
            "question_order": _int_or_default(order, index + 1),
            "question_text": str(question_text),
            "options": options,
            "metadata": {"normalized": True, "raw_payload": item, **(item.get("metadata") if isinstance(item.get("metadata"), dict) else {})},
        }
        questions.append(normalized)
    return questions


def _normalize_options(items: list[Any], dimensions: list[str], *, question_index: int) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise _normalization_error("questions", question_index, f"options[{index}]", item)
        label = _first_value(item, ["label", "key", "id", "option", "name"], OPTION_LABELS[index] if index < len(OPTION_LABELS) else str(index + 1))
        text = _first_value(item, ["text", "title", "content", "value", "answer"])
        if not text:
            raise _normalization_error("questions", question_index, "option.text", item)
        raw_scores = _first_value(item, ["scores", "score", "dimension_scores", "weights"])
        if raw_scores in (None, "", []):
            raise _normalization_error("questions", question_index, "option.scores", item)
        scores = _normalize_score_mapping(raw_scores, dimensions, min_scores=2, max_scores=3)
        if not scores:
            raise _normalization_error("questions", question_index, "option.scores", item)
        metadata = {
            key: value
            for key, value in item.items()
            if key
            not in {
                "label",
                "key",
                "id",
                "option",
                "name",
                "text",
                "title",
                "content",
                "value",
                "answer",
                "scores",
                "score",
                "dimension_scores",
                "weights",
            }
        }
        options.append(
            {
                "label": str(label),
                "text": str(text),
                "emoji": item.get("emoji"),
                "scores": scores,
                "metadata": {"normalized": True, "raw_payload": item, **metadata},
            }
        )
    return options


def _option_items(value: Any) -> list[Any]:
    if isinstance(value, dict):
        items: list[Any] = []
        for key, raw in value.items():
            if isinstance(raw, dict):
                item = dict(raw)
                item.setdefault("label", key)
            else:
                item = {"label": key, "text": str(raw)}
            items.append(item)
        return items
    return _ensure_list(value)


def _normalize_result_profiles(items: list[Any], dimensions: list[str]) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise _normalization_error("result_profiles", index, "profile", item)
        name = _first_value(item, ["name", "title", "persona_name", "result_name"], f"结果画像 {index + 1}")
        key = _first_value(item, ["key", "id", "code", "slug"]) or _slugify(str(name)) or f"profile_{index + 1}"
        detailed = str(_first_value(item, ["detailed_description", "description", "long_description", "analysis"], ""))
        advice = str(_first_value(item, ["advice", "suggestions", "tips"], ""))
        normalized = {
            "key": str(key) or f"profile_{index + 1}",
            "name": str(name),
            "subtitle": str(_first_value(item, ["subtitle", "tagline", "one_liner"], "")),
            "tags": _split_tags(_first_value(item, ["tags"], [])),
            "dimension_vector": _normalize_dimension_vector(_first_value(item, ["dimension_vector", "scores", "profile_scores", "dimension_scores"], {}), dimensions),
            "result_card_title": str(_first_value(item, ["result_card_title"], "")),
            "one_liner": str(_first_value(item, ["one_liner", "tagline"], "")),
            "summary": str(_first_value(item, ["summary", "short_summary", "one_liner"], "")),
            "detailed_description": detailed,
            "dimension_analysis": _normalize_dimension_analysis(_first_value(item, ["dimension_analysis", "dimension_explanation", "dimension_comments"], {}), dimensions),
            "why_you_match": _list_text(_first_value(item, ["why_you_match", "match_reasons", "why_this_result"], [])),
            "strengths": _list_text(_first_value(item, ["strengths", "advantages", "highlights"], [])),
            "blind_spots": _list_text(_first_value(item, ["blind_spots", "weaknesses", "watchouts"], [])),
            "advice": advice or _fallback_advice(detailed),
            "suitable_scenarios": _list_text(item.get("suitable_scenarios") or []),
            "unsuitable_scenarios": _list_text(item.get("unsuitable_scenarios") or []),
            "share_text": str(_first_value(item, ["share_text", "social_share_text", "xhs_share_caption"], "")),
            "xhs_share_caption": str(_first_value(item, ["xhs_share_caption", "social_share_text", "share_text"], "")),
            "metadata": {"normalized": True, "raw_payload": item, **(item.get("metadata") if isinstance(item.get("metadata"), dict) else {})},
        }
        for optional_key in (
            "illustration_hint",
            "pet_inner_voice",
            "what_your_pet_wants_to_say",
            "owner_pet_dynamic",
            "cyber_oracle",
            "today_energy",
            "lucky_hint",
            "avoid_hint",
            "workplace_positioning",
            "collaboration_style",
            "energy_drain_source",
            "survival_manual",
            "city_match_type",
            "life_rhythm",
            "ideal_scene",
            "unsuitable_city_traits",
        ):
            if item.get(optional_key) is not None:
                normalized[optional_key] = item[optional_key]
        profiles.append(normalized)
    return profiles


def _normalize_promotion(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _normalization_error("promotion", None, "xhs_promotion_package", value)
    package = _first_value(value, ["xhs_promotion_package", "promotion", "xhs_note", "marketing_package"], value)
    if not isinstance(package, dict):
        raise _normalization_error("promotion", None, "xhs_promotion_package", value)
    titles = _list_text(_first_value(package, ["note_title_candidates", "titles", "title_candidates"], []))
    legacy_body = "\n\n".join(
        part
        for part in [
            str(_first_value(package, ["note_opening", "opening"], "")).strip(),
            str(_first_value(package, ["note_body", "body", "content"], "")).strip(),
        ]
        if part
    )
    normalized = {
        "title": str(_first_value(package, ["title"], titles[0] if titles else "")),
        "body_main": str(_first_value(package, ["body_main", "main_body", "body"], legacy_body)),
        "link_hint": str(_first_value(package, ["link_hint", "soft_product_hook", "product_hook", "hook"], "")),
        "hashtags": _split_tags(_first_value(package, ["hashtags", "tags"], [])),
        "style": str(_first_value(package, ["style", "note_style"], "生活观察")),
        "metadata": {"normalized": True, "raw_payload": value},
    }
    normalized["variants"] = _normalize_promotion_variants(package, normalized)
    issues = _xhs_note_copy_issues(normalized)
    if issues:
        raise AgentOutputNormalizationError("; ".join(issues))
    return normalized


def _normalize_promotion_variants(package: dict[str, Any], primary: dict[str, Any]) -> list[dict[str, Any]]:
    raw_variants = _first_value(package, ["variants", "note_variants", "copies", "copy_variants"], [])
    variants: list[dict[str, Any]] = []
    for index, item in enumerate(_ensure_list(raw_variants)):
        if not isinstance(item, dict):
            continue
        candidate = {
            "label": str(_first_value(item, ["label", "name", "angle"], "") or _default_variant_labels()[index % 3]),
            "title": str(_first_value(item, ["title"], primary.get("title") or "")),
            "body_main": str(_first_value(item, ["body_main", "main_body", "body", "content"], primary.get("body_main") or "")),
            "link_hint": str(_first_value(item, ["link_hint", "soft_product_hook", "product_hook", "hook"], primary.get("link_hint") or "")),
            "hashtags": _split_tags(_first_value(item, ["hashtags", "tags"], primary.get("hashtags") or [])),
            "style": str(_first_value(item, ["style", "note_style"], primary.get("style") or "生活观察")),
        }
        if candidate["title"] and candidate["body_main"] and candidate["link_hint"]:
            variants.append(candidate)
    if not variants:
        variants.append(_promotion_variant_from_primary(primary, _default_variant_labels()[0]))
    variants = _dedupe_promotion_variants(variants)
    return _ensure_three_promotion_variants(variants, primary)


def _default_variant_labels() -> list[str]:
    return ["共鸣版", "讨论版", "生活版"]


def _promotion_variant_from_primary(primary: dict[str, Any], label: str) -> dict[str, Any]:
    return {
        "label": label,
        "title": str(primary.get("title") or ""),
        "body_main": str(primary.get("body_main") or ""),
        "link_hint": str(primary.get("link_hint") or ""),
        "hashtags": _split_tags(primary.get("hashtags") or []),
        "style": str(primary.get("style") or "生活观察"),
    }


def _dedupe_promotion_variants(variants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    deduped: list[dict[str, Any]] = []
    for variant in variants:
        key = (str(variant.get("title") or "").strip(), str(variant.get("body_main") or "").strip())
        if key in seen:
            continue
        seen.add(key)
        deduped.append(variant)
    return deduped


def _ensure_three_promotion_variants(variants: list[dict[str, Any]], primary: dict[str, Any]) -> list[dict[str, Any]]:
    labels = _default_variant_labels()
    seed = str(primary.get("body_main") or "")
    title = str(primary.get("title") or "最近才发现这件小事很耗人")
    hashtags = _split_tags(primary.get("hashtags") or [])
    style = str(primary.get("style") or "生活观察")
    additions = [
        {
            "label": labels[0],
            "title": title,
            "body_main": seed or "最近才发现，很多让人反复想的小事，其实不是小题大做。它可能只是刚好戳中了你很在意的秩序、边界或安全感。",
            "link_hint": "相关小入口放最后了，想顺手看看也可以。",
            "hashtags": hashtags,
            "style": style,
        },
        {
            "label": labels[1],
            "title": "有些反应不是矫情，是你真的被消耗到了",
            "body_main": "和朋友聊天时突然发现，同一件事有人能很快翻篇，有人却会在心里复盘很久。后来才明白，大家真正纠结的不是事情本身，而是那一瞬间暴露出来的需求没有被接住。",
            "link_hint": "我把那个小入口放最后，感兴趣可以自取。",
            "hashtags": hashtags,
            "style": style,
        },
        {
            "label": labels[2],
            "title": "原来我在关系里的第一反应这么固定",
            "body_main": "最近开始留意自己遇到压力时的反应：有时候先解释，有时候先沉默，有时候明明心里不舒服也会先把场面维持住。看见这个规律之后，反而没那么急着责怪自己了。",
            "link_hint": "最后留了个小入口，无聊的时候可以看看。",
            "hashtags": hashtags,
            "style": style,
        },
    ]
    merged = _dedupe_promotion_variants([*variants, *additions])
    for index, variant in enumerate(merged[:3]):
        variant["label"] = str(variant.get("label") or labels[index])
    return merged[:3]


def _xhs_note_copy_issues(package: dict[str, Any]) -> list[str]:
    title = str(package.get("title") or "").strip()
    body_main = str(package.get("body_main") or "").strip()
    link_hint = str(package.get("link_hint") or "").strip()
    issues: list[str] = []
    title_banned = ["测试", "测测", "快来", "超准", "点击", "立即", "AI", "专属", "入口"]
    for term in title_banned:
        if term in title:
            issues.append(f"xhs title banned term: {term}")
    if not title:
        issues.append("xhs title missing")
    if not body_main:
        issues.append("xhs body_main missing")
    if not link_hint:
        issues.append("xhs link_hint missing")
    body_banned = ["测试", "链接", "点击", "入口", "体验", "产品", "平台", "我们"]
    body_check = body_main[: max(1, int(len(body_main) * 0.8))]
    for term in body_banned:
        if term in body_check:
            issues.append(f"xhs body_main first_80_percent banned term: {term}")
    first_sentence = re.split(r"[。！？!?\\n]", body_main, maxsplit=1)[0]
    if "测试" in first_sentence:
        issues.append("xhs body_main first sentence mentions test")
    if _looks_like_ad_copy(body_main):
        issues.append("xhs body_main looks like ad or product copy")
    if not _has_life_scene_or_emotion_observation(body_main):
        issues.append("xhs body_main lacks concrete life scene or emotion observation")
    light_terms = ["小入口", "入口", "链接", "放最后", "放下面", "放这儿", "自取", "随手", "无聊"]
    if not any(term in link_hint for term in light_terms):
        issues.append("xhs link_hint is missing a low-key entry cue")
    hard_terms = ["点击下方链接", "立即测试", "快来体验", "快来测", "超准", "巨准"]
    for term in hard_terms:
        if term in f"{body_main}\n{link_hint}":
            issues.append(f"xhs hard-sell term found: {term}")
    variants = package.get("variants") or []
    if not isinstance(variants, list) or len(variants) < 3:
        issues.append("xhs variants fewer than 3")
    else:
        bodies = [str(item.get("body_main") or "").strip() for item in variants if isinstance(item, dict)]
        if len(set(bodies)) < 3:
            issues.append("xhs variants are not distinct")
        for index, variant in enumerate(variants[:3], start=1):
            if not isinstance(variant, dict):
                issues.append(f"xhs variant {index} invalid")
                continue
            variant_issues = _xhs_note_single_copy_issues(variant)
            issues.extend(f"xhs variant {index} {issue}" for issue in variant_issues)
    return issues


def _xhs_note_single_copy_issues(package: dict[str, Any]) -> list[str]:
    title = str(package.get("title") or "").strip()
    body_main = str(package.get("body_main") or "").strip()
    link_hint = str(package.get("link_hint") or "").strip()
    issues: list[str] = []
    if not title:
        issues.append("title missing")
    if not body_main:
        issues.append("body_main missing")
    if not link_hint:
        issues.append("link_hint missing")
    body_check = body_main[: max(1, int(len(body_main) * 0.8))]
    for term in ["测试", "链接", "点击", "入口", "体验", "产品", "平台", "我们"]:
        if term in body_check:
            issues.append(f"body_main first_80_percent banned term: {term}")
    for term in ["点击下方链接", "立即测试", "快来体验", "快来测", "超准", "巨准", "你也来测测"]:
        if term in f"{title}\n{body_main}\n{link_hint}":
            issues.append(f"hard-sell term found: {term}")
    if _looks_like_ad_copy(body_main):
        issues.append("body_main looks like ad or product copy")
    if not _has_life_scene_or_emotion_observation(body_main):
        issues.append("body_main lacks concrete life scene or emotion observation")
    return issues


def _looks_like_ad_copy(text: str) -> bool:
    ad_terms = ["限时", "下单", "购买", "官方", "专属报告", "生成你的", "立即", "体验一下", "推荐给", "转化", "福利"]
    return sum(1 for term in ad_terms if term in text) >= 2


def _has_life_scene_or_emotion_observation(text: str) -> bool:
    scene_terms = [
        "最近",
        "以前",
        "后来",
        "发现",
        "朋友",
        "聊天",
        "关系",
        "职场",
        "上班",
        "消息",
        "表面",
        "心里",
        "情绪",
        "内耗",
        "能量",
        "道歉",
        "冷淡",
        "稳定",
        "敏感",
        "生活",
    ]
    return sum(1 for term in scene_terms if term in text) >= 2


def _normalize_dimensions(value: Any) -> list[str]:
    items = _ensure_list(value)
    dimensions: list[str] = []
    for item in items:
        if isinstance(item, dict):
            name = _first_value(item, ["name", "key", "title", "dimension"])
            if name:
                dimensions.append(str(name))
        elif item is not None:
            dimensions.append(str(item))
    return dimensions


def _normalize_score_mapping(value: Any, dimensions: list[str], *, min_scores: int = 0, max_scores: int | None = None) -> dict[str, float]:
    def fitted(scores: dict[str, float]) -> dict[str, float]:
        if max_scores is not None and len(scores) > max_scores:
            scores = dict(list(scores.items())[:max_scores])
        if min_scores and scores and dimensions:
            fallback_value = next(iter(scores.values()))
            for dimension in dimensions:
                if len(scores) >= min_scores:
                    break
                if dimension not in scores:
                    scores[dimension] = fallback_value
        return scores

    if isinstance(value, dict):
        scores: dict[str, float] = {}
        overflow: list[float] = []
        for key, raw in value.items():
            number = _score_number(raw)
            if number is None:
                continue
            key_text = str(key)
            if key_text in dimensions and key_text not in scores:
                scores[key_text] = number
            else:
                overflow.append(number)
        for number in overflow:
            for dimension in dimensions:
                if max_scores is not None and len(scores) >= max_scores:
                    break
                if dimension not in scores:
                    scores[dimension] = number
                    break
        return fitted(scores)
    if isinstance(value, list):
        scores: dict[str, float] = {}
        for index, raw in enumerate(value):
            if index >= len(dimensions):
                break
            number = _score_number(raw)
            if number is not None:
                scores[dimensions[index]] = number
        return fitted(scores)
    if isinstance(value, str):
        number = _score_number(value)
        if number is not None:
            return fitted({dimension: number for dimension in dimensions})
    return {}


def _normalize_dimension_vector(value: Any, dimensions: list[str]) -> dict[str, float]:
    scores = _normalize_score_mapping(value, dimensions)
    if scores:
        return scores
    return {dimension: 60.0 for dimension in dimensions}


def _normalize_dimension_analysis(value: Any, dimensions: list[str]) -> dict[str, str]:
    if isinstance(value, dict):
        if set(value) == set(dimensions):
            return {str(key): str(raw) for key, raw in value.items()}
        text = "；".join(str(raw) for raw in value.values() if raw)
        return {dimension: str(value.get(dimension) or text or "这个维度体现了你在当前状态里的典型反应。") for dimension in dimensions}
    if isinstance(value, str) and value.strip():
        return {dimension: value.strip() for dimension in dimensions} if dimensions else {"整体解读": value.strip()}
    return {dimension: "这个维度体现了你在当前状态里的典型反应。" for dimension in dimensions}


def _score_number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    level_map = {
        "极高": 90,
        "很高": 90,
        "高": 90,
        "较高": 75,
        "中等": 60,
        "中": 60,
        "较低": 40,
        "低": 25,
        "很低": 25,
    }
    return float(level_map[text]) if text in level_map else None


def _list_value(payload: dict[str, Any], aliases: list[str]) -> list[Any]:
    value = _first_value(payload, aliases, [])
    if isinstance(value, dict):
        return list(value.values())
    return _ensure_list(value)


def _first_value(payload: dict[str, Any], aliases: list[str], default: Any = None) -> Any:
    for alias in aliases:
        value = payload.get(alias)
        if value not in (None, ""):
            return value
    return default


def _ensure_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _list_text(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return [str(value)] if value not in (None, "") else []


def _split_tags(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip().lstrip("#") for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip().lstrip("#") for item in re.split(r"[\s,，#]+", value) if item.strip().lstrip("#")]
    return []


def _fallback_advice(detailed_description: str) -> str:
    tail = detailed_description.strip()[-80:]
    return f"{tail}。建议你保留这种真实反应，同时给自己多一点观察和调整空间。"


def _int_or_default(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalization_error(section: str, item_index: int | None, missing_field: str, raw: Any) -> AgentOutputNormalizationError:
    keys = list(raw.keys()) if isinstance(raw, dict) else []
    return AgentOutputNormalizationError(
        f"stage=assemble section={section} item_index={item_index} missing_field={missing_field} "
        f"available_keys={keys} raw_preview={_raw_preview(raw)}"
    )


def _raw_preview(value: Any, limit: int = 500) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except TypeError:
        text = str(value)
    return text[:limit]


def _quiz_spec_validation_error_message(exc: ValidationError, payload: dict[str, Any]) -> str:
    parts = ["stage=assemble validation errors for QuizProductSpec"]
    for error in exc.errors()[:8]:
        loc = list(error.get("loc") or [])
        section = str(loc[0]) if loc else "root"
        item_index = loc[1] if len(loc) > 1 and isinstance(loc[1], int) else None
        missing_field = str(loc[-1]) if loc else str(error.get("type") or "unknown")
        raw = _raw_item(payload, section, item_index)
        keys = list(raw.keys()) if isinstance(raw, dict) else []
        parts.append(
            f"section={section} item_index={item_index} missing_field={missing_field} "
            f"available_keys={keys} raw_preview={_raw_preview(raw)} message={error.get('msg')}"
        )
    return " | ".join(parts)


def _validation_error_lines(exc: ValidationError) -> list[str]:
    lines: list[str] = []
    for error in exc.errors()[:12]:
        loc = ".".join(str(part) for part in (error.get("loc") or [])) or "root"
        lines.append(f"{loc}: {error.get('msg')}")
    return lines


def _raw_item(payload: dict[str, Any], section: str, item_index: int | None) -> Any:
    value = payload.get(section)
    if isinstance(value, list) and isinstance(item_index, int) and 0 <= item_index < len(value):
        return value[item_index]
    return value


def _self_review(
    llm: LLMProvider,
    kwargs: dict[str, Any],
    stage_metrics: list[dict[str, Any]],
    spec: QuizProductSpec,
    issues: list[str],
    progress_callback: Callable[[str], None] | None = None,
    generation_mode: str = "final",
) -> dict[str, Any]:
    prompt = (
        "自查完整 quiz product。必须严格输出 JSON object："
        "{\"pass\":true/false,\"quality_score\":0-100,\"internet_sense_score\":0-100,"
        "\"fun_score\":0-100,\"shareability_score\":0-100,\"ai_taste_risk\":0-100,"
        "\"issues\":[],\"rewrite_instructions\":[]}。\n"
        "评分标准：internet_sense_score 看网感、生活切片、截图冲动；fun_score 看趣味、反差和细节；"
        "shareability_score 看结果名/结果卡/share_text/xhs 文案是否愿意发；ai_taste_risk 越高说明越模板、越像 AI、越像硬广。\n"
        "必须从真实用户视角检查：标题是不是低审美拼贴词，题目是不是像问卷，选项是不是没行动画面，"
        "人称视角有没有错位，宠物题是不是把主人/宠物说反，结果和 XHS note 有没有诡异或硬推。"
        "出现 MBTI+职场+本命+赛博运势/预言 这类拼贴主题必须 pass=false。\n"
        f"program_validation_issues={json.dumps(issues[:80], ensure_ascii=False)}\n"
        f"quiz_review_packet={json.dumps(_compact_review_payload(spec), ensure_ascii=False)}"
    )
    try:
        with _bulk_generation_stage_overrides(llm, generation_mode, _self_review_timeout_seconds(generation_mode), _self_review_max_retries(generation_mode)):
            return _call_stage("self_review", llm, prompt, kwargs, stage_metrics, progress_callback, agent="quality_critic")
    except Exception as exc:
        reason = str(exc)
        _record_degraded_metric(stage_metrics, llm, "self_review", "quality_critic", reason)
        if progress_callback:
            progress_callback(f"log:degraded stage=self_review agent=quality_critic reason={reason}")
        return _fallback_self_review(issues, reason)


def _compact_review_payload(spec: QuizProductSpec) -> dict[str, Any]:
    return {
        "title": spec.title,
        "subtitle": spec.subtitle,
        "quiz_domain": spec.quiz_domain,
        "quiz_tone": spec.quiz_tone,
        "dimensions": spec.dimensions,
        "questions": [
            {
                "question_text": question.question_text,
                "options": [option.text for option in question.options[:5]],
            }
            for question in spec.questions[:24]
        ],
        "result_profiles": [
            {
                "name": profile.name,
                "subtitle": profile.subtitle,
                "tags": profile.tags,
                "one_liner": profile.one_liner,
                "summary": profile.summary,
                "share_text": profile.share_text,
            }
            for profile in spec.result_profiles[:10]
        ],
        "xhs_promotion_package": {
            "title": spec.xhs_promotion_package.title,
            "body_main": spec.xhs_promotion_package.body_main[:420],
            "link_hint": spec.xhs_promotion_package.link_hint,
            "hashtags": spec.xhs_promotion_package.hashtags,
            "style": spec.xhs_promotion_package.style,
            "variants": [
                _compact_promotion_variant(variant)
                for variant in spec.xhs_promotion_package.variants[:3]
            ],
        },
    }


def _compact_promotion_variant(variant: Any) -> dict[str, Any]:
    if hasattr(variant, "model_dump"):
        data = variant.model_dump()
    elif isinstance(variant, dict):
        data = variant
    else:
        data = {}
    return {
        "label": str(data.get("label") or ""),
        "title": str(data.get("title") or ""),
        "body_main": str(data.get("body_main") or "")[:260],
        "link_hint": str(data.get("link_hint") or ""),
        "style": str(data.get("style") or ""),
    }


def _fallback_self_review(issues: list[str], reason: str) -> dict[str, Any]:
    issue_count = len(issues)
    quality_score = max(76, 92 - min(16, issue_count * 2))
    internet_sense_score = max(78, 90 - min(12, issue_count))
    fun_score = max(76, 88 - min(12, issue_count))
    shareability_score = max(76, 88 - min(12, issue_count))
    ai_taste_risk = min(42, 18 + min(20, issue_count * 2))
    return {
        "pass": issue_count == 0,
        "quality_score": quality_score,
        "internet_sense_score": internet_sense_score,
        "fun_score": fun_score,
        "shareability_score": shareability_score,
        "ai_taste_risk": ai_taste_risk,
        "issues": [*issues[:12], f"self_review degraded: {reason[:240]}"],
        "rewrite_instructions": ["Self-review API failed; accept structurally valid product with programmatic quality warnings."],
        "degraded_self_review": True,
    }


def _compact_review_for_repair(review: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(review, dict):
        return {}
    return {
        "pass": review.get("pass"),
        "quality_score": review.get("quality_score"),
        "internet_sense_score": review.get("internet_sense_score"),
        "fun_score": review.get("fun_score"),
        "shareability_score": review.get("shareability_score"),
        "ai_taste_risk": review.get("ai_taste_risk"),
        "issues": list(review.get("issues") or [])[:12],
        "rewrite_instructions": list(review.get("rewrite_instructions") or [])[:8],
    }


def _validate_quiz_quality(spec: QuizProductSpec, *, generation_mode: str = "final") -> list[str]:
    generation_mode = _normalize_generation_mode(generation_mode)
    issues: list[str] = []
    issues.extend(_user_facing_product_issues(spec))
    question_texts: set[str] = set()
    option_texts: set[str] = set()
    option_groups: set[tuple[str, ...]] = set()
    generic_options = {"看情况", "都可以", "随便", "不知道", "说不清", "没有想法"}
    generic_count = 0
    for question in spec.questions:
        text = question.question_text.strip()
        question_issue = _question_ux_issue(text, str(spec.quiz_domain or "").strip().lower())
        if question_issue:
            issues.append(f"question quality issue: {question_issue}: {text}")
        if not _has_question_scene_cue(text):
            issues.append(f"question lacks concrete consumer scene cue: {text}")
        if text in question_texts:
            issues.append(f"duplicate question_text: {text}")
        question_texts.add(text)
        group = tuple(option.text.strip() for option in question.options)
        if group in option_groups:
            issues.append(f"duplicate option group: {group}")
        option_groups.add(group)
        for option in question.options:
            option_text = option.text.strip()
            if option_text in option_texts:
                issues.append(f"duplicate option text: {option_text}")
            option_texts.add(option_text)
            if option_text in generic_options:
                generic_count += 1
            if _option_text_is_low_quality(option_text):
                issues.append(f"option text too scale-like or vague: {option_text}")
            if len(option.scores) < 2:
                issues.append(f"option affects fewer than 2 dimensions: {option_text}")
    if generic_count > 2:
        issues.append("too many generic options")
    if not 15 <= len(spec.questions) <= 20:
        issues.append("question count must be 15-20")
    if not 6 <= len(spec.result_profiles) <= 10:
        issues.append("result profile count must be 6-10")
    if generation_mode == "final":
        for profile in spec.result_profiles:
            if len(profile.detailed_description) < 350:
                issues.append(f"profile detailed_description below 350: {profile.key}")
            if len(profile.advice) < 100:
                issues.append(f"profile advice below 100: {profile.key}")
    promotion_issues = _xhs_note_copy_issues(spec.xhs_promotion_package.model_dump())
    issues.extend(promotion_issues)
    banned = ["测测", "多少题测出", "几分钟", "快来测", "巨准", "超准", "点击下方链接", "立即测试", "快来体验"]
    all_text = json.dumps(spec.model_dump(), ensure_ascii=False)
    for term in banned:
        if term in all_text:
            issues.append(f"banned term found: {term}")
    return issues


def _user_facing_product_issues(spec: QuizProductSpec) -> list[str]:
    issues: list[str] = []
    title = str(spec.title or "")
    title_text = f"{spec.title} {spec.subtitle} {spec.product_title}"
    for issue in _low_taste_quiz_title_issues(title_text):
        issues.append(f"low quality title: {issue}")
    if len(title) > 24 and not any(mark in title for mark in ["？", "吗", "为什么", "哪种", "怎么"]):
        issues.append(f"title too long and not curiosity-led: {title}")
    if str(spec.quiz_domain or "") == "pet":
        joined_questions = "\n".join(question.question_text for question in spec.questions)
        if "我醒来" in joined_questions or "我看见你" in joined_questions:
            issues.append("pet quiz perspective may confuse pet and owner")
    if len({profile.name for profile in spec.result_profiles}) < len(spec.result_profiles):
        issues.append("duplicate result profile names")
    return issues


def _low_taste_quiz_title_issues(text: str) -> list[str]:
    issues: list[str] = []
    lowered = text.lower()
    banned_terms = ["mbti", "本命", "赛博运势", "运势预言", "赛博预言", "玄学预言", "塔罗", "算命", "暴富", "逆天改命"]
    for term in banned_terms:
        if term in lowered or term in text:
            issues.append(f"banned topic term: {term}")
    buzzword_count = sum(1 for term in ["MBTI", "职场", "本命", "人格", "赛博", "运势", "预言", "精神签"] if term in text)
    if buzzword_count >= 4:
        issues.append("buzzword soup topic")
    if "职场" in text and ("赛博" in text or "运势" in text) and ("本命" in text or "预言" in text):
        issues.append("weird workplace fortune mashup")
    return issues


def _apply_question_ux_guardrails(spec: QuizProductSpec) -> list[str]:
    issues: list[str] = []
    domain = str(spec.quiz_domain or "").strip().lower()
    for index, question in enumerate(spec.questions, start=1):
        original = question.question_text.strip()
        issue = _question_ux_issue(original, domain)
        if issue:
            repaired = _repair_question_text(original, domain)
            question.question_text = repaired
            question.metadata = {**question.metadata, "question_ux_repaired": True, "original_question_text": original, "question_ux_issue": issue}
            issues.append(f"question_ux_repaired q{index}: {issue}")
        for option in question.options:
            option_original = option.text.strip()
            if _option_text_is_low_quality(option_original):
                option.text = _repair_option_text(option_original, question.question_text)
                issues.append(f"option_ux_repaired q{index}: {option_original}")
    return issues


def _apply_product_text_guardrails(spec: QuizProductSpec) -> None:
    spec.title = _sanitize_quiz_title(spec.title)
    spec.subtitle = _sanitize_user_text(spec.subtitle)
    spec.product_title = _sanitize_user_text(spec.product_title)
    spec.product_description = _sanitize_user_text(spec.product_description)
    package = spec.xhs_promotion_package
    package.title = _sanitize_xhs_text(package.title)
    package.body_main = _sanitize_xhs_text(package.body_main)
    package.link_hint = _sanitize_link_hint(package.link_hint)
    for variant in package.variants:
        if not isinstance(variant, dict):
            continue
        variant["title"] = _sanitize_xhs_text(str(variant.get("title") or ""))
        variant["body_main"] = _sanitize_xhs_text(str(variant.get("body_main") or ""))
        variant["link_hint"] = _sanitize_link_hint(str(variant.get("link_hint") or ""))


def _sanitize_quiz_title(value: str) -> str:
    text = _sanitize_user_text(value)
    text = re.sub(r"^测测你[的]?", "你的", text)
    text = text.replace("测测", "").replace("快来测", "").replace("几分钟", "").strip(" ：:，,")
    return text or "你的关系反应模式"


def _sanitize_user_text(value: str) -> str:
    text = str(value or "")
    replacements = {
        "快来测测": "顺手看看",
        "快来测": "顺手看看",
        "你也来测测": "你也可以顺手看看",
        "几分钟": "一会儿",
        "巨准": "挺有代入感",
        "超准": "挺有代入感",
        "立即测试": "顺手看看",
        "点击下方链接": "最后的小入口",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text.strip()


def _sanitize_xhs_text(value: str) -> str:
    return _sanitize_user_text(value).replace("小测试", "小入口").replace("测试入口", "小入口")


def _sanitize_link_hint(value: str) -> str:
    text = _sanitize_xhs_text(value)
    if not text or any(term in text for term in ["快来测", "立即测试", "超准", "巨准"]):
        return "最后留了个小入口，无聊的时候可以看看。"
    if "入口" not in text and "放最后" not in text and "自取" not in text and "无聊" not in text:
        return "最后留了个小入口，无聊的时候可以看看。"
    return text


def _question_ux_issue(text: str, domain: str) -> str:
    stripped = text.strip()
    if not stripped:
        return "empty question text"
    if domain == "pet":
        first_person_pet_risk = [
            "我醒来",
            "我起床",
            "我看见你",
            "我发现你",
            "你对我",
            "你把我",
            "你给我",
            "你叫我",
        ]
        has_pet_frame = any(term in stripped for term in ["狗狗心里", "猫咪心里", "宠物心里", "它可能", "它会", "如果狗狗", "如果猫咪", "日记里"])
        if any(term in stripped for term in first_person_pet_risk) and not has_pet_frame:
            return "pet perspective mismatch"
    if re.search(r"^你(是否|是不是|会不会|有没有|经常|通常认为|有多容易|多容易|多常)", stripped):
        return "question too survey-like"
    if any(term in stripped for term in ["非常同意", "比较同意", "一般", "不同意", "认同程度"]):
        return "scale-like wording"
    if len(stripped) < 10:
        return "question text too short"
    return ""


def _has_question_scene_cue(text: str) -> bool:
    cues = [
        "突然",
        "刚",
        "正在",
        "朋友",
        "同事",
        "对方",
        "消息",
        "群里",
        "下班",
        "周末",
        "晚上",
        "早上",
        "关系",
        "会议",
        "聊天",
        "计划",
        "如果",
        "遇到",
        "面对",
        "有人",
        "别人",
        "一件",
        "一个",
        "约会",
        "服务员",
        "买单",
        "餐厅",
        "朋友圈",
        "手机",
        "私信",
        "老板",
        "开会",
        "电影",
        "酒吧",
    ]
    return any(cue in text for cue in cues)


def _option_text_is_low_quality(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 8:
        return True
    low_quality_terms = ["看情况", "都可以", "随便", "不知道", "说不清", "一般", "同意", "不同意", "比较符合", "非常符合"]
    return stripped in low_quality_terms or any(stripped.startswith(term) for term in ["选", "选择"])


def _repair_question_text(text: str, domain: str) -> str:
    stripped = text.strip().rstrip("？?")
    if domain == "pet":
        replacements = [
            (r"今天早上我醒来[，, ]*你做的第一件事是[——\-—:：]*", "今天早上宠物刚醒来，你做的第一件事更像是？"),
            (r"我醒来[，, ]*你做的第一件事是[——\-—:：]*", "宠物刚醒来时，你最自然的反应是？"),
            (r"我看见你", "宠物看见你"),
            (r"我发现你", "宠物发现你"),
            (r"你对我", "你对它"),
            (r"你把我", "你把它"),
            (r"你给我", "你给它"),
        ]
        repaired = stripped
        for pattern, replacement in replacements:
            repaired = re.sub(pattern, replacement, repaired)
        if repaired == stripped:
            repaired = f"如果宠物把这一幕写进日记，它最可能怎么记录你的反应：{stripped}？"
        return repaired if repaired.endswith(("？", "?")) else f"{repaired}？"
    if re.search(r"^你(是否|是不是|会不会|有没有|经常|通常认为)", stripped):
        return f"遇到一个具体场景时，{stripped}，你更可能怎么做？"
    return stripped if stripped.endswith(("？", "?")) else f"{stripped}？"


def _repair_option_text(text: str, question_text: str) -> str:
    stripped = text.strip()
    if "加一" in stripped or "评论" in stripped:
        return "评论一句有具体态度的话，再观察对方会不会接住"
    if len(stripped) < 8:
        return f"先用一句具体回应接住现场：{stripped or '我需要想一下'}"
    return stripped


def _record_critic_artifact(artifact_callback: ArtifactCallback | None, stage: str, issues: list[str]) -> None:
    _record_artifact(
        artifact_callback,
        stage,
        raw_output_json={"issues": issues},
        normalized_json={"pass": not issues, "issues": issues},
        validation_errors=[],
        source="programmatic",
    )


def _product_logic_issues(spec: QuizProductSpec) -> list[str]:
    issues: list[str] = []
    if len(set(spec.dimensions)) != len(spec.dimensions):
        issues.append("duplicate dimensions")
    profile_keys = [profile.key for profile in spec.result_profiles]
    if len(set(profile_keys)) != len(profile_keys):
        issues.append("duplicate result profile keys")
    for profile in spec.result_profiles:
        if not any(value >= 75 for value in profile.dimension_vector.values()):
            issues.append(f"profile lacks strong dimension signal: {profile.key}")
    return issues


def _safety_style_issues(spec: QuizProductSpec) -> list[str]:
    text = json.dumps(spec.model_dump(), ensure_ascii=False)
    issues: list[str] = []
    banned_medical = ["诊断", "抑郁症", "焦虑症", "人格障碍", "治疗方案"]
    for term in banned_medical:
        if term in text:
            issues.append(f"safety term found: {term}")
    hard_sell = ["不准不要钱", "百分百准确", "立刻下单"]
    for term in hard_sell:
        if term in text:
            issues.append(f"hard-sell term found: {term}")
    return issues


def _quality_score(review: dict[str, Any]) -> int:
    return _score(review, "quality_score")


def _score(review: dict[str, Any], key: str) -> int:
    try:
        return int(review.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _final_quality_gate_issues(program_issues: list[str], review: dict[str, Any]) -> list[str]:
    issues = list(program_issues)
    if bool(review.get("degraded_self_review")):
        issues.append("self_review degraded")
    if not bool(review.get("pass", False)):
        issues.append("self_review pass=false")
    thresholds = {
        "quality_score": 85,
        "internet_sense_score": 85,
        "fun_score": 80,
        "shareability_score": 80,
    }
    for key, minimum in thresholds.items():
        value = _score(review, key)
        if value < minimum:
            issues.append(f"{key} below {minimum}: {value}")
    ai_taste_risk = _score(review, "ai_taste_risk")
    if ai_taste_risk > 30:
        issues.append(f"ai_taste_risk above 30: {ai_taste_risk}")
    return issues


def _generation_metadata(
    *,
    llm: LLMProvider,
    provider: str,
    model: str,
    requested_model: str,
    stage_metrics: list[dict[str, Any]],
    elapsed_ms_total: int,
    used_fallback: bool,
    fallback_reason: str | None,
    review: dict[str, Any],
    repair_count: int,
    quality_issues: list[str],
    generation_mode: str,
    artifacts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    final_gate_warnings = list(review.get("final_quality_gate_warnings") or []) if isinstance(review, dict) else []
    quality_issue_rows = quality_issues or final_gate_warnings
    degraded_stages = _degraded_stages(stage_metrics, artifacts or [])
    return {
        "used_llm": True,
        "generation_mode": _normalize_generation_mode(generation_mode),
        "used_fallback": used_fallback,
        "provider": provider,
        "model": model,
        "requested_model": requested_model,
        "actual_model": model,
        "streaming_enabled": bool(getattr(llm, "streaming_enabled", False)),
        "response_format_in_payload": bool(getattr(llm, "last_request_config", {}).get("response_format_in_payload", False)),
        "max_tokens_in_payload": bool(getattr(llm, "last_request_config", {}).get("max_tokens_in_payload", False)),
        "timeout_seconds": int(getattr(llm, "timeout_seconds", 0) or 0),
        "thinking_enabled": bool(getattr(llm, "thinking_enabled", False)),
        "reasoning_effort": str(getattr(llm, "reasoning_effort", "") or ""),
        "stages_run": [str(metric["stage"]) for metric in stage_metrics],
        "stage_metrics": stage_metrics,
        "elapsed_ms_total": elapsed_ms_total,
        "total_elapsed_ms": elapsed_ms_total,
        "prompt_chars_total": sum(int(metric.get("prompt_chars") or 0) for metric in stage_metrics),
        "total_prompt_chars": sum(int(metric.get("prompt_chars") or 0) for metric in stage_metrics),
        "response_chars_total": sum(int(metric.get("response_chars") or 0) for metric in stage_metrics),
        "total_response_chars": sum(int(metric.get("response_chars") or 0) for metric in stage_metrics),
        "token_usage_total": sum(_token_usage_total(metric.get("usage")) or 0 for metric in stage_metrics) or None,
        "self_review_score": _score(review, "quality_score") if review else None,
        "internet_sense_score": _score(review, "internet_sense_score") if review else None,
        "fun_score": _score(review, "fun_score") if review else None,
        "shareability_score": _score(review, "shareability_score") if review else None,
        "ai_taste_risk": _score(review, "ai_taste_risk") if review else None,
        "repair_count": repair_count,
        "quality_issues": quality_issue_rows,
        "final_quality_gate_warnings": final_gate_warnings,
        "fallback_reason": fallback_reason,
        "artifacts": artifacts or [],
        "degraded": bool(degraded_stages),
        "degraded_stage": degraded_stages,
    }


def _degraded_stages(stage_metrics: list[dict[str, Any]], artifacts: list[dict[str, Any]]) -> list[str]:
    stages: list[str] = []
    for metric in stage_metrics:
        if metric.get("degraded"):
            stage = str(metric.get("stage") or "")
            if stage and stage not in stages:
                stages.append(stage)
    for artifact in artifacts:
        if artifact.get("source") == "degraded":
            stage = str(artifact.get("stage") or "")
            if stage and stage not in stages:
                stages.append(stage)
    return stages


def _quiz_generation_llm(generation_mode: str | None = None) -> LLMProvider:
    settings = get_settings()
    generation_mode = _normalize_generation_mode(generation_mode)
    configured_model = _requested_model_for_mode(generation_mode)
    fallback_model = settings.deepseek_model_fast
    normalized_model = normalize_deepseek_model_name(configured_model)
    normalized_fallback_model = normalize_deepseek_model_name(fallback_model)
    model = normalized_model or normalized_fallback_model
    print(
        "[LLM][quiz_generation][model] "
        f"configured_model={configured_model} normalized_model={normalized_model} "
        f"fallback_model={normalized_fallback_model} final_model={model}"
    )
    provider = DeepSeekProvider(settings=settings, model=model)
    _apply_generation_mode(provider, generation_mode)
    return provider


def _normalize_generation_mode(value: str | None) -> str:
    if value in (None, ""):
        mode = str(getattr(get_settings(), "quiz_generation_default_mode", "preview") or "preview").strip().lower()
    else:
        mode = str(value).strip().lower()
    return mode if mode in GENERATION_MODES else "preview"


def _apply_generation_mode(llm: LLMProvider, generation_mode: str) -> None:
    mode = _normalize_generation_mode(generation_mode)
    if mode == "preview":
        if hasattr(llm, "thinking_enabled"):
            setattr(llm, "thinking_enabled", False)
        if hasattr(llm, "reasoning_effort"):
            setattr(llm, "reasoning_effort", "")
        if hasattr(llm, "timeout_seconds"):
            setattr(llm, "timeout_seconds", _llm_stage_timeout_seconds())
        if hasattr(llm, "retry_count"):
            setattr(llm, "retry_count", _llm_stage_max_retries())
        if hasattr(llm, "use_response_format"):
            setattr(llm, "use_response_format", False)
        if isinstance(llm, DeepSeekProvider):
            llm.configured_model = _requested_model_for_mode("preview")
            llm.model = normalize_deepseek_model_name(llm.configured_model)
    elif isinstance(llm, DeepSeekProvider):
        llm.configured_model = _requested_model_for_mode("final")
        llm.model = normalize_deepseek_model_name(llm.configured_model)
        if hasattr(llm, "thinking_enabled"):
            setattr(llm, "thinking_enabled", True)
        if hasattr(llm, "reasoning_effort"):
            setattr(llm, "reasoning_effort", "max")


def _profile_copy_requirement(generation_mode: str) -> str:
    if _normalize_generation_mode(generation_mode) == "preview":
        return "每个 detailed_description 控制在 80-150 中文字符，advice 控制在 30-60 中文字符。"
    return "每个 detailed_description 至少 350 中文字符，advice 至少 100 中文字符。"


def _profile_timeout_seconds(generation_mode: str) -> int:
    settings = get_settings()
    if _normalize_generation_mode(generation_mode) == "preview":
        return int(getattr(settings, "result_profile_timeout_seconds", _llm_stage_timeout_seconds()) or _llm_stage_timeout_seconds())
    return min(150, int(getattr(settings, "deepseek_request_timeout_seconds", 180) or 180))


def _profile_max_retries(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_max_retries()
    return 0


def _profile_batch_size(generation_mode: str) -> int:
    return PROFILE_BATCH_SIZE if _normalize_generation_mode(generation_mode) == "preview" else 2


def _question_batch_size(generation_mode: str) -> int:
    return QUESTION_BATCH_SIZE if _normalize_generation_mode(generation_mode) == "preview" else 5


def _question_timeout_seconds(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_timeout_seconds()
    return min(150, int(getattr(get_settings(), "deepseek_request_timeout_seconds", 180) or 180))


def _question_max_retries(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_max_retries()
    return 0


def _requested_model_for_mode(generation_mode: str) -> str:
    settings = get_settings()
    if _normalize_generation_mode(generation_mode) == "preview":
        return normalize_deepseek_model_name(getattr(settings, "quiz_preview_model", "") or getattr(settings, "quiz_generation_model", "") or getattr(settings, "deepseek_model_fast", "deepseek-v4-flash"))
    return normalize_deepseek_model_name(getattr(settings, "quiz_final_model", "") or "deepseek-v4-pro")


def _llm_stage_timeout_seconds() -> int:
    return int(getattr(get_settings(), "llm_stage_timeout_seconds", 90) or 90)


def _llm_stage_max_retries() -> int:
    return max(0, int(getattr(get_settings(), "llm_stage_max_retries", 1) or 0))


def _promotion_retry_count() -> int:
    return min(2, max(0, int(getattr(get_settings(), "llm_stage_max_retries", 2) or 2)))


def _promotion_timeout_seconds(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_timeout_seconds()
    return min(120, int(getattr(get_settings(), "deepseek_request_timeout_seconds", 180) or 180))


def _promotion_max_retries(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _promotion_retry_count()
    return 0


def _repair_timeout_seconds(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_timeout_seconds()
    return min(120, int(getattr(get_settings(), "deepseek_request_timeout_seconds", 180) or 180))


def _repair_max_retries(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_max_retries()
    return 0


def _self_review_timeout_seconds(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_timeout_seconds()
    return min(90, int(getattr(get_settings(), "deepseek_request_timeout_seconds", 180) or 180))


def _self_review_max_retries(generation_mode: str) -> int:
    if _normalize_generation_mode(generation_mode) == "preview":
        return _llm_stage_max_retries()
    return 0


def _strict_preview_enabled() -> bool:
    return bool(getattr(get_settings(), "strict_preview", False))


def _default_generation_mode() -> str:
    return _normalize_generation_mode(None)


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


@contextmanager
def _llm_stage_overrides(llm: LLMProvider, timeout_seconds: int, retry_count: int) -> Iterator[None]:
    previous: dict[str, Any] = {}
    for attr, value in {"timeout_seconds": timeout_seconds, "retry_count": retry_count}.items():
        if hasattr(llm, attr):
            previous[attr] = getattr(llm, attr)
            setattr(llm, attr, value)
    try:
        yield
    finally:
        for attr, value in previous.items():
            setattr(llm, attr, value)


@contextmanager
def _bulk_generation_stage_overrides(llm: LLMProvider, generation_mode: str, timeout_seconds: int, retry_count: int) -> Iterator[None]:
    previous: dict[str, Any] = {}
    for attr, value in {"timeout_seconds": timeout_seconds, "retry_count": retry_count}.items():
        if hasattr(llm, attr):
            previous[attr] = getattr(llm, attr)
            setattr(llm, attr, value)
    if _normalize_generation_mode(generation_mode) == "final" and isinstance(llm, DeepSeekProvider):
        for attr in ("configured_model", "model", "thinking_enabled", "reasoning_effort"):
            if hasattr(llm, attr) and attr not in previous:
                previous[attr] = getattr(llm, attr)
        llm.configured_model = _requested_model_for_mode("preview")
        llm.model = normalize_deepseek_model_name(llm.configured_model)
        if hasattr(llm, "thinking_enabled"):
            setattr(llm, "thinking_enabled", False)
        if hasattr(llm, "reasoning_effort"):
            setattr(llm, "reasoning_effort", "")
    try:
        yield
    finally:
        for attr, value in previous.items():
            setattr(llm, attr, value)


def _quiz_generation_max_tokens(generation_mode: str | None = None) -> int | None:
    if _normalize_generation_mode(generation_mode) == "preview":
        return None
    value = getattr(get_settings(), "quiz_generation_max_tokens", None)
    if value in (None, "", 0, "0"):
        return None
    return int(value)


def _provider_name(llm: LLMProvider) -> str:
    if isinstance(llm, DeepSeekProvider):
        return "deepseek"
    name = llm.__class__.__name__
    return name.removesuffix("Provider").lower()


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _response_chars(llm: LLMProvider, result: dict[str, Any]) -> int:
    captured = getattr(llm, "last_response_chars", None)
    if captured is not None:
        return int(captured)
    return len(json.dumps(result, ensure_ascii=False))


def _format_usage(usage: Any) -> str:
    if usage is None:
        return "null"
    return json.dumps(usage, ensure_ascii=False, separators=(",", ":"))


def _token_usage_total(usage: Any) -> int | None:
    if not isinstance(usage, dict):
        return None
    value = usage.get("total_tokens")
    return int(value) if value is not None else None


def _stage_agent(stage: str) -> str:
    return {
        "topic_strategist": "topic_strategist",
        "plan": "product_designer",
        "questions": "question_writer",
        "result_profiles": "result_profile_writer",
        "promotion": "xhs_promotion_writer",
        "assemble": "assembler",
        "programmatic_validation": "validator",
        "self_review": "quality_critic",
        "repair_if_needed": "repair_agent",
        "repair": "repair_agent",
        "final_quality_gate": "quality_gate",
    }.get(stage, stage)


def _log_llm_call(
    *,
    stage: str,
    agent: str,
    provider: str,
    model: str,
    prompt_chars: int,
    response_chars: int,
    elapsed_ms: int,
    usage: Any,
    request_config: dict[str, Any],
) -> None:
    print(
        "[LLM][quiz_generation] "
        f"stage={stage} agent={agent} provider={provider} model={model} "
        f"requested_model={request_config.get('requested_model') or model} actual_model={request_config.get('actual_model') or model} "
        f"streaming_enabled={str(bool(request_config.get('streaming_enabled', False))).lower()} "
        f"response_format_in_payload={str(bool(request_config.get('response_format_in_payload', False))).lower()} "
        f"max_tokens_in_payload={str(bool(request_config.get('max_tokens_in_payload', False))).lower()} "
        f"timeout_seconds={int(request_config.get('timeout_seconds') or 0)} prompt_chars={prompt_chars} "
        f"response_chars={response_chars} elapsed_ms={elapsed_ms} "
        f"started_at={request_config.get('started_at') or ''} finished_at={request_config.get('finished_at') or ''} "
        f"retry_count={int(request_config.get('retry_count') or 0)} degraded={str(bool(request_config.get('degraded', False))).lower()} "
        f"skipped={str(bool(request_config.get('skipped', False))).lower()} reason={request_config.get('reason') or ''} "
        f"usage={_format_usage(usage)} fallback=false"
    )


def _llm_request_config(llm: LLMProvider) -> dict[str, Any]:
    config = getattr(llm, "last_request_config", None)
    if isinstance(config, dict):
        return {
            "streaming_enabled": bool(config.get("streaming_enabled", False)),
            "response_format_in_payload": bool(config.get("response_format_in_payload", False)),
            "max_tokens_in_payload": bool(config.get("max_tokens_in_payload", False)),
            "timeout_seconds": int(config.get("timeout_seconds") or getattr(llm, "timeout_seconds", 0) or 0),
            "batch_index": config.get("batch_index"),
            "retry_count": int(config.get("retry_count") or 0),
            "requested_model": str(config.get("model") or getattr(llm, "configured_model", "") or ""),
            "actual_model": str(getattr(llm, "model", "") or config.get("model") or ""),
        }
    return {
        "streaming_enabled": bool(getattr(llm, "streaming_enabled", False)),
        "response_format_in_payload": False,
        "max_tokens_in_payload": False,
        "timeout_seconds": int(getattr(llm, "timeout_seconds", 0) or 0),
        "batch_index": None,
        "retry_count": 0,
        "requested_model": str(getattr(llm, "configured_model", "") or getattr(llm, "model", "") or ""),
        "actual_model": str(getattr(llm, "model", "") or ""),
    }


def _format_stage_log(metric: dict[str, Any]) -> str:
    return (
        "llm_request "
        f"stage={metric.get('stage')} agent={metric.get('agent')} model={metric.get('model')} "
        f"requested_model={metric.get('requested_model') or metric.get('model')} actual_model={metric.get('actual_model') or metric.get('model')} "
        f"streaming_enabled={str(bool(metric.get('streaming_enabled', False))).lower()} "
        f"response_format_in_payload={str(bool(metric.get('response_format_in_payload', False))).lower()} "
        f"max_tokens_in_payload={str(bool(metric.get('max_tokens_in_payload', False))).lower()} "
        f"timeout_seconds={int(metric.get('timeout_seconds') or 0)} "
        f"prompt_chars={int(metric.get('prompt_chars') or 0)} elapsed_ms={int(metric.get('elapsed_ms') or 0)} "
        f"started_at={metric.get('started_at') or ''} finished_at={metric.get('finished_at') or ''} "
        f"batch_index={metric.get('batch_index')} retry_count={int(metric.get('retry_count') or 0)} "
        f"degraded={str(bool(metric.get('degraded', False))).lower()} skipped={str(bool(metric.get('skipped', False))).lower()} "
        f"success={str(bool(metric.get('success', False))).lower()} reason={metric.get('reason') or ''}"
    )


def _system_prompt() -> str:
    return (
        "你是多领域互动测试商品策划师，不是 SBTI/MBTI 复制器。只输出 JSON 对象，必须符合字段："
        "title, subtitle, product_title, product_description, quiz_domain, quiz_tone, dimensions, "
        "result_profiles, questions, xhs_promotion_package。测试仅供娱乐和自我观察，不能医疗诊断化。"
        "quiz_domain 可选 relationship,family_origin,workplace,pet,cyber_fortune,city_lifestyle,consumption,"
        "emotion_state,social_style,lifestyle,custom。根据 domain 选择 tone：gentle_insight,meme_profile,"
        "cute_pet,cyber_fortune,lifestyle_editorial。不要所有测试都叫人格测试，不要都写心理咨询风。"
        "题目默认 18 道，最低 15，最高 20；pet 默认 15，cyber_fortune 默认 16。每题 3-5 个选项，"
        "每个选项 scores 只能影响 2-3 个维度。题目必须是具体场景或具体感受，不要像考试/量表，"
        "不要重复完整 title，不要写“第 X 题”。"
        "标题禁止包含：测测、多少道题测出、几分钟、快来测、巨准、超准、不准不要钱、隐藏人格已激活、家人们快测。"
        "result_profiles 必须 6-10 个，默认 8 个。每个 profile 必须包含 key,name,subtitle,tags,"
        "dimension_vector,result_card_title,one_liner,summary,detailed_description,dimension_analysis,"
        "why_you_match,strengths,blind_spots,advice,share_text,xhs_share_caption。"
        "detailed_description 不少于 350 个中文字符，advice 不少于 100 个中文字符。"
        "dimension_analysis 覆盖全部 6 个维度。share_text 适合截图，xhs_share_caption 像真实用户发笔记。"
        "pet 领域补 pet_inner_voice 或 what_your_pet_wants_to_say；cyber_fortune 补 cyber_oracle 或 today_energy；"
        "workplace 补 workplace_positioning/collaboration_style/energy_drain_source/survival_manual；"
        "city_lifestyle 补 city_match_type/life_rhythm/ideal_scene/unsuitable_city_traits。"
            "xhs_promotion_package 必须包含 title,body_main,link_hint,hashtags,style,variants。"
            "variants 必须刚好 3 套不同小红书笔记，每套含 label,title,body_main,link_hint,hashtags,style。"
            "推广文案必须先是一篇正常小红书笔记，最后一句才轻轻挂测试入口。不要硬广，不要写“我做了个测试”“快来测测”“巨准”。"
        "允许使用充分篇幅，不要为了短而牺牲质感；但问卷仍限制 15-20 题。"
    )


def _user_prompt(hotspot: dict[str, Any]) -> str:
    domain = _infer_domain(hotspot)
    tone, question_count = _domain_tone_and_count(domain)
    return (
        f"热点关键词：{hotspot.get('keyword')}\n"
        f"分类：{hotspot.get('category') or ''}\n"
        f"标题：{hotspot.get('raw_title') or ''}\n"
        f"文本：{hotspot.get('raw_text') or ''}\n"
        f"评分：{hotspot.get('score_breakdown') or {}}\n"
        f"建议 quiz_domain：{domain}\n"
        f"建议 quiz_tone：{tone}\n"
        f"建议题数：{question_count}\n"
        "请生成适合小红书虚拟商品发货的多领域轻互动测试。"
    )


def _fallback_spec(hotspot: dict[str, Any]) -> QuizProductSpec:
    keyword = hotspot.get("keyword") or hotspot.get("raw_title") or "最近的状态"
    domain = str(hotspot.get("quiz_domain") or _infer_domain(hotspot))
    tone, question_count = _domain_tone_and_count(domain)
    config = _domain_config(domain, keyword)
    dimensions = config["dimensions"]
    profiles = config["profiles"]
    result_profiles = [_fallback_profile(profile, dimensions, config, domain) for profile in profiles]
    questions = [_fallback_question(index, dimensions, config, domain) for index in range(1, question_count + 1)]
    return QuizProductSpec.model_validate(
        {
            "title": config["title"],
            "subtitle": config["subtitle"],
            "product_title": config["product_title"],
            "product_description": config["product_description"],
            "quiz_domain": domain,
            "quiz_tone": tone,
            "dimensions": dimensions,
            "result_profiles": result_profiles,
            "questions": questions,
            "xhs_promotion_package": config["xhs_promotion_package"],
        }
    )


def _fallback_profile(profile: dict[str, Any], dimensions: list[str], config: dict[str, Any], domain: str) -> dict[str, Any]:
    key = profile["key"]
    name = profile["name"]
    tags = profile["tags"]
    vector = profile["vector"]
    top_dimensions = [dimension for dimension, _ in sorted(zip(dimensions, vector), key=lambda item: item[1], reverse=True)[:2]]
    detail = (
        f"你这次更接近「{name}」。它不是一个固定标签，更像一张可以截图保存的状态卡：把你在{config['scenario_name']}里的反应方式、"
        f"在意顺序和能量流向放到同一张图上。你最醒目的两个维度是{top_dimensions[0]}和{top_dimensions[1]}，所以你遇到选择时，"
        "往往不是简单地凭喜欢或理性做决定，而是会先判断场景里谁在消耗你、什么东西值得你多走一步、哪里需要保留退路。"
        "这个结果的记忆点在于：你有一套很明确的内部导航，只是它平时不一定会被你说出来。别人看到的是你的反应，"
        "你自己感受到的却是很多细小判断同时上线。它有时让你显得很会处理局面，有时也会让你在还没行动前就先累了一轮。"
        "如果把它当成一个轻量观察工具，它提醒你的不是“你应该变成谁”，而是“你已经在用什么方式保护自己、靠近喜欢的东西、"
        "以及绕开没必要的消耗”。当你看见这个模式，就更容易把自动反应改成主动选择：该表达时表达，该撤退时撤退，"
        "该认真时认真，该把事情交给明天时也别硬撑。"
    )
    advice = (
        f"把「{name}」当成一张临时说明书就好。接下来遇到类似场景时，先别急着证明自己没问题，"
        f"可以先问：我现在是在追求{top_dimensions[0]}，还是在补偿{top_dimensions[1]}？如果只能做一个小动作，"
        "就选那个能让局面更清楚、让自己更轻一点的动作。保留你的优势，但别把所有场合都当成必须通关的副本。"
    )
    result = {
        "key": key,
        "name": name,
        "subtitle": profile["subtitle"],
        "tags": tags,
        "dimension_vector": dict(zip(dimensions, vector)),
        "result_card_title": profile["card"],
        "one_liner": profile["one_liner"],
        "summary": f"你在这个主题里更像{name}：不是标准答案型，而是有自己的一套场景判断。",
        "detailed_description": detail,
        "dimension_analysis": {
            dimension: f"{dimension}基准为 {score}，说明你在这个维度上呈现出「{name}」的典型反应强度。"
            for dimension, score in zip(dimensions, vector)
        },
        "why_you_match": [
            f"你的选择更常把{top_dimensions[0]}放在前面，说明它是你的第一判断入口。",
            f"你对{top_dimensions[1]}相关场景的反应稳定，和这张结果卡的基准画像接近。",
            "你不是只看单一答案，而是会在场景、情绪和现实成本之间来回校准。",
        ],
        "strengths": [
            "能捕捉场景里的真实重点，不容易被表面热闹带走。",
            "愿意为自己在意的东西投入能量，同时保留必要判断。",
            "能把复杂感受整理成行动线索，适合做阶段性复盘。",
        ],
        "blind_spots": [
            "容易提前预演太多可能性，行动前就先消耗一部分电量。",
            "想把场面处理得体时，可能忽略自己真正想保留的边界。",
        ],
        "advice": advice,
        "suitable_scenarios": config["suitable_scenarios"],
        "unsuitable_scenarios": ["医疗诊断", "替代专业心理咨询", "给他人贴永久标签"],
        "share_text": f"我的结果卡：{profile['card']}｜关键词是{top_dimensions[0]}和{top_dimensions[1]}。",
        "xhs_share_caption": f"这个结果有点像把我最近的状态截图了：{profile['one_liner']}",
        "illustration_hint": profile.get("illustration_hint", ""),
    }
    result.update(_domain_extra_fields(domain, name))
    return result


def _fallback_question(index: int, dimensions: list[str], config: dict[str, Any], domain: str) -> dict[str, Any]:
    scenes = config["question_scenes"]
    scene = scenes[(index - 1) % len(scenes)]
    option_templates = config["option_templates"]
    return {
        "question_text": scene,
        "options": [
            {
                "label": label,
                "text": text,
                "emoji": emoji,
                "scores": {dimension: score for dimension, score in scores.items() if dimension in dimensions},
            }
            for label, text, emoji, scores in option_templates
        ],
    }


def _infer_domain(hotspot: dict[str, Any]) -> str:
    text = " ".join(
        str(hotspot.get(key) or "")
        for key in ("keyword", "category", "raw_title", "raw_text")
    ).lower()
    if any(word in text for word in ["狗", "猫", "宠物", "铲屎", "pet"]):
        return "pet"
    if any(word in text for word in ["赛博", "运势", "玄学", "算命", "签", "能量"]):
        return "cyber_fortune"
    if any(word in text for word in ["城市", "生活方式", "居住", "通勤"]):
        return "city_lifestyle"
    if any(word in text for word in ["原生家庭", "家庭", "父母"]):
        return "family_origin"
    if any(word in text for word in ["职场", "公司", "上班", "同事", "老板"]):
        return "workplace"
    if any(word in text for word in ["消费", "买", "预算", "花钱"]):
        return "consumption"
    if any(word in text for word in ["情绪", "精神状态", "内耗"]):
        return "emotion_state"
    if any(word in text for word in ["社交", "朋友", "聚会"]):
        return "social_style"
    if any(word in text for word in ["恋爱", "亲密关系", "两性", "关系"]):
        return "relationship"
    return "custom"


def _domain_tone_and_count(domain: str) -> tuple[str, int]:
    return DOMAIN_TONE_DEFAULTS.get(domain, DOMAIN_TONE_DEFAULTS["custom"])


def _domain_config(domain: str, keyword: str) -> dict[str, Any]:
    base = {
        "scenario_name": keyword,
        "suitable_scenarios": ["截图分享", "轻量自我观察", "朋友间讨论"],
    }
    configs = {
        "family_origin": {
            "title": "我在关系里的默认反应，可能很早就写好了",
            "subtitle": "根据你的选择生成一张关系反应结果卡。",
            "product_title": "关系默认反应观察卡",
            "product_description": "从日常相处、冲突、边界和安全感里，看见一些很早形成的反应脚本。",
            "scenario_name": "关系里的默认反应",
            "dimensions": ["安全感", "边界感", "讨好惯性", "独立性", "冲突处理", "情绪表达"],
            "question_scenes": [
                "对方突然冷下来，但没有说原因，你更像？",
                "别人一句“你想太多了”落下来，你第一反应是？",
                "一段关系里出现分歧，你最容易先做哪件事？",
                "被夸懂事的时候，你心里更接近哪种弹幕？",
                "计划被临时打乱，你最先在意的是？",
                "别人需要你帮忙，但你已经很累了，你会？",
                "有人语气变重，你会自动进入哪种模式？",
                "关系里要表达不满时，你通常卡在哪一步？",
                "你突然意识到自己又在忍，下一秒会？",
                "面对亲近的人失望，你更像？",
                "需要开口要一个拥抱或回应时，你会？",
                "别人越界但态度很好，你更可能？",
                "关系里的安全感对你来说更像什么？",
                "被误解后，你最想先解决的是？",
                "一件小事反复让你不舒服，你会？",
                "对方问“你到底想怎样”，你脑内最像？",
                "真正放松的关系，对你来说要有？",
                "如果给现在的自己一句提醒，你会选？",
            ],
            "promotion": {
                "title": "我好像总是在关系里先退一步",
                "body_main": "以前以为自己只是比较好说话，后来才发现，我很多时候是在下意识避免冲突。别人还没生气，我已经开始解释；事情还没变严重，我已经先让步。能意识到这一点之后，才慢慢开始分清楚，体贴和委屈自己其实不是一回事。",
                "link_hint": "最后留了个小入口，无聊的时候可以看看。",
                "hashtags": ["原生家庭", "亲密关系", "安全感", "自我观察"],
                "style": "关系类笔记",
            },
        },
        "pet": {
            "title": "如果狗狗会写日记，它会怎么描述你",
            "subtitle": "根据你的选择生成一张铲屎官观察卡。",
            "product_title": "狗狗内心日记结果卡",
            "product_description": "用狗狗拟人视角，看看你们的相处模式、黏人程度和互相研究的方式。",
            "scenario_name": "你和狗狗的相处",
            "dimensions": ["黏人指数", "安全基地", "玩耍电量", "审查欲", "情绪同步", "投喂信任"],
            "question_scenes": [
                "你刚回家，它扑过来又突然跑开，它可能在想？",
                "你坐下看手机，它把头塞到你手边，下一步像是？",
                "它叼来玩具但不松口，这个行为更像？",
                "你出门前换鞋，它突然安静地盯着你，像在？",
                "你摸了别的狗回家，它第一反应更像？",
                "它半夜突然挤过来睡，你觉得它在表达？",
                "你假装哭一下，它会怎么处理现场？",
                "你拿出零食袋，它的眼神更像哪种弹幕？",
                "它犯错后偷看你表情，内心 OS 更像？",
                "你忙到没空陪它，它会用哪种方式提醒你？",
                "散步路线突然改变，它可能会？",
                "你叫它名字但没给奖励，它会？",
                "它把爪子搭在你身上，最像哪种申请？",
                "你和朋友说话太久，它会？",
                "如果它给你打分，最可能扣分的地方是？",
            ],
            "promotion": {
                "title": "有些人表面没事，心里已经想很多遍了",
                "body_main": "我发现自己经常是那种表面看起来很平静的人，但其实脑子里已经把一件小事拆开想了很多遍。不是故意复杂化，只是太容易注意到别人的语气和变化。后来想想，这种敏感也不全是坏事，只是有时候确实会累。",
                "link_hint": "最后放个小入口，无聊的时候可以看看。",
                "hashtags": ["狗狗", "宠物日常", "铲屎官", "人宠关系"],
                "style": "日常观察",
            },
        },
        "cyber_fortune": {
            "title": "给你的精神状态抽一张赛博签",
            "subtitle": "根据你的选择生成一张不太正经的今日状态签。",
            "product_title": "赛博精神签结果卡",
            "product_description": "把最近的精神状态交给一个不太正经的玄学系统，得到一张适合截图的能量提示。",
            "scenario_name": "最近的精神天气",
            "dimensions": ["电量余额", "混乱指数", "行动火花", "情绪潮汐", "直觉信号", "回血能力"],
            "question_scenes": [
                "如果今天的精神状态是一种天气，你更像？",
                "早上睁眼那一秒，你的系统提示更像？",
                "消息弹出来但你暂时不想回，原因更像？",
                "早上通勤路上已经打开手机，你更适合被哪种方式启动？",
                "如果脑内有一个后台程序，它现在在跑什么？",
                "遇到一点小麻烦，你的第一反应像哪种特效？",
                "别人问你最近怎么样，你更想发哪张表情包？",
                "如果给今天抽一个宜忌，你最需要哪条？",
                "上班路上看到待办消息，任务还没开始你已经累了，像是因为？",
                "突然有一点好运，你会怎么接住？",
                "当计划失控，你的宇宙天气会变成？",
                "下班回到房间后，今天最能让你回血的是？",
                "刷到别人新进展时，你对未来的感觉更像哪种画面？",
                "如果有一个精神充电口，它可能藏在？",
                "晚上在房间关灯后，你最想把哪件事交给宇宙？",
                "手机突然弹出一条给现在自己的提醒，你会选？",
            ],
            "promotion": {
                "title": "原来我不是懒，是太容易被消耗了",
                "body_main": "最近才发现，我不是不想说话，也不是故意冷淡，只是很多时候真的需要一点时间把自己放回来。以前会因为这种状态有点内疚，现在反而觉得，能知道自己什么时候需要休息，也算是一种边界感。",
                "link_hint": "我把那个小入口放最后了，感兴趣可以自取。",
                "hashtags": ["精神状态", "赛博算命", "情绪状态", "电子签"],
                "style": "情绪类笔记",
            },
        },
        "workplace": {
            "title": "你在团队里的隐藏使用说明书",
            "subtitle": "根据你的选择生成一张职场生态位结果卡。",
            "product_title": "职场隐藏使用说明书",
            "product_description": "从协作、边界、沟通和能量消耗里，看见你在团队中的默认角色。",
            "scenario_name": "公司和团队协作",
            "dimensions": ["表达推进", "边界清晰", "协作弹性", "情绪劳动", "问题拆解", "回血能力"],
            "question_scenes": [
                "群里突然安静下来，但事情还没解决，你更像？",
                "需求被改了三遍，对方还说只是小调整，你会？",
                "会议上有人把锅轻轻推过来，你第一反应是？",
                "同事私聊你吐槽另一个人，你更可能？",
                "老板说“你看着办”，你脑内弹幕是？",
                "一个流程明显不合理，但大家都习惯了，你会？",
                "临下班突然来活，你最先判断的是？",
                "团队气氛有点僵，你通常扮演什么角色？",
                "别人一直不回关键消息，你会怎么推进？",
                "被夸靠谱的时候，你心里更像？",
                "需要拒绝不属于你的事，你会卡在哪？",
                "项目复盘时，你最想先讲清楚什么？",
                "新人来问你很多细节，你更像？",
                "你最怕哪种工作消耗？",
                "如果给职场的自己写便签，你会写？",
                "一个机会出现但很麻烦，你会先看？",
                "和强势的人协作，你更容易启动？",
                "真正舒服的团队，对你来说必须有？",
            ],
            "promotion": {
                "title": "有些人表面没事，心里已经想很多遍了",
                "body_main": "我发现自己经常是那种表面看起来很平静的人，但其实脑子里已经把一件小事拆开想了很多遍。不是故意复杂化，只是太容易注意到别人的语气和变化。后来想想，这种敏感也不全是坏事，只是有时候确实会累。",
                "link_hint": "最后放个小入口，无聊的时候可以看看。",
                "hashtags": ["职场", "打工人", "团队协作", "职场生态位"],
                "style": "职场类碎碎念",
            },
        },
        "city_lifestyle": {
            "title": "你真正适合的城市，可能不是你嘴上说的那一个",
            "subtitle": "根据你的选择生成一张城市生活匹配卡。",
            "product_title": "城市生活匹配结果卡",
            "product_description": "从生活节奏、赚钱偏好、居住环境和烟火气里，看见你更适合哪种城市生活。",
            "scenario_name": "城市生活方式",
            "dimensions": ["生活节奏", "赚钱指数", "居住环境", "美食烟火", "开放国际", "安稳配套"],
            "question_scenes": [
                "如果周五晚上还有一点电，你最想把它花在哪里？",
                "选住处时，哪件事会让你立刻心动？",
                "一座城市最先劝退你的，通常是？",
                "朋友说某城市机会很多但很卷，你会先想？",
                "理想的下班路上，最好出现什么？",
                "你对通勤的底线更像？",
                "周末醒来没计划，你希望城市给你什么？",
                "如果收入涨了但生活变窄，你会？",
                "你最需要城市提供哪种安全感？",
                "陌生城市里最让你放松的是？",
                "一座城市的烟火气，对你意味着？",
                "你更愿意把钱花在什么生活体验上？",
                "当城市太快，你会怎么找回节奏？",
                "如果搬家只能保留一个条件，你选？",
                "你理想中的社区氛围更像？",
                "城市给你的自由感，最应该体现在？",
                "你最不适合哪种城市性格？",
                "最后决定留下，通常因为？",
            ],
            "promotion": {
                "title": "原来我不是懒，是太容易被消耗了",
                "body_main": "最近才发现，我不是不想说话，也不是故意冷淡，只是很多时候真的需要一点时间把自己放回来。以前会因为这种状态有点内疚，现在反而觉得，能知道自己什么时候需要休息，也算是一种边界感。",
                "link_hint": "我把那个小入口放最后了，感兴趣可以自取。",
                "hashtags": ["城市生活", "生活方式", "年轻人居住", "城市选择"],
                "style": "生活方式笔记",
            },
        },
    }
    selected = configs.get(domain, configs["family_origin"])
    profiles = _default_profiles()
    option_templates = [
        ("A", "主动把事情摊开，不想让问题继续在空气里发酵", "⚡", {selected["dimensions"][0]: 2, selected["dimensions"][2]: 1, selected["dimensions"][4]: 1}),
        ("B", "先观察一下局面，确认自己不是又在自动接锅", "🧭", {selected["dimensions"][1]: 2, selected["dimensions"][3]: 1, selected["dimensions"][5]: 1}),
        ("C", "找一个熟悉的出口缓一下，别让情绪直接接管方向盘", "💬", {selected["dimensions"][2]: 1, selected["dimensions"][4]: 2, selected["dimensions"][5]: 1}),
        ("D", "表面先稳住，心里已经开始写一份离线说明书", "🌙", {selected["dimensions"][0]: 1, selected["dimensions"][1]: 1, selected["dimensions"][3]: 2}),
    ]
    selected["profiles"] = profiles
    selected["option_templates"] = option_templates
    promotion = selected.pop("promotion")
    selected["xhs_promotion_package"] = {
        **promotion,
        "variants": _ensure_three_promotion_variants([], promotion),
    }
    return {**base, **selected}


def _default_profiles() -> list[dict[str, Any]]:
    return [
        {"key": "spark", "name": "弹幕先行者", "subtitle": "反应快，心里戏也快", "tags": ["快反应", "会表达"], "vector": [90, 48, 84, 55, 62, 70], "card": "你是弹幕先行者", "one_liner": "嘴上还没说完，心里已经剪好三版预告。"},
        {"key": "harbor", "name": "低噪港湾", "subtitle": "不抢镜，但很稳", "tags": ["稳定", "慢热"], "vector": [52, 92, 48, 76, 58, 82], "card": "你是低噪港湾", "one_liner": "真正让你安心的东西，通常没有那么吵。"},
        {"key": "radar", "name": "气氛雷达", "subtitle": "空气一变，你先收到通知", "tags": ["敏锐", "会读场"], "vector": [66, 72, 54, 92, 78, 58], "card": "你是气氛雷达", "one_liner": "别人还在聊天，你已经听见了没说出口的部分。"},
        {"key": "battery", "name": "省电模式专家", "subtitle": "能量管理比硬撑重要", "tags": ["低耗", "会撤退"], "vector": [48, 86, 46, 62, 58, 94], "card": "你是省电模式专家", "one_liner": "不是冷漠，是你知道电量要花在刀刃上。"},
        {"key": "builder", "name": "慢慢搭台的人", "subtitle": "不靠爆发，靠持续把局面搭起来", "tags": ["长期主义", "可靠"], "vector": [62, 78, 72, 66, 82, 74], "card": "你是慢慢搭台的人", "one_liner": "你不一定最快，但很会把事情留到能继续的地方。"},
        {"key": "mirror", "name": "内心镜头师", "subtitle": "会把细节拍成证据", "tags": ["自省", "细节控"], "vector": [58, 70, 64, 88, 74, 66], "card": "你是内心镜头师", "one_liner": "你记住的不是事件，是当时空气里的纹理。"},
        {"key": "navigator", "name": "边界导航员", "subtitle": "知道靠近，也知道转弯", "tags": ["边界", "清醒"], "vector": [72, 88, 68, 58, 74, 76], "card": "你是边界导航员", "one_liner": "你不是难接近，你只是需要看见清楚的路标。"},
        {"key": "spotlight", "name": "现场点亮器", "subtitle": "一出现，气氛就有了开关", "tags": ["感染力", "带节奏"], "vector": [94, 54, 86, 64, 70, 62], "card": "你是现场点亮器", "one_liner": "你不一定想当主角，但经常把场子点亮。"},
    ]


def _domain_extra_fields(domain: str, name: str) -> dict[str, str]:
    if domain == "pet":
        return {
            "pet_inner_voice": f"今天的人类还是很值得观察，尤其是{name}模式启动的时候。",
            "what_your_pet_wants_to_say": "多陪我一会儿，手机可以晚点再研究。",
            "owner_pet_dynamic": "你们像互相研究的室友，一个负责装懂，一个负责假装没看穿。",
        }
    if domain == "cyber_fortune":
        return {
            "cyber_oracle": f"电子签文：{name}上线，宜慢启动，忌强行满格。",
            "today_energy": "能量不低，但分布很玄学，需要留一点给自己。",
            "lucky_hint": "幸运提示：把一个没必要的窗口关掉。",
            "avoid_hint": "避雷提示：不要在低电量时做终身决定。",
        }
    if domain == "workplace":
        return {
            "workplace_positioning": f"你在团队里更像{name}，不是职位决定，而是默认角色决定。",
            "collaboration_style": "适合边界清楚、反馈明确、少一点隐形情绪劳动的协作。",
            "energy_drain_source": "最耗你的是反复猜测和不说清楚的责任归属。",
            "survival_manual": "先确认需求，再确认边界，最后确认这件事是否真的归你。",
        }
    if domain == "city_lifestyle":
        return {
            "city_match_type": f"{name}型城市偏好",
            "life_rhythm": "适合有节奏但不窒息的生活速度。",
            "ideal_scene": "下班后还能拥有一点自己的街角、灯光和晚风。",
            "unsuitable_city_traits": "过度消耗、通勤失控、生活只剩效率指标。",
        }
    return {}


def _unique_slug(title: str) -> str:
    base = _slugify(title) or "quiz"
    slug = base
    suffix = 2
    try:
        while select_rows("quiz_products", filters={"slug": f"eq.{slug}"}, limit=1):
            slug = f"{base}-{suffix}"
            suffix += 1
    except DatabaseError:
        return f"{base}-{uuid.uuid4().hex[:8]}"
    return slug


def _slugify(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", value.strip().lower()).strip("-")
    return text[:80]
