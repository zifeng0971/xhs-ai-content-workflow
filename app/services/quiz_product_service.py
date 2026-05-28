from __future__ import annotations

import secrets
import string
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.config import get_settings
from app.db import insert_rows, select_rows, update_row
from app.services.quiz_scoring import score_quiz


def get_quiz_by_slug(slug: str) -> dict[str, Any] | None:
    rows = select_rows("quiz_products", filters={"slug": f"eq.{slug}"}, limit=1)
    return rows[0] if rows else None


def get_quiz_questions(quiz_product_id: str) -> list[dict[str, Any]]:
    return select_rows("quiz_questions", filters={"quiz_product_id": f"eq.{quiz_product_id}"}, limit=50, order="question_order.asc")


def create_access_code(quiz_product_id: str, max_uses: int = 9999) -> dict[str, Any]:
    alphabet = string.ascii_uppercase + string.digits
    code = "".join(secrets.choice(alphabet) for _ in range(8))
    return insert_rows(
        "quiz_access_codes",
        [{"quiz_product_id": quiz_product_id, "access_code": code, "max_uses": max_uses, "used_count": 0, "is_active": True}],
    )[0]


def verify_access_code(slug: str, access_code: str) -> dict[str, Any]:
    quiz = get_quiz_by_slug(slug)
    if not quiz:
        raise RuntimeError("Quiz not found.")
    code = _find_active_code(quiz["id"], access_code)
    if not code:
        raise RuntimeError("验证码无效或已不可用。")
    session = insert_rows(
        "quiz_sessions",
        [
            {
                "quiz_product_id": quiz["id"],
                "access_code": code["access_code"],
                "answers_json": [],
                "dimension_scores_json": {},
                "result_payload_json": {},
            }
        ],
    )[0]
    update_row("quiz_access_codes", code["id"], {"used_count": int(code.get("used_count") or 0) + 1})
    return {"quiz": quiz, "session": session}


def submit_quiz(session_id: str, answers: list[dict[str, Any]]) -> dict[str, Any]:
    sessions = select_rows("quiz_sessions", filters={"id": f"eq.{session_id}"}, limit=1)
    if not sessions:
        raise RuntimeError("Session not found.")
    session = sessions[0]
    quiz = select_rows("quiz_products", filters={"id": f"eq.{session['quiz_product_id']}"}, limit=1)[0]
    questions = get_quiz_questions(quiz["id"])
    scored = score_quiz(quiz.get("dimensions_json") or [], questions, answers, quiz.get("result_profiles_json") or [])
    update_row(
        "quiz_sessions",
        session_id,
        {
            "answers_json": answers,
            "dimension_scores_json": scored["dimension_scores"],
            "result_profile_key": scored["result_profile_key"],
            "result_payload_json": scored["result_payload"],
        },
    )
    return {"session_id": session_id, **scored}


def get_result(session_id: str) -> dict[str, Any]:
    sessions = select_rows("quiz_sessions", filters={"id": f"eq.{session_id}"}, limit=1)
    if not sessions:
        raise RuntimeError("Session not found.")
    session = sessions[0]
    quiz = select_rows("quiz_products", filters={"id": f"eq.{session['quiz_product_id']}"}, limit=1)[0]
    return {"quiz": quiz, "session": session, "result": session.get("result_payload_json") or {}}


def build_delivery_message(quiz_product_id: str, access_code: str) -> str:
    quiz = select_rows("quiz_products", filters={"id": f"eq.{quiz_product_id}"}, limit=1)[0]
    quiz_url = f"{get_settings().app_base_url.rstrip('/')}/quiz/{quiz['slug']}"
    return (
        "商品已发货\n\n"
        f"发货链接：\n{quiz_url}\n\n"
        f"验证码：\n{access_code}\n\n"
        "复制到浏览器，即可开始测试。\n"
        "请注意验证码不能有空格。\n"
        "测试不限使用次数和时间。\n"
        "有任何问题请第一时间联系客服。"
    )


def list_quiz_products(limit: int = 20, show_archived: bool = False) -> list[dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=4) as executor:
        products_future = executor.submit(select_rows, "quiz_products", limit=limit, order="created_at.desc")
        questions_future = executor.submit(select_rows, "quiz_questions", limit=1000, order="created_at.desc")
        codes_future = executor.submit(select_rows, "quiz_access_codes", limit=1000, order="created_at.desc")
        sessions_future = executor.submit(select_rows, "quiz_sessions", limit=1000, order="created_at.desc")
        products = products_future.result()
        questions = _future_rows_or_empty(questions_future)
        codes = _future_rows_or_empty(codes_future)
        sessions = _future_rows_or_empty(sessions_future)
    if not show_archived:
        products = [product for product in products if str(product.get("status") or "active") != "archived"]
    for product in products:
        product_id = product.get("id")
        product_questions = [row for row in questions if row.get("quiz_product_id") == product_id]
        product["question_count"] = len(product_questions)
        product["question_summaries"] = [
            {
                "question_order": row.get("question_order"),
                "question_text": row.get("question_text"),
                "option_count": len(row.get("options_json") or []),
            }
            for row in sorted(product_questions, key=lambda item: int(item.get("question_order") or 0))
        ]
        profiles = product.get("result_profiles_json") or []
        product["xhs_promotion_package"] = _promotion_package_from_product(product)
        product["xhs_promotion_full_copy"] = _full_xhs_copy(product["xhs_promotion_package"], str(product.get("title") or ""))
        product["result_profile_count"] = len(profiles)
        product["result_profile_summaries"] = [
            {
                "name": profile.get("name"),
                "subtitle": profile.get("subtitle"),
                "tags": profile.get("tags") or [],
            }
            for profile in profiles
            if isinstance(profile, dict)
        ]
        product["dimension_count"] = len(product.get("dimensions_json") or [])
        product["access_code_count"] = sum(1 for row in codes if row.get("quiz_product_id") == product_id)
        product["session_count"] = sum(1 for row in sessions if row.get("quiz_product_id") == product_id)
        latest_code = next((row for row in codes if row.get("quiz_product_id") == product_id), None)
        latest_session = next((row for row in sessions if row.get("quiz_product_id") == product_id), None)
        product["latest_access_code"] = latest_code.get("access_code") if latest_code else ""
        product["latest_session_id"] = latest_session.get("id") if latest_session else ""
        product["quiz_url"] = f"{get_settings().app_base_url.rstrip('/')}/quiz/{product.get('slug')}"
    return products


def _future_rows_or_empty(future: Any) -> list[dict[str, Any]]:
    try:
        return future.result()
    except Exception:
        return []


def _promotion_package_from_product(product: dict[str, Any]) -> dict[str, Any]:
    direct = product.get("xhs_promotion_package_json")
    if isinstance(direct, dict) and direct:
        return _normalize_note_package(direct, str(product.get("title") or product.get("product_title") or "这套测试"))
    metadata = product.get("generation_metadata") if isinstance(product.get("generation_metadata"), dict) else {}
    for artifact in metadata.get("artifacts") or []:
        if not isinstance(artifact, dict) or artifact.get("stage") != "promotion":
            continue
        normalized = artifact.get("normalized_json") if isinstance(artifact.get("normalized_json"), dict) else {}
        package = normalized.get("xhs_promotion_package")
        if isinstance(package, dict) and package:
            return _normalize_note_package(package, str(product.get("title") or product.get("product_title") or "这套测试"))
    return _fallback_promotion_package(str(product.get("title") or product.get("product_title") or "这套测试"))


def _fallback_promotion_package(title: str) -> dict[str, Any]:
    return {
        "title": "原来我不是懒，是太容易被消耗了",
        "body_main": "最近才发现，我不是不想说话，也不是故意冷淡，只是很多时候真的需要一点时间把自己放回来。以前会因为这种状态有点内疚，现在反而觉得，能知道自己什么时候需要休息，也算是一种边界感。",
        "link_hint": "我把那个小测试放最后了，感兴趣可以自取。",
        "hashtags": ["情绪能量", "自我观察", "生活碎片", "性格观察"],
        "style": "情绪类笔记",
    }


def _full_xhs_copy(package: dict[str, Any], title: str) -> str:
    package = _normalize_note_package(package, title)
    hashtags = package.get("hashtags") or []
    hashtag_text = " ".join(f"#{str(tag).lstrip('#')}" for tag in hashtags if str(tag).strip())
    parts = [
        str(package.get("title") or title),
        str(package.get("body_main") or ""),
        str(package.get("link_hint") or ""),
        hashtag_text,
    ]
    return "\n\n".join(part for part in parts if part).strip()


def _normalize_note_package(package: dict[str, Any], fallback_title: str) -> dict[str, Any]:
    if package.get("title") or package.get("body_main") or package.get("link_hint"):
        return {
            "title": str(package.get("title") or fallback_title),
            "body_main": str(package.get("body_main") or ""),
            "link_hint": str(package.get("link_hint") or "我把那个小测试放最后了，感兴趣可以自取。"),
            "hashtags": package.get("hashtags") or [],
            "style": str(package.get("style") or "生活观察"),
        }
    titles = package.get("note_title_candidates") or []
    body_parts = [str(package.get("note_opening") or "").strip(), str(package.get("note_body") or "").strip()]
    return {
        "title": str(titles[0] if isinstance(titles, list) and titles else fallback_title),
        "body_main": "\n\n".join(part for part in body_parts if part),
        "link_hint": str(package.get("soft_product_hook") or "我把那个小测试放最后了，感兴趣可以自取。"),
        "hashtags": package.get("hashtags") or [],
        "style": "legacy",
    }


def archive_quiz_product(quiz_product_id: str) -> dict[str, Any]:
    rows = update_row("quiz_products", quiz_product_id, {"status": "archived"})
    return rows[0] if rows else {"id": quiz_product_id, "status": "archived"}


def restore_quiz_product(quiz_product_id: str) -> dict[str, Any]:
    rows = update_row("quiz_products", quiz_product_id, {"status": "active"})
    return rows[0] if rows else {"id": quiz_product_id, "status": "active"}


def soft_delete_quiz_product(quiz_product_id: str) -> dict[str, Any]:
    archived = archive_quiz_product(quiz_product_id)
    return {"soft_deleted": True, "quiz_product": archived}


def _find_active_code(quiz_product_id: str, access_code: str) -> dict[str, Any] | None:
    rows = select_rows(
        "quiz_access_codes",
        filters={"quiz_product_id": f"eq.{quiz_product_id}", "access_code": f"eq.{access_code.strip()}"},
        limit=1,
    )
    if not rows:
        return None
    code = rows[0]
    if not code.get("is_active", True):
        return None
    if int(code.get("used_count") or 0) >= int(code.get("max_uses") or 0):
        return None
    return code
