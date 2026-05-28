from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import insert_rows, select_rows
from app.models import QuizProductSpec
from app.services.quiz_product_generator import _slugify, generate_quiz_product_from_hotspot


FIXTURE_PATH = ROOT / "app" / "fixtures" / "demo_quiz_product.json"
DEMO_ACCESS_CODE = "DEMO2026"


def load_demo_spec(quiz_title: str | None = None, fixture_path: Path | None = None) -> QuizProductSpec:
    path = fixture_path or FIXTURE_PATH
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Demo fixture not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Demo fixture is not valid JSON: {path}") from exc
    if quiz_title:
        payload["title"] = quiz_title
        payload["product_title"] = f"{quiz_title}专属报告"
    return QuizProductSpec.model_validate(payload)


def seed_demo_quiz(
    *,
    base_url: str = "http://127.0.0.1:8001",
    hotspot_title: str = "小红书关系人格演示",
    quiz_title: str | None = None,
    fixture_path: Path | None = None,
    access_code_value: str = DEMO_ACCESS_CODE,
    use_llm: bool = False,
    allow_fallback: bool = False,
    force_regenerate: bool = False,
    local_hotspot: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    stages_run: list[str] = ["load_fixture"]
    base_url = base_url.rstrip("/")
    spec = load_demo_spec(quiz_title, fixture_path=fixture_path)
    slug = _slugify(spec.title) or "demo-quiz"
    dashboard_url = f"{base_url}/dashboard"

    if dry_run:
        stages_run.append("dry_run")
        return _result(
            quiz_product_id="dry-run",
            slug=slug,
            access_code=access_code_value,
            base_url=base_url,
            dashboard_url=dashboard_url,
            generation_metadata={},
            stages_run=stages_run,
            hotspot_source="local" if local_hotspot else "supabase",
        )

    if local_hotspot:
        hotspot = _local_demo_hotspot(hotspot_title=hotspot_title, quiz_title=spec.title, spec=spec)
        stages_run.append("local_hotspot")
        hotspot_source = "local"
    else:
        hotspot = _get_or_create_demo_hotspot(hotspot_title)
        stages_run.append("get_or_create_hotspot")
        hotspot_source = "supabase"
    questions: list[dict[str, Any]] = []
    generation_metadata: dict[str, Any] = {}

    if use_llm:
        stages_run.append("force_regenerate" if force_regenerate else "llm_generate")
        hotspot_input = hotspot if local_hotspot else str(hotspot["id"])
        generated = generate_quiz_product_from_hotspot(hotspot_input, allow_fallback=allow_fallback)
        product = generated["quiz_product"]
        questions = generated["questions"]
        slug = str(product["slug"])
        generation_metadata = dict(generated.get("generation_metadata") or product.get("generation_metadata") or {})
    else:
        product = None if local_hotspot else _find_quiz_by_slug(slug)
        if product and not force_regenerate:
            stages_run.append("reuse_existing_quiz_product")
            generation_metadata = dict(product.get("generation_metadata") or {})
        elif force_regenerate:
            slug = _timestamped_slug(slug)
            stages_run.append("force_regenerate_fixture")
            product = _create_quiz_from_fixture(hotspot, spec, slug)
        else:
            stages_run.append("create_fixture_quiz_product")
            product = _create_quiz_from_fixture(hotspot, spec, slug)

    if not questions:
        questions = select_rows("quiz_questions", filters={"quiz_product_id": f"eq.{product['id']}"}, limit=100, order="question_order.asc")
    if not questions and not use_llm:
        stages_run.append("create_fixture_questions")
        questions = _create_questions_from_fixture(str(product["id"]), spec)
    if len(questions) < 15:
        raise RuntimeError(f"Demo quiz has too few questions: {len(questions)}. Expected at least 15.")

    access_code = _get_or_create_access_code(str(product["id"]), access_code_value)
    stages_run.append("get_or_create_access_code")
    return _result(
        quiz_product_id=str(product["id"]),
        slug=str(product["slug"]),
        access_code=str(access_code["access_code"]),
        base_url=base_url,
        dashboard_url=dashboard_url,
        generation_metadata=generation_metadata,
        stages_run=stages_run,
        hotspot_source=hotspot_source,
    )


def _get_or_create_demo_hotspot(title: str) -> dict[str, Any]:
    rows = select_rows("hotspots", filters={"source": "eq.demo", "keyword": f"eq.{title}"}, limit=1)
    if rows:
        return rows[0]
    created = insert_rows(
        "hotspots",
        [
            {
                "keyword": title,
                "source": "demo",
                "raw_title": title,
                "raw_text": "用于稳定演示 Quiz Product Engine 的小红书轻量心理测试热点。",
                "heat_score": 88,
                "final_hotspot_score": 88,
                "score_breakdown": {"demo": 88},
                "score_reasons": ["稳定演示数据", "可重复生成"],
                "source_count": 1,
                "source_detail": {"demo_seed": True},
                "emotion_tag": "self_exploration",
                "category": "quiz_demo",
                "status": "ready",
            }
        ],
    )
    return created[0]


def _local_demo_hotspot(*, hotspot_title: str, quiz_title: str, spec: QuizProductSpec) -> dict[str, Any]:
    return {
        "id": f"local-{spec.quiz_domain}",
        "title": quiz_title,
        "keyword": quiz_title,
        "category": spec.quiz_domain,
        "source": "local",
        "raw_title": quiz_title,
        "raw_text": f"本地 seed 热点：{hotspot_title}。用于在 Supabase hotspots 网络不稳定时直接测试 quiz LLM 生成链路。",
        "final_hotspot_score": 88,
        "score_breakdown": {"local_seed": 88},
        "recommended_test_type": spec.quiz_domain,
        "quiz_domain": spec.quiz_domain,
        "quiz_tone": spec.quiz_tone,
    }


def _find_quiz_by_slug(slug: str) -> dict[str, Any] | None:
    rows = select_rows("quiz_products", filters={"slug": f"eq.{slug}"}, limit=1)
    return rows[0] if rows else None


def _timestamped_slug(slug: str) -> str:
    return f"{slug}-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}"


def _create_quiz_from_fixture(hotspot: dict[str, Any], spec: QuizProductSpec, slug: str) -> dict[str, Any]:
    created = insert_rows(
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
            }
        ],
    )
    product = created[0]
    _create_questions_from_fixture(str(product["id"]), spec)
    return product


def _create_questions_from_fixture(quiz_product_id: str, spec: QuizProductSpec) -> list[dict[str, Any]]:
    return insert_rows(
        "quiz_questions",
        [
            {
                "quiz_product_id": quiz_product_id,
                "question_order": index + 1,
                "question_text": question.question_text,
                "options_json": [option.model_dump() for option in question.options],
            }
            for index, question in enumerate(spec.questions)
        ],
    )


def _get_or_create_access_code(quiz_product_id: str, access_code_value: str = DEMO_ACCESS_CODE) -> dict[str, Any]:
    rows = select_rows(
        "quiz_access_codes",
        filters={"quiz_product_id": f"eq.{quiz_product_id}", "access_code": f"eq.{access_code_value}"},
        limit=1,
    )
    if rows:
        return rows[0]
    created = insert_rows(
        "quiz_access_codes",
        [
            {
                "quiz_product_id": quiz_product_id,
                "access_code": access_code_value,
                "max_uses": 9999,
                "used_count": 0,
                "is_active": True,
            }
        ],
    )
    return created[0]


def _result(
    *,
    quiz_product_id: str,
    slug: str,
    access_code: str,
    base_url: str,
    dashboard_url: str,
    generation_metadata: dict[str, Any],
    stages_run: list[str],
    hotspot_source: str,
) -> dict[str, Any]:
    quiz_url = f"{base_url}/quiz/{slug}"
    token_usage_total = generation_metadata.get("token_usage_total")
    fulfillment_message = (
        "商品已发货\n\n"
        f"发货链接：\n{quiz_url}\n\n"
        f"验证码：\n{access_code}\n\n"
        "复制到浏览器，即可开始测试。\n"
        "请注意验证码不能有空格。\n"
        "测试不限使用次数和时间。\n"
        "有任何问题请第一时间联系客服。"
    )
    return {
        "quiz_product_id": quiz_product_id,
        "slug": slug,
        "access_code": access_code,
        "quiz_url": quiz_url,
        "dashboard_url": dashboard_url,
        "hotspot_source": hotspot_source,
        "used_llm": bool(generation_metadata.get("used_llm", False)),
        "used_fallback": bool(generation_metadata.get("used_fallback", False)),
        "provider": generation_metadata.get("provider"),
        "model": generation_metadata.get("model"),
        "generation_metadata": generation_metadata,
        "stages_run": stages_run,
        "elapsed_ms_total": generation_metadata.get("elapsed_ms_total"),
        "prompt_chars_total": generation_metadata.get("prompt_chars_total"),
        "response_chars_total": generation_metadata.get("response_chars_total"),
        "token_usage_total": token_usage_total,
        "fulfillment_message": fulfillment_message,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed a stable demo quiz product without calling LLM by default.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8001", help="Base URL used in printed quiz/dashboard links.")
    parser.add_argument("--hotspot-title", default="小红书关系人格演示", help="Demo hotspot keyword/title.")
    parser.add_argument("--quiz-title", default=None, help="Override fixture quiz title.")
    parser.add_argument("--fixture-path", default=str(FIXTURE_PATH), help="Quiz fixture JSON path.")
    parser.add_argument("--access-code", default=DEMO_ACCESS_CODE, help="Stable demo access code.")
    parser.add_argument("--use-llm", action="store_true", help="Call configured quiz generation model instead of fixture when product does not exist.")
    parser.add_argument("--allow-fallback", action="store_true", help="Allow deterministic fallback if the quiz LLM call fails.")
    parser.add_argument("--force-regenerate", action="store_true", help="Create a new demo quiz product instead of reusing an existing slug.")
    parser.add_argument("--local-hotspot", action="store_true", help="Use a local demo hotspot and skip Supabase hotspots lookup.")
    parser.add_argument("--skip-supabase-hotspot", action="store_true", help="Alias for --local-hotspot.")
    parser.add_argument("--dry-run", action="store_true", help="Validate fixture and print deterministic output without database writes.")
    args = parser.parse_args()

    result = seed_demo_quiz(
        base_url=args.base_url,
        hotspot_title=args.hotspot_title,
        quiz_title=args.quiz_title,
        fixture_path=Path(args.fixture_path),
        access_code_value=args.access_code,
        use_llm=args.use_llm,
        allow_fallback=args.allow_fallback,
        force_regenerate=args.force_regenerate,
        local_hotspot=args.local_hotspot or args.skip_supabase_hotspot,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"seed demo quiz failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
