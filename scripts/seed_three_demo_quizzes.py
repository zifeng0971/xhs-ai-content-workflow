from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.seed_demo_quiz import seed_demo_quiz


DEMO_QUIZZES = [
    {
        "domain": "family_origin",
        "title": "我在关系里的默认反应，可能很早就写好了",
        "hotspot_title": "原生家庭默认反应",
        "fixture_path": ROOT / "app" / "fixtures" / "demo_quiz_family.json",
        "access_code": "FAMILY26",
    },
    {
        "domain": "pet",
        "title": "如果狗狗会写日记，它会怎么描述你",
        "hotspot_title": "狗狗内心日记",
        "fixture_path": ROOT / "app" / "fixtures" / "demo_quiz_pet.json",
        "access_code": "DOGDIARY",
    },
    {
        "domain": "cyber_fortune",
        "title": "给你的精神状态抽一张赛博签",
        "hotspot_title": "赛博精神签",
        "fixture_path": ROOT / "app" / "fixtures" / "demo_quiz_cyber_fortune.json",
        "access_code": "CYBER26",
    },
]


def seed_three_demo_quizzes(
    *,
    base_url: str = "http://127.0.0.1:8001",
    use_llm: bool = False,
    allow_fallback: bool = False,
    force_regenerate: bool = False,
    local_hotspot: bool = False,
    only: str | None = None,
    continue_on_error: bool = False,
    emit_results: bool = False,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    results = []
    for item in _selected_demo_quizzes(only):
        try:
            result = seed_demo_quiz(
                base_url=base_url,
                hotspot_title=str(item["hotspot_title"]),
                quiz_title=str(item["title"]),
                fixture_path=Path(item["fixture_path"]),
                access_code_value=str(item["access_code"]),
                use_llm=use_llm,
                allow_fallback=allow_fallback,
                force_regenerate=force_regenerate,
                local_hotspot=local_hotspot,
                dry_run=dry_run,
            )
            payload = {"domain": item["domain"], "title": item["title"], **result}
            results.append(payload)
            if emit_results:
                print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
        except Exception as exc:
            payload = {"domain": item["domain"], "title": item["title"], "ok": False, "error": str(exc)}
            results.append(payload)
            if emit_results:
                print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
            if not continue_on_error:
                raise
    return results


def _selected_demo_quizzes(only: str | None) -> list[dict[str, Any]]:
    if not only:
        return DEMO_QUIZZES
    return [item for item in DEMO_QUIZZES if item["domain"] == only]


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed three stable demo quiz products.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8001", help="Base URL used in printed links.")
    parser.add_argument("--use-llm", action="store_true", help="Call configured quiz generation model deepseek-v4-pro when products do not exist.")
    parser.add_argument("--allow-fallback", action="store_true", help="Allow deterministic fallback if a quiz LLM call fails.")
    parser.add_argument("--force-regenerate", action="store_true", help="Create new quiz products instead of reusing existing demo slugs.")
    parser.add_argument("--local-hotspot", action="store_true", help="Use local demo hotspots and skip Supabase hotspots lookup.")
    parser.add_argument("--skip-supabase-hotspot", action="store_true", help="Alias for --local-hotspot.")
    parser.add_argument("--only", choices=["family_origin", "pet", "cyber_fortune"], default=None, help="Generate only one demo quiz domain.")
    parser.add_argument("--continue-on-error", action="store_true", help="Continue generating later demo quizzes after one item fails.")
    parser.add_argument("--dry-run", action="store_true", help="Validate fixtures and print output without database writes.")
    args = parser.parse_args()

    seed_three_demo_quizzes(
        base_url=args.base_url,
        use_llm=args.use_llm,
        allow_fallback=args.allow_fallback,
        force_regenerate=args.force_regenerate,
        local_hotspot=args.local_hotspot or args.skip_supabase_hotspot,
        only=args.only,
        continue_on_error=args.continue_on_error,
        emit_results=True,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"seed three demo quizzes failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
