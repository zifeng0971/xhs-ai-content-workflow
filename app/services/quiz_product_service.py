from __future__ import annotations

import secrets
import string
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.config import get_settings
from app.db import insert_rows, select_rows, update_row
from app.services import local_quiz_store
from app.services.quiz_scoring import score_quiz


def get_quiz_by_slug(slug: str) -> dict[str, Any] | None:
    try:
        rows = select_rows("quiz_products", filters={"slug": f"eq.{slug}"}, limit=1)
        return rows[0] if rows else None
    except Exception:
        return local_quiz_store.get_product_by_slug(slug)


def get_quiz_questions(quiz_product_id: str) -> list[dict[str, Any]]:
    try:
        return select_rows("quiz_questions", filters={"quiz_product_id": f"eq.{quiz_product_id}"}, limit=50, order="question_order.asc")
    except Exception:
        return local_quiz_store.get_questions(quiz_product_id)


def create_access_code(quiz_product_id: str, max_uses: int = 9999) -> dict[str, Any]:
    alphabet = string.ascii_uppercase + string.digits
    code = "".join(secrets.choice(alphabet) for _ in range(8))
    row = {"quiz_product_id": quiz_product_id, "access_code": code, "max_uses": max_uses, "used_count": 0, "is_active": True}
    try:
        return insert_rows("quiz_access_codes", [row])[0]
    except Exception:
        return local_quiz_store.save_access_code({"id": "".join(secrets.choice(alphabet) for _ in range(12)), **row})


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


def build_delivery_message(quiz_product_id: str, access_code: str, *, base_url: str | None = None) -> str:
    try:
        quiz = select_rows("quiz_products", filters={"id": f"eq.{quiz_product_id}"}, limit=1)[0]
    except Exception:
        quiz = local_quiz_store.get_product_by_id(quiz_product_id)
        if not quiz:
            raise
    root_url = (base_url or get_settings().app_base_url).rstrip("/")
    quiz_url = f"{root_url}/quiz/{quiz['slug']}"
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
        try:
            products = products_future.result()
        except Exception:
            products = local_quiz_store.list_products()
        questions = _future_rows_or_empty(questions_future) or local_quiz_store.list_questions()
        codes = _future_rows_or_empty(codes_future) or local_quiz_store.list_access_codes()
        sessions = _future_rows_or_empty(sessions_future) or local_quiz_store.list_sessions()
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
        product["xhs_promotion_copy_variants"] = _xhs_copy_variants(product["xhs_promotion_package"], str(product.get("title") or ""))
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
    seed = _topic_note_seed(title)
    package = {
        "title": seed["title"],
        "body_main": seed["body_main"],
        "link_hint": "相关小入口放最后了，想顺手看看也可以。",
        "hashtags": seed["hashtags"],
        "style": seed["style"],
    }
    package["variants"] = _fallback_note_variants(title, package)
    return package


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


def _xhs_copy_variants(package: dict[str, Any], title: str) -> list[dict[str, str]]:
    normalized = _normalize_note_package(package, title)
    variants = normalized.get("variants") if isinstance(normalized.get("variants"), list) else []
    if len(variants) < 3:
        variants = _fallback_note_variants(title, normalized)
    rows: list[dict[str, str]] = []
    for index, item in enumerate(variants[:3]):
        if not isinstance(item, dict):
            continue
        note = _normalize_note_package(item, title)
        rows.append(
            {
                "label": str(item.get("label") or ["共鸣版", "讨论版", "生活版"][index]),
                "title": str(note.get("title") or title),
                "style": str(note.get("style") or normalized.get("style") or "生活观察"),
                "full_copy": _full_xhs_copy(note, title),
            }
        )
    return rows[:3]


def _normalize_note_package(package: dict[str, Any], fallback_title: str) -> dict[str, Any]:
    if package.get("title") or package.get("body_main") or package.get("link_hint"):
        if _is_generic_fallback_note(package) and fallback_title and fallback_title != "fallback":
            return _fallback_promotion_package(fallback_title)
        return {
            "title": str(package.get("title") or fallback_title),
            "body_main": str(package.get("body_main") or ""),
            "link_hint": str(package.get("link_hint") or "相关小入口放最后了，想顺手看看也可以。").replace("小测试", "小入口"),
            "hashtags": package.get("hashtags") or [],
            "style": str(package.get("style") or "生活观察"),
            "variants": package.get("variants") or package.get("note_variants") or [],
        }
    titles = package.get("note_title_candidates") or []
    body_parts = [str(package.get("note_opening") or "").strip(), str(package.get("note_body") or "").strip()]
    return {
        "title": str(titles[0] if isinstance(titles, list) and titles else fallback_title),
        "body_main": "\n\n".join(part for part in body_parts if part),
        "link_hint": str(package.get("soft_product_hook") or "相关小入口放最后了，想顺手看看也可以。").replace("小测试", "小入口"),
        "hashtags": package.get("hashtags") or [],
        "style": "legacy",
        "variants": package.get("variants") or package.get("note_variants") or [],
    }


def _is_generic_fallback_note(package: dict[str, Any]) -> bool:
    title = str(package.get("title") or "")
    body = str(package.get("body_main") or "")
    return title in {"原来我不是懒，是太容易被消耗了", "有些第一反应，真的会暴露最近的状态"} or "不是不想说话，也不是故意冷淡" in body


def _topic_note_seed(title: str) -> dict[str, Any]:
    topic = (title or "这套观察").strip()
    text = topic.lower()
    if any(term in topic for term in ["狗", "猫", "宠物", "铲屎"]):
        return {
            "title": f"做完「{topic}」后，我突然懂了它的小动作",
            "body_main": "以前总觉得宠物很多反应只是习惯，后来才发现，它们其实很会观察人的情绪。你回家那一秒的语气、坐下之后有没有摸手机、今天是不是比平时沉默，它可能都比你想象中更早发现。",
            "hashtags": ["宠物日常", "人宠关系", "生活碎片", "自我观察"],
            "style": "宠物日常笔记",
        }
    if any(term in topic for term in ["职场", "上班", "同事", "打工"]):
        return {
            "title": f"「{topic}」这件事，像把我的上班状态说穿了",
            "body_main": "最近和同事聊天才发现，大家表面都说没事，心里其实都有一套自己的职场生存模式。有人先把责任接住，有人先观察风向，有人看起来佛系，其实只是把边界藏得很深。",
            "hashtags": ["职场观察", "打工人", "情绪能量", "自我观察"],
            "style": "职场碎碎念",
        }
    if any(term in topic for term in ["恋爱", "亲密", "两性", "关系", "已读"]):
        return {
            "title": f"「{topic}」可能戳中的不是恋爱脑，是安全感",
            "body_main": "以前以为关系里的很多反应只是想太多，后来发现，真正让人反复复盘的往往不是一句话本身，而是那一刻有没有被认真接住。有人会追问，有人会沉默，有人会假装没事，其实都是在保护自己。",
            "hashtags": ["亲密关系", "安全感", "情绪观察", "生活碎片"],
            "style": "关系类笔记",
        }
    if any(term in topic for term in ["家庭", "原生", "父母"]):
        return {
            "title": f"「{topic}」让我意识到，有些反应真的很早就形成了",
            "body_main": "长大后才发现，自己面对冲突时会先解释、先退让，或者先把话咽回去，并不完全是性格问题。有些反应是在很多年前就学会的，只是后来一直被我们当成理所当然。",
            "hashtags": ["原生家庭", "关系模式", "自我观察", "情绪成长"],
            "style": "成长复盘笔记",
        }
    return {
        "title": f"做完「{topic}」后，我发现自己有个固定反应",
        "body_main": "最近才发现，很多看起来很小的选择，其实都藏着一个人的默认模式。你会先靠近、先观察、先解释，还是先把自己保护起来，往往比答案本身更说明问题。",
        "hashtags": ["自我观察", "情绪能量", "生活碎片", "性格观察"],
        "style": "生活观察笔记",
    }


def _fallback_note_variants(title: str, package: dict[str, Any]) -> list[dict[str, Any]]:
    hashtags = package.get("hashtags") or ["自我观察", "生活碎片"]
    style = str(package.get("style") or "生活观察")
    topic = title or "这套观察"
    seed = _topic_note_seed(topic)
    return [
        {
            "label": "共鸣版",
            "title": str(package.get("title") or seed["title"]),
            "body_main": str(package.get("body_main") or seed["body_main"]),
            "link_hint": str(package.get("link_hint") or "相关小入口放最后了，想顺手看看也可以。"),
            "hashtags": hashtags,
            "style": style,
        },
        {
            "label": "讨论版",
            "title": f"「{topic}」这件事，可能比想象中更戳人",
            "body_main": f"和朋友聊天时发现，大家对「{topic}」的反应差很多。有人觉得没必要上纲上线，有人却会在心里复盘很久。后来才明白，真正有讨论度的不是题目本身，而是它刚好照出了每个人在意的东西。",
            "link_hint": "我把那个小入口放最后，感兴趣可以自取。",
            "hashtags": hashtags,
            "style": style,
        },
        {
            "label": "生活版",
            "title": f"原来我面对「{topic}」时会先这样反应",
            "body_main": f"最近开始留意自己遇到类似「{topic}」的场景时，第一反应总是很固定：有时候先解释，有时候先沉默，有时候明明心里不舒服也会先把场面维持住。看见这个规律之后，反而没那么急着责怪自己了。",
            "link_hint": "最后留了个小入口，无聊的时候可以看看。",
            "hashtags": hashtags,
            "style": style,
        },
    ]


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
