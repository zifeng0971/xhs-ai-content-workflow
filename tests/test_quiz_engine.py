from __future__ import annotations

import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient

from app.config import Settings, normalize_deepseek_model_name
from app.main import app
from app.providers.deepseek import DeepSeekProvider, parse_json_content
from app.services.dashboard_service import _render_quiz_products
from app.services.dashboard_service import render_dashboard_html
from app.services.quiz_pages import render_quiz_result
from app.services import quiz_pages, quiz_product_generator, quiz_product_service
from app import db as app_db
from app.services import quiz_generation_runner
from app.services.quiz_agents.question_writer import QUESTION_WRITER_PROMPT
from app.services.quiz_agents.result_profile_writer import RESULT_PROFILE_WRITER_PROMPT
from app.services.quiz_agents.xhs_promotion_writer import XHS_PROMOTION_WRITER_PROMPT
from app.services.quiz_product_generator import _fallback_spec
from app.services.quiz_scoring import score_quiz
from app.models import DashboardQuizGenerationRequest, QuizProductSpec
from app.quiz_content_safety import INTERNAL_PLACEHOLDER_TERMS
from scripts import seed_demo_quiz
from scripts import seed_three_demo_quizzes
from scripts import dev_server


class FakeDeepSeekSettings:
    deepseek_api_key = "sk-test-secret"
    deepseek_base_url = "https://deepseek.test"
    deepseek_model_fast = "deepseek-fast"
    deepseek_request_timeout_seconds = 180
    deepseek_use_streaming = False
    deepseek_use_response_format = True

    def require_deepseek(self) -> None:
        return None


class FakeHTTPResponse:
    def __init__(self, status_code: int = 400, body: dict[str, object] | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._body = body
        self.text = text
        self.ok = status_code < 400

    def json(self) -> dict[str, object]:
        if self._body is None:
            raise ValueError("not json")
        return self._body


def _assert_no_internal_placeholder_terms(text: str) -> None:
    lowered = text.lower()
    leaked = [term for term in INTERNAL_PLACEHOLDER_TERMS if term.lower() in lowered]
    assert leaked == []


def test_quiz_product_insert_retries_without_generation_metadata_when_schema_lacks_column(monkeypatch) -> None:
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None, params=None):
        calls.append(json)
        if len(calls) == 1:
            return FakeHTTPResponse(
                400,
                {
                    "code": "PGRST204",
                    "details": None,
                    "hint": None,
                    "message": "Could not find the 'generation_metadata' column of 'quiz_products' in the schema cache",
                },
            )
        return FakeHTTPResponse(200, [{"id": "quiz-1", "slug": "demo"}])

    monkeypatch.setattr(app_db.requests, "post", fake_post)
    monkeypatch.setattr(app_db, "_headers", lambda prefer=None: {})
    monkeypatch.setattr(app_db, "_rest_url", lambda table: f"https://supabase.test/{table}")

    rows = app_db.insert_rows("quiz_products", [{"slug": "demo", "title": "Demo", "generation_metadata": {"stage": "preview"}}])

    assert rows == [{"id": "quiz-1", "slug": "demo"}]
    assert calls[0][0]["generation_metadata"] == {"stage": "preview"}
    assert "generation_metadata" not in calls[1][0]


def test_supabase_select_retries_transient_timeout(monkeypatch) -> None:
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append({"url": url, "timeout": timeout, "params": params})
        if len(calls) == 1:
            raise requests.Timeout("read timeout")
        return FakeHTTPResponse(200, [{"id": "row-1"}])

    monkeypatch.setattr(app_db.requests, "get", fake_get)
    monkeypatch.setattr(app_db, "_headers", lambda prefer=None: {})
    monkeypatch.setattr(app_db, "_rest_url", lambda table: f"https://supabase.test/{table}")
    monkeypatch.setattr(app_db, "_request_timeout_seconds", lambda: 20.0)
    monkeypatch.setattr(app_db, "_request_retry_count", lambda: 1)

    rows = app_db.select_rows("quiz_sessions", filters={"id": "eq.session-1"}, limit=1)

    assert rows == [{"id": "row-1"}]
    assert len(calls) == 2
    assert calls[0]["timeout"] == 20.0
    assert calls[1]["params"]["id"] == "eq.session-1"


def test_supabase_idempotent_insert_retries_transient_connection_reset(monkeypatch) -> None:
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None, params=None):
        calls.append({"headers": headers, "json": json, "params": params, "timeout": timeout})
        if len(calls) == 1:
            raise requests.ConnectionError("connection reset by peer")
        return FakeHTTPResponse(200, [{"id": "quiz-1", "slug": "demo"}])

    monkeypatch.setattr(app_db.requests, "post", fake_post)
    monkeypatch.setattr(app_db, "_headers", lambda prefer=None: {"Prefer": prefer} if prefer else {})
    monkeypatch.setattr(app_db, "_rest_url", lambda table: f"https://supabase.test/{table}")
    monkeypatch.setattr(app_db, "_request_timeout_seconds", lambda: 20.0)

    rows = app_db.insert_rows(
        "quiz_products",
        [{"id": "quiz-1", "slug": "demo", "title": "Demo"}],
        retry_count=1,
        idempotent=True,
    )

    assert rows == [{"id": "quiz-1", "slug": "demo"}]
    assert len(calls) == 2
    assert calls[0]["params"] == {"on_conflict": "id"}
    assert calls[0]["headers"]["Prefer"] == "resolution=merge-duplicates,return=representation"


def test_supabase_idempotent_insert_requires_ids() -> None:
    with pytest.raises(app_db.DatabaseError, match="requires every row to include id"):
        app_db.insert_rows("quiz_products", [{"slug": "demo"}], idempotent=True)


def test_supabase_timeout_error_is_clear(monkeypatch) -> None:
    def fake_get(url, headers=None, params=None, timeout=None):
        raise requests.Timeout("HTTPSConnectionPool read timed out")

    monkeypatch.setattr(app_db.requests, "get", fake_get)
    monkeypatch.setattr(app_db, "_headers", lambda prefer=None: {})
    monkeypatch.setattr(app_db, "_rest_url", lambda table: f"https://supabase.test/{table}")
    monkeypatch.setattr(app_db, "_request_timeout_seconds", lambda: 20.0)
    monkeypatch.setattr(app_db, "_request_retry_count", lambda: 1)

    with pytest.raises(app_db.DatabaseError) as exc_info:
        app_db.select_rows("quiz_sessions", filters={"id": "eq.session-1"}, limit=1)

    message = str(exc_info.value)
    assert "Supabase select quiz_sessions timed out after 20.0s" in message
    assert "2 attempts" in message
    assert "HTTPSConnectionPool read timed out" in message


def test_deepseek_http_400_error_includes_body_without_api_key(monkeypatch) -> None:
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        return FakeHTTPResponse(400, {"error": {"message": "bad model"}})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=FakeDeepSeekSettings(), model="v4pro")

    with pytest.raises(RuntimeError) as exc_info:
        provider.generate_json("system", "user", max_tokens=None)

    message = str(exc_info.value)
    assert "DeepSeek HTTP error: 400" in message
    assert '"message":"bad model"' in message
    assert "model=deepseek-v4-pro" in message
    assert "base_url=https://deepseek.test" in message
    assert "endpoint_path=/chat/completions" in message
    assert "requested_max_tokens=None" in message
    assert "max_tokens_in_payload=false" in message
    assert "prompt_chars=10" in message
    assert "payload_keys=['model', 'temperature', 'messages', 'response_format', 'thinking']" in message
    assert "response_format=true" in message
    assert "sk-test-secret" not in message
    assert "Authorization" not in message
    assert "max_tokens" not in captured["payload"]
    assert captured["payload"]["model"] == "deepseek-v4-pro"


def test_deepseek_request_debug_summary_contains_payload_info(monkeypatch, capsys) -> None:
    def fake_post(url, headers=None, json=None, timeout=None):
        return FakeHTTPResponse(400, {"error": "bad request"})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=FakeDeepSeekSettings(), model="v4pro")

    with pytest.raises(RuntimeError):
        provider.generate_json("system", "user", max_tokens=123)

    output = capsys.readouterr().out
    assert "[LLM][deepseek][request]" in output
    assert "model=deepseek-v4-pro" in output
    assert "base_url=https://deepseek.test" in output
    assert "requested_max_tokens=123" in output
    assert "max_tokens=123" in output
    assert "timeout_seconds=180" in output
    assert "max_tokens_in_payload=true" in output
    assert "messages_count=2" in output
    assert "prompt_chars=10" in output
    assert "response_format=true" in output
    assert "sk-test-secret" not in output


def test_deepseek_omits_response_format_when_disabled(monkeypatch) -> None:
    captured = {}
    settings = SimpleNamespace(
        deepseek_api_key="sk-test-secret",
        deepseek_base_url="https://deepseek.test",
        deepseek_model_fast="deepseek-fast",
        deepseek_request_timeout_seconds=180,
        deepseek_use_streaming=False,
        deepseek_use_response_format=False,
        require_deepseek=lambda: None,
    )

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        captured["timeout"] = timeout
        return FakeHTTPResponse(400, {"error": "bad request"})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=settings, model="deepseek-v4-pro")

    with pytest.raises(RuntimeError) as exc_info:
        provider.generate_json("system", "user")

    assert "response_format_in_payload=false" in str(exc_info.value)
    assert "response_format" not in captured["payload"]
    assert captured["timeout"] == 180


def test_deepseek_includes_response_format_when_enabled(monkeypatch) -> None:
    captured = {}
    settings = SimpleNamespace(
        deepseek_api_key="sk-test-secret",
        deepseek_base_url="https://deepseek.test",
        deepseek_model_fast="deepseek-fast",
        deepseek_request_timeout_seconds=240,
        deepseek_use_streaming=False,
        deepseek_use_response_format=True,
        require_deepseek=lambda: None,
    )

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        captured["timeout"] = timeout
        return FakeHTTPResponse(400, {"error": "bad request"})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=settings, model="deepseek-v4-pro")

    with pytest.raises(RuntimeError):
        provider.generate_json("system", "user")

    assert captured["payload"]["response_format"] == {"type": "json_object"}
    assert captured["timeout"] == 240


def test_deepseek_payload_includes_thinking_and_reasoning(monkeypatch) -> None:
    captured = {}
    settings = SimpleNamespace(
        deepseek_api_key="sk-test-secret",
        deepseek_base_url="https://deepseek.test",
        deepseek_model_fast="deepseek-fast",
        deepseek_request_timeout_seconds=180,
        deepseek_use_streaming=False,
        deepseek_use_response_format=False,
        deepseek_thinking_enabled=True,
        deepseek_reasoning_effort="max",
        require_deepseek=lambda: None,
    )

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        return FakeHTTPResponse(400, {"error": "bad request"})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=settings, model="deepseek-v4-pro")

    with pytest.raises(RuntimeError):
        provider.generate_json("system", "user")

    assert captured["payload"]["thinking"] == {"type": "enabled"}
    assert captured["payload"]["reasoning_effort"] == "max"


def test_deepseek_payload_omits_thinking_when_disabled(monkeypatch) -> None:
    captured = {}
    settings = SimpleNamespace(
        deepseek_api_key="sk-test-secret",
        deepseek_base_url="https://deepseek.test",
        deepseek_model_fast="deepseek-fast",
        deepseek_request_timeout_seconds=180,
        deepseek_use_streaming=False,
        deepseek_use_response_format=False,
        deepseek_thinking_enabled=False,
        deepseek_reasoning_effort="",
        require_deepseek=lambda: None,
    )

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        return FakeHTTPResponse(400, {"error": "bad request"})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=settings, model="deepseek-v4-pro")

    with pytest.raises(RuntimeError):
        provider.generate_json("system", "user")

    assert "thinking" not in captured["payload"]
    assert "reasoning_effort" not in captured["payload"]


def test_deepseek_premature_response_error_contains_debug_advice(monkeypatch) -> None:
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        captured["payload"] = json
        captured["stream_arg"] = stream
        raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=FakeDeepSeekSettings(), model="deepseek-v4-pro")

    with pytest.raises(RuntimeError) as exc_info:
        provider.generate_json("system", "user")

    message = str(exc_info.value)
    assert "DeepSeek response ended prematurely" in message
    assert "Response ended prematurely" in message
    assert "streaming retry failed" not in message
    assert "streaming_enabled=false" in message
    assert "response_format_in_payload=true" in message
    assert "max_tokens_in_payload=false" in message
    assert "stage=" in message
    assert "agent=" in message
    assert "batch_index=None" in message
    assert "retry_count=2" in message
    assert "--only" in message
    assert "DEEPSEEK_USE_RESPONSE_FORMAT=false" in message
    assert "QUIZ_GENERATION_MAX_TOKENS" in message
    assert "DEEPSEEK_REQUEST_TIMEOUT_SECONDS" in message
    assert "stream" not in captured["payload"]
    assert captured["stream_arg"] is False


def test_deepseek_streaming_false_does_not_use_streaming_parser(monkeypatch) -> None:
    class ParserShouldNotRunResponse:
        ok = True
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"total_tokens": 9}}

        def iter_lines(self, decode_unicode=False):
            raise AssertionError("streaming parser should not run")

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        captured["payload"] = json
        captured["stream_arg"] = stream
        return ParserShouldNotRunResponse()

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=FakeDeepSeekSettings(), model="deepseek-v4-pro")

    assert provider.generate_json("system", "user") == {"ok": True}
    assert "stream" not in captured["payload"]
    assert captured["stream_arg"] is False
    assert provider.last_usage == {"total_tokens": 9}


def test_deepseek_streaming_true_uses_streaming_parser(monkeypatch) -> None:
    calls = []
    settings = SimpleNamespace(
        deepseek_api_key="sk-test-secret",
        deepseek_base_url="https://deepseek.test",
        deepseek_model_fast="deepseek-fast",
        deepseek_request_timeout_seconds=180,
        deepseek_use_streaming=True,
        deepseek_use_response_format=True,
        require_deepseek=lambda: None,
    )

    class FakeStreamResponse:
        ok = True
        status_code = 200
        text = ""

        def iter_lines(self, decode_unicode=False):
            lines = [
                'data: {"choices":[{"delta":{"content":"{\\"ok\\":"}}]}',
                'data: {"choices":[{"delta":{"content":"true}"}}],"usage":{"total_tokens":12}}',
                "data: [DONE]",
            ]
            return lines

    def fake_post(url, headers=None, json=None, timeout=None, stream=False):
        calls.append({"payload": json, "stream": stream})
        assert stream is True
        return FakeStreamResponse()

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=settings, model="deepseek-v4-pro")

    result = provider.generate_json("system", "user")

    assert result == {"ok": True}
    assert len(calls) == 1
    assert calls[0]["stream"] is True
    assert calls[0]["payload"]["stream"] is True
    assert provider.last_usage == {"total_tokens": 12}


def test_json_extraction_supports_json_fences() -> None:
    assert parse_json_content('```json\n{"ok": true}\n```') == {"ok": True}
    assert parse_json_content('说明\n{"ok": true}\n结束') == {"ok": True}


def test_deepseek_model_aliases_are_normalized() -> None:
    assert normalize_deepseek_model_name("v4pro") == "deepseek-v4-pro"
    assert normalize_deepseek_model_name("v4-pro") == "deepseek-v4-pro"
    assert normalize_deepseek_model_name("deepseek-v4pro") == "deepseek-v4-pro"
    assert normalize_deepseek_model_name("v4flash") == "deepseek-v4-flash"
    assert normalize_deepseek_model_name("v4-flash") == "deepseek-v4-flash"
    assert normalize_deepseek_model_name("deepseek-v4flash") == "deepseek-v4-flash"
    assert normalize_deepseek_model_name("deepseek-v4-pro") == "deepseek-v4-pro"
    assert normalize_deepseek_model_name("deepseek-v4-flash") == "deepseek-v4-flash"


def test_deepseek_provider_payload_uses_normalized_flash_model(monkeypatch) -> None:
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = json
        return FakeHTTPResponse(400, {"error": "bad request"})

    monkeypatch.setattr("app.providers.deepseek.requests.post", fake_post)
    provider = DeepSeekProvider(settings=FakeDeepSeekSettings(), model="v4flash")

    with pytest.raises(RuntimeError):
        provider.generate_json("system", "user")

    assert provider.model == "deepseek-v4-flash"
    assert captured["payload"]["model"] == "deepseek-v4-flash"


def test_quiz_scoring_selects_nearest_profile() -> None:
    dimensions = ["表达欲", "安全感", "行动力", "关系敏感", "松弛感"]
    questions = [
        {
            "question_order": 1,
            "options_json": [
                {"label": "A", "scores": {"表达欲": 2, "行动力": 2}},
                {"label": "B", "scores": {"安全感": 2, "松弛感": 2}},
            ],
        },
        {
            "question_order": 2,
            "options_json": [
                {"label": "A", "scores": {"表达欲": 2, "行动力": 1}},
                {"label": "B", "scores": {"关系敏感": 2, "安全感": 1}},
            ],
        },
    ]
    profiles = [
        {"key": "active", "name": "行动型", "dimension_vector": {"表达欲": 100, "行动力": 100}},
        {"key": "safe", "name": "稳定型", "dimension_vector": {"安全感": 100, "松弛感": 100}},
    ]

    result = score_quiz(dimensions, questions, [{"question_order": 1, "label": "A"}, {"question_order": 2, "label": "A"}], profiles)

    assert result["result_profile_key"] == "active"
    assert result["result_payload"]["result_profile"]["name"] == "行动型"
    assert result["result_payload"]["matched_profile"]["name"] == "行动型"
    assert "similarity_score" in result["result_payload"]
    assert "second_best_profile" in result["result_payload"]
    assert "match_confidence" in result["result_payload"]
    assert set(result["dimension_scores"]) == set(dimensions)


def test_fallback_quiz_product_spec_has_polished_shape() -> None:
    spec = _fallback_spec({"keyword": "恋爱人格"})

    assert 15 <= len(spec.questions) <= 20
    assert len(spec.dimensions) == 6
    assert 6 <= len(spec.result_profiles) <= 10
    assert "测测" not in spec.title
    for question in spec.questions:
        assert spec.title not in question.question_text
        assert 3 <= len(question.options) <= 5
        assert all(2 <= len(option.scores) <= 3 for option in question.options)
    for profile in spec.result_profiles:
        assert profile.key
        assert profile.name
        assert profile.subtitle
        assert profile.result_card_title
        assert profile.one_liner
        assert profile.summary
        assert len(profile.detailed_description) >= 350
        assert len(profile.dimension_analysis) == len(spec.dimensions)
        assert set(profile.dimension_analysis) == set(spec.dimensions)
        assert len(profile.why_you_match) >= 3
        assert len(profile.strengths) >= 3
        assert len(profile.blind_spots) >= 2
        assert len(profile.advice) >= 100
        assert profile.share_text
        assert profile.xhs_share_caption
    assert spec.xhs_promotion_package.title
    assert spec.xhs_promotion_package.body_main
    assert spec.xhs_promotion_package.link_hint
    assert "快来测测" not in spec.xhs_promotion_package.body_main
    assert "巨准" not in spec.xhs_promotion_package.body_main


def test_quiz_product_spec_rejects_internal_placeholder_result_copy() -> None:
    payload = _fallback_spec({"keyword": "恋爱人格"}).model_dump()
    payload["result_profiles"][0]["advice"] = "这个结果用于预览，正式发布前还需优化，待精修后再给用户看。现在先不要公开展示给真实用户。"

    with pytest.raises(ValueError, match="internal placeholder copy"):
        QuizProductSpec.model_validate(payload)


def test_question_ux_guardrail_repairs_pet_perspective_mismatch() -> None:
    spec = _fallback_spec({"keyword": "狗狗日记", "quiz_domain": "pet"})
    spec.questions[0].question_text = "今天早上我醒来，你做的第一件事是——"

    issues = quiz_product_generator._apply_question_ux_guardrails(spec)

    assert issues
    assert "pet perspective mismatch" in issues[0]
    assert "狗狗刚醒来" in spec.questions[0].question_text or "宠物刚醒来" in spec.questions[0].question_text
    assert "我醒来" not in spec.questions[0].question_text
    assert spec.questions[0].metadata["question_ux_repaired"] is True


def test_result_page_smoke_renders_polished_sections() -> None:
    spec = _fallback_spec({"keyword": "恋爱人格"})
    profile = spec.result_profiles[0].model_dump()
    scores = {dimension: 70 for dimension in spec.dimensions}

    html = render_quiz_result(
        {
            "quiz": {"title": spec.title},
            "session": {"id": "session-1"},
            "result": {
                "user_dimension_scores": scores,
                "matched_profile": profile,
                "similarity_score": 0.96,
                "second_best_profile": spec.result_profiles[1].model_dump(),
                "match_confidence": "medium",
            },
        }
    )

    assert "结果解读" in html
    assert "维度解读" in html
    assert "你的核心模式" in html
    assert "结果稳定度" in html
    assert "分享文案" not in html
    assert "medium" not in html
    assert "你的得分" in html
    assert "匹配画像" in html
    assert "RESULT CARD" in html
    _assert_no_internal_placeholder_terms(html)


def test_result_page_sanitizes_internal_placeholder_copy() -> None:
    spec = _fallback_spec({"keyword": "恋爱人格"})
    profile = spec.result_profiles[0].model_dump()
    profile["summary"] = "预览版画像：正式发布前还需优化。"
    profile["advice"] = "先用于预览，待精修后再给用户看。"
    profile["share_text"] = "我的 preview fallback 结果。"
    profile["xhs_share_caption"] = "TODO：占位文案，待补充。"
    profile["blind_spots"] = ["细节文案待精修", "正式发布前需要复核"]

    html = render_quiz_result(
        {
            "quiz": {"title": spec.title},
            "session": {"id": "session-1"},
            "result": {
                "user_dimension_scores": {dimension: 70 for dimension in spec.dimensions},
                "matched_profile": profile,
                "similarity_score": 0.96,
                "second_best_profile": spec.result_profiles[1].model_dump(),
                "match_confidence": "medium",
            },
        }
    )

    _assert_no_internal_placeholder_terms(html)
    assert "你的核心模式" in html
    assert "结果稳定度" in html
    assert "分享文案" not in html


def test_result_page_replaces_repeated_dimension_analysis_with_specific_copy() -> None:
    spec = _fallback_spec({"keyword": "原生家庭"})
    profile = spec.result_profiles[0].model_dump()
    repeated = "你的回避模式倾向很高，攻击模式很低，过度负责模式中等，自我觉察能力中等。"
    profile["dimension_analysis"] = {dimension: repeated for dimension in spec.dimensions}
    scores = {dimension: index * 20 for index, dimension in enumerate(spec.dimensions)}

    html = render_quiz_result(
        {
            "quiz": {"title": spec.title},
            "session": {"id": "session-1"},
            "result": {
                "user_dimension_scores": scores,
                "matched_profile": profile,
                "similarity_score": 0.88,
                "second_best_profile": spec.result_profiles[1].model_dump(),
                "match_confidence": "exploratory",
            },
        }
    )

    assert html.count(repeated) == 0
    assert "这个维度很突出" in html
    assert "这个维度处在中间区间" in html
    assert "这个维度相对不明显" in html
    assert "exploratory" not in html
    assert "分享文案" not in html


def test_quiz_take_page_contains_auto_advance_logic() -> None:
    spec = _fallback_spec({"keyword": "恋爱人格"})
    questions = [
        {"question_order": index + 1, "question_text": question.question_text, "options_json": [option.model_dump() for option in question.options]}
        for index, question in enumerate(spec.questions)
    ]

    html = quiz_pages.render_quiz_take({"title": spec.title, "subtitle": spec.subtitle, "slug": "demo"}, questions, "session-1")

    assert "setTimeout(() => nextQuestion(true)" in html
    assert "正在计算你的结果" in html
    assert "计算结果超时" in html
    assert "网络连接不稳定" in html
    assert "finally" in html
    assert "prevQuestion()" in html


def test_quiz_landing_copy_avoids_countdown_claims() -> None:
    spec = _fallback_spec({"keyword": "原生家庭"})
    html = quiz_pages.render_quiz_landing({"title": spec.title, "subtitle": spec.subtitle, "slug": "demo"})

    assert "多少道题测出" not in html
    assert "几分钟" not in html
    assert "18 道题" not in html


def test_quiz_landing_page_uses_centered_h5_layout() -> None:
    spec = _fallback_spec({"keyword": "原生家庭"})
    html = quiz_pages.render_quiz_landing({"title": spec.title, "subtitle": spec.subtitle, "slug": "demo"})

    assert "min-height: 100vh" in html
    assert "justify-content: center" in html
    assert "align-items: center" in html
    assert "max-width: 420px" in html
    assert "text-align: center" in html


def test_dashboard_page_smoke_renders_modern_sections(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.dashboard_service.get_dashboard_summary",
        lambda *args, **kwargs: {
            "counts": {"raw_hotspots": 1, "hotspots": 2, "content_packages": 0, "metrics": 0, "strategy_memory": 0},
            "latest_raw_hotspots": [],
            "latest_hotspots": [],
            "top_hotspots": [],
            "latest_content": [],
            "latest_metrics": [],
            "latest_strategy_memory": [],
            "ready_publish_packages": [],
            "quiz_products": [],
            "generation_jobs": [],
            "active_jobs_count": 0,
            "next_topics_count": 0,
            "next_topics": [],
        },
    )
    html = render_dashboard_html(provider="mediacrawler_xhs")

    assert "AI Content Workflow" in html
    assert "summary-grid" in html
    assert "Overview" in html
    assert "Quiz Products" in html
    assert "Generate interactive quiz products from trending topics with an AI workflow." in html
    assert "Hotspots" in html
    assert "Generate a Quiz Product" in html
    assert "Generate Next Quiz" in html
    assert "name=\"title\"" not in html
    assert "name=\"keyword\"" not in html
    assert "Generation Jobs" in html
    assert "Recent Sessions" in html
    assert "Debug Metadata" in html
    assert "Access Codes" in html
    assert "Sessions" in html
    assert "Liquid Glass" not in html
    assert "sidebar" in html
    assert "hero" in html
    assert "generation-toolbar" in html
    assert "manualQuizPayload" in html
    assert "name=\"manualGenerationMode\"" in html
    assert "value=\"preview\" checked" in html
    assert "value=\"final\"" in html
    assert "generation_mode: generationMode" in html
    assert "Cancel" in html
    assert "Select a hotspot and generate an interactive quiz using the AI workflow." in html
    assert "selecting a hotspot and generating quiz content" in html
    assert "Refreshing Quiz Products" in html
    assert "/dashboard?generated=" in html
    assert "#quiz-products" in html
    assert "source_mode: 'hotspot'" in html
    assert "Local operator" not in html
    assert "process_id" not in html
    assert "started_at" not in html


def test_dashboard_ui_defaults_are_compact_and_collapsed(monkeypatch) -> None:
    products = [
        {
            "id": f"quiz-{index}",
            "title": f"很长很长的测试标题 {index} 需要在卡片里两行截断而不是撑破布局",
            "status": "active",
            "slug": f"quiz-{index}",
            "question_count": 15,
            "result_profile_count": 6,
            "dimension_count": 6,
            "access_code_count": 1,
            "session_count": index,
            "generation_metadata": {"model": "deepseek-v4-flash"},
            "latest_session_id": f"session-{index}",
        }
        for index in range(8)
    ]
    jobs = [
        {
            "job_id": f"job-{index}",
            "status": "success",
            "generation_mode": "preview",
            "actual_model": "deepseek-v4-flash",
            "current_stage": "success",
            "elapsed_seconds": index,
            "timeout_seconds": 300,
            "logs": [f"log-{line}" for line in range(12)],
            "artifacts": [],
        }
        for index in range(5)
    ]
    raw_items = [
        {"provider": "mediacrawler_xhs", "raw_title": f"raw-{index}", "generated": "no", "raw_payload_preview": "payload"}
        for index in range(7)
    ]
    monkeypatch.setattr(
        "app.services.dashboard_service.get_dashboard_summary",
        lambda *args, **kwargs: {
            "counts": {"raw_hotspots": 7, "hotspots": 2, "content_packages": 0, "metrics": 0, "strategy_memory": 0},
            "latest_raw_hotspots": raw_items,
            "latest_hotspots": [],
            "top_hotspots": [],
            "latest_content": [],
            "latest_metrics": [],
            "latest_strategy_memory": [],
            "ready_publish_packages": [],
            "quiz_products": products,
            "generation_jobs": jobs,
            "active_jobs_count": 0,
            "next_topics_count": 0,
            "next_topics": [],
        },
    )

    html = render_dashboard_html(provider="mediacrawler_xhs")

    assert "gap: 16px" in html
    assert "overflow: hidden" in html
    assert "word-break: break-word" in html
    assert "text-overflow: ellipsis" in html
    assert "details class='collapsible-section' id='raw-hotspots'><summary>Raw Hotspots</summary>" in html
    assert "details class='collapsible-section' id='recent-sessions'><summary>Recent Sessions</summary>" in html
    assert "details class='collapsible-section' id='debug-metadata'><summary>Debug Metadata</summary>" in html
    assert "Show full logs" in html
    assert "Show more jobs" not in html
    assert "Show more products (4)" in html
    assert "Generated results" in html
    assert "Collapse all" not in html
    assert "Generate from Hotspot" not in html
    assert "generateQuizFromHottestHotspot" in html
    assert "XHS notes" in html
    assert "xhs-variant-card" in html
    assert "Copy 共鸣版" in html
    assert "Copy 讨论版" in html
    assert "Copy 生活版" in html
    assert "Copy XHS note" in html
    assert "Details" in html
    assert "Debug JSON" in html
    assert "More" in html
    assert "quiz-6" in html
    assert "raw-5" not in html


def test_dashboard_shows_data_source_status_instead_of_silent_empty(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.dashboard_service.get_dashboard_summary",
        lambda *args, **kwargs: {
            "counts": {"raw_hotspots": 0, "hotspots": 0, "content_packages": 0, "metrics": 0, "strategy_memory": 0},
            "latest_raw_hotspots": [],
            "latest_hotspots": [],
            "top_hotspots": [],
            "latest_content": [],
            "latest_metrics": [],
            "latest_strategy_memory": [],
            "ready_publish_packages": [],
            "quiz_products": [],
            "generation_jobs": [],
            "active_jobs_count": 0,
            "next_topics_count": 0,
            "next_topics": [],
            "data_source_status": {
                "ok": False,
                "issues": [{"source": "quiz_products", "message": "Supabase select quiz_products timed out"}],
                "core_counts": {"raw_hotspots": 0, "hotspots": 0, "quiz_products": 0},
            },
        },
    )

    html = render_dashboard_html()

    assert "Data source needs attention" in html
    assert "Supabase select quiz_products timed out" in html
    assert "No optional rows in this table yet." in html
    assert "No data yet." not in html


def test_dashboard_generation_start_endpoint_smoke(monkeypatch) -> None:
    def fake_start(payload, *, base_url):
        return {"ok": True, "job_id": "job-1", "status": "running", "base_url": base_url, "payload": payload}

    monkeypatch.setattr("app.main.start_quiz_generation_job", fake_start)
    response = TestClient(app).post(
        "/dashboard/api/quiz-generation/start",
        json={
            "title": "如果狗狗会写日记，它会怎么描述你",
            "keyword": "宠物 狗狗 拟人",
            "quiz_domain": "pet",
            "use_llm": True,
            "force_regenerate": True,
            "local_hotspot": True,
            "allow_fallback": False,
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["job_id"] == "job-1"
    assert data["status"] == "running"
    assert data["payload"]["local_hotspot"] is True
    assert data["payload"]["generation_mode"] == "preview"


def test_dashboard_generation_request_defaults_to_preview() -> None:
    payload = DashboardQuizGenerationRequest(title="狗狗日记")

    assert payload.generation_mode == "preview"
    assert payload.source_mode == "manual"


def test_dashboard_generation_request_allows_hotspot_without_title() -> None:
    payload = DashboardQuizGenerationRequest(source_mode="hotspot")

    assert payload.title == ""
    assert payload.source_mode == "hotspot"


def test_dashboard_generation_status_endpoint_smoke(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.main.get_quiz_generation_job",
        lambda job_id: {
            "job_id": job_id,
            "status": "success",
            "progress_stage": "final",
            "started_at": "2026-05-24T00:00:00+00:00",
            "finished_at": "2026-05-24T00:01:00+00:00",
            "result": {"quiz_url": "http://testserver/quiz/pet"},
            "error_message": "",
            "logs": ["final"],
        },
    )

    response = TestClient(app).get("/dashboard/api/quiz-generation/job-1")

    assert response.status_code == 200
    data = response.json()
    assert data["job_id"] == "job-1"
    assert data["status"] == "success"
    assert data["result"]["quiz_url"].endswith("/quiz/pet")


def test_generation_start_creates_queued_job_immediately(monkeypatch) -> None:
    class DummyThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            return None

    monkeypatch.setattr(quiz_generation_runner.threading, "Thread", DummyThread)
    quiz_generation_runner.JOBS.clear()

    started = quiz_generation_runner.start_quiz_generation_job({"title": "狗狗日记"}, base_url="http://demo.local")
    job = quiz_generation_runner.get_quiz_generation_job(started["job_id"])

    assert started["status"] == "queued"
    assert job["status"] == "queued"
    assert job["current_stage"] == "queued"
    assert "No job yet" not in quiz_generation_runner.get_quiz_generation_job(started["job_id"])["logs"]


def test_job_status_response_includes_preview_runtime_fields(monkeypatch) -> None:
    class DummyThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            return None

    monkeypatch.setattr(quiz_generation_runner.threading, "Thread", DummyThread)
    monkeypatch.setattr(quiz_generation_runner, "get_settings", lambda: Settings(_env_file=None))
    quiz_generation_runner.JOBS.clear()

    started = quiz_generation_runner.start_quiz_generation_job({"title": "狗狗日记", "generation_mode": "preview"}, base_url="http://demo.local")
    job = quiz_generation_runner.get_quiz_generation_job(started["job_id"])

    assert job["generation_mode"] == "preview"
    assert job["actual_model"] == "deepseek-v4-flash"
    assert "elapsed_seconds" in job
    assert job["timeout_seconds"] == 300
    assert job["degraded"] is False
    assert job["current_stage"] == "queued"
    assert "error_message" in job


def test_failed_job_exposes_stage_and_error(monkeypatch) -> None:
    quiz_generation_runner.JOBS.clear()

    def fail_generation(**kwargs):
        kwargs["progress_callback"]("questions")
        raise RuntimeError("llm down")

    monkeypatch.setattr(quiz_generation_runner, "run_quiz_generation_from_dashboard", fail_generation)
    quiz_generation_runner.JOBS["job-fail"] = {
        "job_id": "job-fail",
        "status": "queued",
        "progress_stage": "queued",
        "current_stage": "queued",
        "created_at": "2026-05-24T00:00:00+00:00",
        "started_at": "2026-05-24T00:00:00+00:00",
        "finished_at": None,
        "result": None,
        "error_message": "",
        "logs": ["queued"],
    }

    quiz_generation_runner._run_job("job-fail", {"title": "狗狗日记"}, "http://demo.local")
    job = quiz_generation_runner.get_quiz_generation_job("job-fail")

    assert job["status"] == "failed"
    assert job["current_stage"] == "questions"
    assert "llm down" in job["error_message"]


def test_job_timeout_marks_job_timeout() -> None:
    quiz_generation_runner.JOBS.clear()
    quiz_generation_runner.JOBS["job-timeout"] = {
        "job_id": "job-timeout",
        "status": "running",
        "progress_stage": "result_profiles",
        "current_stage": "result_profiles",
        "created_at": "2026-05-24T00:00:00+00:00",
        "started_at": "2026-05-24T00:00:00+00:00",
        "finished_at": None,
        "timeout_seconds": 1,
        "result": None,
        "error_message": "",
        "logs": ["queued"],
    }

    job = quiz_generation_runner.get_quiz_generation_job("job-timeout")

    assert job["status"] == "timeout"
    assert "timeout" in job["error_message"]


def test_cancel_endpoint_marks_job_cancelled() -> None:
    quiz_generation_runner.JOBS.clear()
    quiz_generation_runner.JOBS["job-cancel"] = {
        "job_id": "job-cancel",
        "status": "running",
        "progress_stage": "result_profiles",
        "current_stage": "result_profiles",
        "created_at": "2026-05-24T00:00:00+00:00",
        "started_at": "2026-05-24T00:00:00+00:00",
        "finished_at": None,
        "result": None,
        "error_message": "",
        "logs": ["queued"],
    }

    response = TestClient(app).post("/dashboard/api/quiz-generation/job-cancel/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_cancel_stops_subsequent_stages(monkeypatch) -> None:
    quiz_generation_runner.JOBS.clear()
    stages = []

    def cancelled_generation(**kwargs):
        progress = kwargs["progress_callback"]
        progress("questions")
        quiz_generation_runner.cancel_quiz_generation_job("job-stop")
        stages.append("before-next-stage")
        progress("result_profiles")
        stages.append("after-next-stage")

    monkeypatch.setattr(quiz_generation_runner, "run_quiz_generation_from_dashboard", cancelled_generation)
    quiz_generation_runner.JOBS["job-stop"] = {
        "job_id": "job-stop",
        "status": "queued",
        "progress_stage": "queued",
        "current_stage": "queued",
        "created_at": "2026-05-24T00:00:00+00:00",
        "started_at": "2026-05-24T00:00:00+00:00",
        "finished_at": None,
        "timeout_seconds": 300,
        "result": None,
        "error_message": "",
        "logs": ["queued"],
    }

    quiz_generation_runner._run_job("job-stop", {"title": "狗狗日记", "generation_mode": "preview"}, "http://demo.local")
    job = quiz_generation_runner.get_quiz_generation_job("job-stop")

    assert job["status"] == "cancelled"
    assert stages == ["before-next-stage"]


def test_theme_ideas_endpoint_returns_expected_fields(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.main.generate_theme_ideas",
        lambda **kwargs: [
            {
                "theme_title": "如果狗狗会写日记",
                "domain": "pet",
                "quiz_tone": "cute_pet",
                "target_user": "铲屎官",
                "why_it_may_work": "有分享欲",
                "xhs_angle": "宠物吐槽",
                "result_style": "结果卡",
                "risk_notes": "避免诊断",
                "estimated_shareability": 90,
            }
        ],
    )

    response = TestClient(app).post("/dashboard/api/theme-ideas/generate", json={"domain": "pet", "count": 1, "source": "mixed"})

    assert response.status_code == 200
    idea = response.json()[0]
    assert set(idea) >= {
        "theme_title",
        "domain",
        "quiz_tone",
        "target_user",
        "why_it_may_work",
        "xhs_angle",
        "result_style",
        "risk_notes",
        "estimated_shareability",
    }


def test_quiz_product_action_endpoints(monkeypatch) -> None:
    monkeypatch.setattr("app.main.archive_quiz_product", lambda quiz_id: {"id": quiz_id, "status": "archived"})
    monkeypatch.setattr("app.main.restore_quiz_product", lambda quiz_id: {"id": quiz_id, "status": "active"})
    monkeypatch.setattr("app.main.soft_delete_quiz_product", lambda quiz_id: {"soft_deleted": True, "quiz_product": {"id": quiz_id, "status": "archived"}})
    client = TestClient(app)

    assert client.post("/dashboard/api/quiz-products/q1/archive").json()["quiz_product"]["status"] == "archived"
    assert client.post("/dashboard/api/quiz-products/q1/restore").json()["quiz_product"]["status"] == "active"
    assert client.delete("/dashboard/api/quiz-products/q1").json()["soft_deleted"] is True


def test_dashboard_generation_runner_local_hotspot_skips_supabase(monkeypatch) -> None:
    calls = []

    def fake_select(table, *args, **kwargs):
        assert table != "hotspots"
        return []

    def fake_generate(hotspot, **kwargs):
        calls.append({"hotspot": hotspot, **kwargs})
        metadata = {
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "deepseek-v4-pro",
            "self_review_score": 91,
            "stages_run": ["plan", "questions", "self_review"],
            "total_prompt_chars": 123,
            "total_response_chars": 456,
        }
        return {
            "quiz_product": {"id": "quiz-1", "title": "狗狗日记", "slug": "dog-diary", "generation_metadata": metadata},
            "questions": [{"id": f"q-{index}"} for index in range(15)],
            "generation_metadata": metadata,
        }

    monkeypatch.setattr(quiz_generation_runner, "select_rows", fake_select)
    monkeypatch.setattr(quiz_generation_runner, "generate_quiz_product_from_hotspot", fake_generate)
    monkeypatch.setattr(quiz_generation_runner, "create_access_code", lambda quiz_id: {"access_code": "DOGDIARY"})
    monkeypatch.setattr(quiz_generation_runner, "build_delivery_message", lambda quiz_id, code, **kwargs: f"发货 {quiz_id} {code}")

    result = quiz_generation_runner.run_quiz_generation_from_dashboard(
        title="狗狗日记",
        keyword="宠物 狗狗",
        quiz_domain="pet",
        use_llm=True,
        force_regenerate=True,
        local_hotspot=True,
        allow_fallback=False,
        base_url="http://demo.local",
    )

    assert isinstance(calls[0]["hotspot"], dict)
    assert calls[0]["hotspot"]["source"] == "local"
    assert calls[0]["allow_fallback"] is False


def test_dashboard_generation_runner_can_pick_hotspot_without_manual_keyword(monkeypatch) -> None:
    selected = {
        "id": "hotspot-1",
        "keyword": "狗狗日记",
        "raw_title": "如果狗狗会写日记，它会怎么描述你",
        "raw_text": "宠物拟人热点",
        "quiz_domain": "pet",
        "final_hotspot_score": 92,
    }
    calls = []

    def fake_select(table, *args, **kwargs):
        assert table == "hotspots"
        return [selected]

    def fake_generate(hotspot, **kwargs):
        calls.append({"hotspot": hotspot, **kwargs})
        hotspot_payload = selected if isinstance(hotspot, str) else hotspot
        metadata = {"used_llm": True, "generation_mode": "preview", "model": "deepseek-v4-flash"}
        return {
            "quiz_product": {"id": "quiz-1", "title": hotspot_payload["raw_title"], "slug": "dog-diary", "generation_metadata": metadata},
            "questions": [{"id": f"q-{index}"} for index in range(15)],
            "generation_metadata": metadata,
        }

    monkeypatch.setattr(quiz_generation_runner, "select_rows", fake_select)
    monkeypatch.setattr(quiz_generation_runner, "generate_quiz_product_from_hotspot", fake_generate)
    monkeypatch.setattr(quiz_generation_runner, "create_access_code", lambda quiz_id: {"access_code": "DOGDIARY"})
    monkeypatch.setattr(quiz_generation_runner, "build_delivery_message", lambda quiz_id, code, **kwargs: f"发货 {quiz_id} {code}")

    payload = quiz_generation_runner._prepare_generation_payload({"source_mode": "hotspot", "generation_mode": "preview"})
    result = quiz_generation_runner.run_quiz_generation_from_dashboard(
        title=payload["title"],
        keyword=payload["keyword"],
        quiz_domain=payload["quiz_domain"],
        use_llm=True,
        force_regenerate=True,
        local_hotspot=payload["local_hotspot"],
        generation_mode=payload["generation_mode"],
        source_mode=payload["source_mode"],
        hotspot_id=payload["hotspot_id"],
        selected_hotspot=payload["selected_hotspot"],
        base_url="http://demo.local",
    )

    assert result["source_mode"] == "hotspot"
    assert result["source_hotspot_id"] == "hotspot-1"
    assert calls[0]["hotspot"] == "hotspot-1"
    assert result["quiz_url"] == "http://demo.local/quiz/dog-diary"
    assert result["access_code"] == "DOGDIARY"
    assert result["fulfillment_message"] == "发货 quiz-1 DOGDIARY"
    assert result["used_llm"] is True
    assert result["model"] == "deepseek-v4-flash"


def test_dashboard_generation_payload_uses_consumer_psychology_seed_when_hotspots_are_weak(monkeypatch) -> None:
    weak = {
        "id": "hotspot-weak",
        "keyword": "低热度日常",
        "raw_title": "一个没有讨论度的话题",
        "raw_text": "互动很低",
        "quiz_domain": "relationship",
        "final_hotspot_score": 42,
    }

    monkeypatch.setattr(quiz_generation_runner, "select_rows", lambda *args, **kwargs: [weak])

    payload = quiz_generation_runner._prepare_generation_payload({"source_mode": "hotspot", "generation_mode": "preview"})

    assert payload["selected_hotspot"]["source"] == "llm_topic_seed"
    assert payload["selected_hotspot"]["final_hotspot_score"] >= 75
    assert payload["hotspot_id"] == payload["selected_hotspot"]["id"]
    assert payload["local_hotspot"] is True
    assert "消费者心理" in payload["selected_hotspot"]["raw_text"]
    assert payload["selected_hotspot"]["raw_title"] != weak["raw_title"]


def test_topic_decision_agent_rejects_low_taste_buzzword_mashup(monkeypatch) -> None:
    bad = {
        "id": "hotspot-bad",
        "keyword": "MBTI职场本命人格与赛博运势预言",
        "raw_title": "MBTI职场本命人格与赛博运势预言",
        "raw_text": "MBTI 本命 职场 赛博 运势 预言",
        "quiz_domain": "workplace",
        "final_hotspot_score": 98,
    }

    monkeypatch.setattr(quiz_generation_runner, "select_rows", lambda *args, **kwargs: [bad])

    payload = quiz_generation_runner._prepare_generation_payload({"source_mode": "hotspot", "generation_mode": "preview"})

    assert payload["selected_hotspot"]["source"] == "llm_topic_seed"
    assert "MBTI职场本命人格与赛博运势预言" != payload["selected_hotspot"]["raw_title"]
    assert payload["topic_decision"]["reason"] in {"rejected_low_taste_or_low_interest", "hotspot_pool_low_taste"}
    assert any("low taste" in issue or "buzzword" in issue for issue in payload["topic_decision"].get("rejected_issues", []))


def test_prepare_generation_payload_uses_local_seed_when_hotspot_pool_unavailable(monkeypatch) -> None:
    def unavailable(*args, **kwargs):
        raise app_db.DatabaseError("Supabase select hotspots timed out")

    monkeypatch.setattr(quiz_generation_runner, "select_rows", unavailable)

    payload = quiz_generation_runner._prepare_generation_payload(
        {
            "source_mode": "hotspot",
            "title": "",
            "keyword": "",
            "quiz_domain": "",
            "quiz_tone": "",
        }
    )

    assert payload["selected_hotspot"]["source"] == "llm_topic_seed"
    assert payload["local_hotspot"] is True
    assert payload["title"]
    assert payload["topic_decision"]["reason"] == "hotspot_pool_unavailable_local_seed"


def test_dashboard_generation_runner_passes_llm_seed_as_local_hotspot(monkeypatch) -> None:
    seed = {
        "id": "synthetic-topic-1",
        "keyword": "关系里的已读不回",
        "raw_title": "为什么有人把已读不回看得很重",
        "raw_text": "消费者心理：争议切口",
        "quiz_domain": "relationship",
        "source": "llm_topic_seed",
    }
    calls = []

    def fake_generate(hotspot, **kwargs):
        calls.append({"hotspot": hotspot, **kwargs})
        metadata = {"used_llm": True, "generation_mode": "preview", "model": "deepseek-v4-flash"}
        return {
            "quiz_product": {"id": "quiz-1", "title": seed["raw_title"], "slug": "topic-seed", "generation_metadata": metadata},
            "questions": [{"id": f"q-{index}"} for index in range(15)],
            "generation_metadata": metadata,
        }

    monkeypatch.setattr(quiz_generation_runner, "generate_quiz_product_from_hotspot", fake_generate)
    monkeypatch.setattr(quiz_generation_runner, "create_access_code", lambda quiz_id: {"access_code": "SEED"})
    monkeypatch.setattr(quiz_generation_runner, "build_delivery_message", lambda quiz_id, code, **kwargs: f"发货 {quiz_id} {code}")

    result = quiz_generation_runner.run_quiz_generation_from_dashboard(
        title=seed["raw_title"],
        keyword=seed["keyword"],
        quiz_domain=seed["quiz_domain"],
        use_llm=True,
        force_regenerate=True,
        source_mode="hotspot",
        hotspot_id=seed["id"],
        selected_hotspot=seed,
        base_url="http://demo.local",
    )

    assert isinstance(calls[0]["hotspot"], dict)
    assert calls[0]["hotspot"]["source"] == "llm_topic_seed"
    assert result["source_hotspot_id"] == "synthetic-topic-1"
    assert result["hotspot_source"] == "llm_topic_seed"


def test_dashboard_generation_runner_llm_failure_does_not_fallback(monkeypatch) -> None:
    def fake_generate(hotspot, **kwargs):
        assert kwargs["allow_fallback"] is False
        raise RuntimeError("llm down")

    monkeypatch.setattr(quiz_generation_runner, "generate_quiz_product_from_hotspot", fake_generate)

    with pytest.raises(RuntimeError, match="llm down"):
        quiz_generation_runner.run_quiz_generation_from_dashboard(
            title="狗狗日记",
            keyword="宠物 狗狗",
            quiz_domain="pet",
            use_llm=True,
            force_regenerate=True,
            local_hotspot=True,
            allow_fallback=False,
        )


def test_dev_server_builds_correct_command() -> None:
    command = dev_server.build_uvicorn_command(8001)

    assert command[-8:] == ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8001", "--reload"]


def test_dashboard_quiz_product_smoke_renders_counts_and_link() -> None:
    html = _render_quiz_products(
        [
            {
                "id": "quiz-1",
                "title": "恋爱人格测试",
                "status": "active",
                "slug": "love-quiz",
                "question_count": 24,
                "result_profile_count": 8,
                "dimension_count": 6,
                "access_code_count": 1,
                "session_count": 2,
            }
        ]
    )

    assert "恋爱人格测试" in html
    assert "love-quiz" in html
    assert "Questions" in html
    assert "Profiles" in html
    assert "Dimensions" in html
    assert ">24<" in html
    assert ">8<" in html
    assert "Copy fulfillment" in html


def test_quiz_product_cards_are_collapsed_and_old_metadata_safe() -> None:
    html = _render_quiz_products(
        [
            {
                "id": "quiz-old",
                "title": "旧测试",
                "status": "active",
                "slug": "old-quiz",
                "question_count": 2,
                "result_profile_count": 1,
                "access_code_count": 0,
                "session_count": 0,
                "question_summaries": [
                    {"question_order": 1, "question_text": "第一题摘要", "option_count": 4},
                    {"question_order": 2, "question_text": "第二题摘要", "option_count": 4},
                ],
                "result_profile_summaries": [
                    {"name": "结果 A", "subtitle": "短副标题", "tags": ["截图感"]},
                ],
            }
        ]
    )

    assert "<details><summary>Questions</summary>" in html
    assert "<details><summary>Profiles</summary>" in html
    assert "<details><summary>Debug JSON</summary>" in html
    assert "unknown" in html
    assert "detailed_description" not in html


def test_archived_products_hidden_by_default_and_visible_when_requested(monkeypatch) -> None:
    db = {
        "quiz_products": [
            {"id": "q1", "title": "Active", "slug": "active", "status": "active", "result_profiles_json": [], "dimensions_json": []},
            {"id": "q2", "title": "Archived", "slug": "archived", "status": "archived", "result_profiles_json": [], "dimensions_json": []},
        ],
        "quiz_questions": [],
        "quiz_access_codes": [],
        "quiz_sessions": [],
    }

    monkeypatch.setattr(quiz_product_service, "select_rows", lambda table, **kwargs: list(db[table]))
    monkeypatch.setattr(quiz_product_service, "get_settings", lambda: SimpleNamespace(app_base_url="http://demo.local"))

    visible = quiz_product_service.list_quiz_products(show_archived=False)
    all_products = quiz_product_service.list_quiz_products(show_archived=True)

    assert [item["id"] for item in visible] == ["q1"]
    assert {item["id"] for item in all_products} == {"q1", "q2"}


def test_delivery_message_can_use_request_base_url(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_service,
        "select_rows",
        lambda table, **kwargs: [{"id": "quiz-1", "slug": "demo-quiz"}],
    )

    message = quiz_product_service.build_delivery_message("quiz-1", "CODE1234", base_url="http://127.0.0.1:8002")

    assert "http://127.0.0.1:8002/quiz/demo-quiz" in message
    assert "http://127.0.0.1:8000" not in message


def test_quiz_generation_model_config_defaults_to_preview_flash() -> None:
    settings = Settings(_env_file=None)

    assert settings.quiz_generation_default_mode == "preview"
    assert settings.quiz_generation_model == "deepseek-v4-flash"
    assert settings.quiz_preview_model == "deepseek-v4-flash"
    assert settings.quiz_final_model == "deepseek-v4-pro"


def test_quiz_product_generator_uses_preview_model_by_default(monkeypatch) -> None:
    settings = SimpleNamespace(quiz_generation_default_mode="preview", quiz_generation_model="v4pro", quiz_preview_model="v4flash", quiz_final_model="v4pro", deepseek_model_fast="deepseek-v4-flash")
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: settings)

    llm = quiz_product_generator._quiz_generation_llm()

    assert isinstance(llm, quiz_product_generator.DeepSeekProvider)
    assert llm.model == "deepseek-v4-flash"
    assert llm.thinking_enabled is False
    assert llm.reasoning_effort == ""
    assert llm.use_response_format is False


def test_quiz_product_generator_uses_final_model_when_requested(monkeypatch) -> None:
    settings = SimpleNamespace(quiz_generation_default_mode="preview", quiz_generation_model="v4flash", quiz_preview_model="v4flash", quiz_final_model="v4pro", deepseek_model_fast="deepseek-v4-flash")
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: settings)

    llm = quiz_product_generator._quiz_generation_llm("final")

    assert isinstance(llm, quiz_product_generator.DeepSeekProvider)
    assert llm.model == "deepseek-v4-pro"
    assert llm.thinking_enabled is True
    assert llm.reasoning_effort == "max"


def test_quiz_generation_passes_configured_max_tokens(monkeypatch) -> None:
    calls = {}

    class FakeLLM(StagedFakeLLM):
        def generate_json(self, system_prompt, user_prompt, **kwargs):
            calls["max_tokens"] = kwargs.get("max_tokens")
            return super().generate_json(system_prompt, user_prompt, **kwargs)

    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_default_mode="final", quiz_generation_max_tokens=32000))

    quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, FakeLLM(), generation_mode="final")

    assert calls["max_tokens"] == 32000


def test_quiz_generation_omits_empty_or_zero_max_tokens(monkeypatch) -> None:
    calls = []

    class FakeLLM(StagedFakeLLM):
        def generate_json(self, system_prompt, user_prompt, **kwargs):
            calls.append(kwargs)
            return super().generate_json(system_prompt, user_prompt, **kwargs)

    for value in ("", 0, None):
        monkeypatch.setattr(quiz_product_generator, "get_settings", lambda value=value: SimpleNamespace(quiz_generation_default_mode="final", quiz_generation_max_tokens=value))
        quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, FakeLLM(), generation_mode="final")

    assert all("max_tokens" not in call for call in calls)


def test_quiz_generation_progress_logs_include_provider_config(monkeypatch) -> None:
    logs: list[str] = []

    class ConfigLoggingLLM(StagedFakeLLM):
        streaming_enabled = False
        timeout_seconds = 180

        def generate_json(self, system_prompt, user_prompt, **kwargs):
            self.last_request_config = {
                "stage": kwargs.get("stage"),
                "agent": kwargs.get("agent"),
                "batch_index": kwargs.get("batch_index"),
                "model": self.model,
                "streaming_enabled": False,
                "response_format_in_payload": False,
                "max_tokens_in_payload": False,
                "timeout_seconds": 180,
            }
            return super().generate_json(system_prompt, user_prompt, **kwargs)

    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="deepseek-v4-pro", quiz_generation_max_tokens=None))

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, ConfigLoggingLLM(), progress_callback=logs.append)

    llm_logs = [item.removeprefix("log:") for item in logs if item.startswith("log:llm_request")]
    assert generation.metadata["stage_metrics"][0]["streaming_enabled"] is False
    assert generation.metadata["stage_metrics"][0]["response_format_in_payload"] is False
    assert generation.metadata["stage_metrics"][0]["max_tokens_in_payload"] is False
    assert any("stage=questions" in item and "agent=question_writer" in item for item in llm_logs)
    assert any("model=deepseek-v4-pro" in item for item in llm_logs)
    assert any("streaming_enabled=false" in item for item in llm_logs)
    assert any("response_format_in_payload=false" in item for item in llm_logs)
    assert any("max_tokens_in_payload=false" in item for item in llm_logs)
    assert any("timeout_seconds=180" in item for item in llm_logs)
    assert any("prompt_chars=" in item and "elapsed_ms=" in item for item in llm_logs)


def test_dashboard_job_logs_accept_llm_config_lines(monkeypatch) -> None:
    def fake_run(**kwargs):
        kwargs["progress_callback"]("questions")
        kwargs["progress_callback"](
            "log:llm_request stage=questions agent=question_writer model=deepseek-v4-pro "
            "streaming_enabled=false response_format_in_payload=false max_tokens_in_payload=false "
            "timeout_seconds=180 prompt_chars=123 elapsed_ms=456 batch_index=0 success=true"
        )
        return {
            "quiz_product_id": "q1",
            "title": "狗狗日记",
            "slug": "dog",
            "access_code": "CODE",
            "quiz_url": "http://demo.local/quiz/dog",
            "dashboard_url": "http://demo.local/dashboard",
            "fulfillment_message": "msg",
            "question_count": 15,
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "deepseek-v4-pro",
            "stages_run": ["questions"],
            "generation_metadata": {},
        }

    monkeypatch.setattr(quiz_generation_runner, "run_quiz_generation_from_dashboard", fake_run)
    quiz_generation_runner.JOBS["job-log"] = {
        "job_id": "job-log",
        "status": "queued",
        "progress_stage": "queued",
        "current_stage": "queued",
        "created_at": "2026-05-24T00:00:00+00:00",
        "started_at": "2026-05-24T00:00:00+00:00",
        "finished_at": None,
        "result": None,
        "error_message": "",
        "logs": ["queued"],
    }

    quiz_generation_runner._run_job("job-log", {"title": "狗狗日记"}, "http://demo.local")
    job = quiz_generation_runner.get_quiz_generation_job("job-log")
    joined_logs = "\n".join(job["logs"])

    assert job["status"] == "success"
    assert job["current_stage"] == "success"
    assert "stage=questions" in joined_logs
    assert "agent=question_writer" in joined_logs
    assert "streaming_enabled=false" in joined_logs
    assert "response_format_in_payload=false" in joined_logs
    assert "max_tokens_in_payload=false" in joined_logs
    assert "timeout_seconds=180" in joined_logs
    assert "prompt_chars=123" in joined_logs
    assert "elapsed_ms=456" in joined_logs


def _alias_normalization_payload() -> dict:
    spec = _fallback_spec({"keyword": "狗狗日记"})
    payload = spec.model_dump()
    dimensions = payload["dimensions"]
    payload["questions"] = [
        {
            "question": question["question_text"],
            "choices": [
                {
                    "content": option["text"],
                    "dimension_scores": option["scores"],
                    "drama_level": "high",
                }
                for option in question["options"]
            ],
        }
        for question in payload["questions"]
    ]
    first_profile = payload["result_profiles"][0]
    payload["result_profiles"][0] = {
        "title": first_profile["name"],
        "tagline": first_profile["subtitle"],
        "short_summary": first_profile["summary"],
        "description": first_profile["detailed_description"],
        "dimension_scores": ["极高", "较高", "中等", "较低", "低", "很高"][: len(dimensions)],
        "dimension_explanation": "整体维度说明",
        "why_this_result": "因为你很会捕捉狗狗的小情绪",
        "advantages": "温柔、细心、稳定",
        "watchouts": "偶尔想太多",
        "suggestions": first_profile["advice"],
        "social_share_text": first_profile["share_text"],
        "tags": "#治愈 宠物,狗狗",
    }
    payload["xhs_promotion_package"] = {
        "title": payload["xhs_promotion_package"]["title"],
        "body": payload["xhs_promotion_package"]["body_main"],
        "product_hook": payload["xhs_promotion_package"]["link_hint"],
        "tags": "#宠物 #狗狗 日常",
        "style": "日常观察",
    }
    return payload


def test_question_aliases_normalize_to_question_text() -> None:
    for alias in ("question", "text", "title", "prompt"):
        payload = _alias_normalization_payload()
        item = dict(payload["questions"][0])
        value = item.pop("question")
        item[alias] = value
        payload["questions"][0] = item
        normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)
        assert normalized["questions"][0]["question_text"] == value


def test_question_order_missing_uses_index_plus_one() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    assert normalized["questions"][0]["question_order"] == 1
    assert normalized["questions"][1]["question_order"] == 2


def test_option_label_missing_auto_fills_letters() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    assert [option["label"] for option in normalized["questions"][0]["options"][:4]] == ["A", "B", "C", "D"]


def test_option_text_aliases_normalize_to_text() -> None:
    payload = _alias_normalization_payload()
    aliases = ("title", "content", "value", "answer")
    for alias in aliases:
        option = dict(payload["questions"][0]["choices"][0])
        option.pop("content", None)
        option[alias] = "选项文案"
        payload["questions"][0]["choices"][0] = option
        normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)
        assert normalized["questions"][0]["options"][0]["text"] == "选项文案"


def test_option_dimension_scores_normalize_to_scores() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    assert normalized["questions"][0]["options"][0]["scores"]
    assert set(normalized["questions"][0]["options"][0]["scores"]).issubset(set(normalized["dimensions"]))


def test_option_unknown_score_dimensions_map_to_declared_dimensions() -> None:
    payload = _alias_normalization_payload()
    payload["questions"][0]["choices"][0]["dimension_scores"] = {"喂食态度": 3, "情感表达": 2, "遛狗表现": 1}

    normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)
    scores = normalized["questions"][0]["options"][0]["scores"]

    assert 2 <= len(scores) <= 3
    assert set(scores).issubset(set(normalized["dimensions"]))
    assert list(scores.values()) == [3.0, 2.0, 1.0]


def test_option_single_score_is_expanded_to_valid_width() -> None:
    payload = _alias_normalization_payload()
    payload["questions"][0]["choices"][0]["dimension_scores"] = {"情感表达": 3}

    normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)
    scores = normalized["questions"][0]["options"][0]["scores"]

    assert len(scores) == 2
    assert set(scores).issubset(set(normalized["dimensions"]))


def test_result_profile_missing_key_auto_generates_key() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    assert normalized["result_profiles"][0]["key"]


def test_dimension_vector_list_converts_to_dict_by_dimensions() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    vector = normalized["result_profiles"][0]["dimension_vector"]
    assert list(vector) == normalized["dimensions"]


def test_dimension_vector_chinese_levels_convert_to_numbers() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())
    vector = normalized["result_profiles"][0]["dimension_vector"]

    assert vector[normalized["dimensions"][0]] == 90
    assert vector[normalized["dimensions"][1]] == 75
    assert vector[normalized["dimensions"][2]] == 60
    assert vector[normalized["dimensions"][3]] == 40
    assert vector[normalized["dimensions"][4]] == 25


def test_dimension_analysis_string_converts_to_dict() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    analysis = normalized["result_profiles"][0]["dimension_analysis"]
    assert isinstance(analysis, dict)
    assert set(analysis) == set(normalized["dimensions"])


def test_profile_string_fields_convert_to_lists() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())
    profile = normalized["result_profiles"][0]

    assert profile["why_you_match"] == ["因为你很会捕捉狗狗的小情绪"]
    assert profile["strengths"] == ["温柔、细心、稳定"]
    assert profile["blind_spots"] == ["偶尔想太多"]


def test_profile_tags_string_converts_to_list() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())

    assert normalized["result_profiles"][0]["tags"] == ["治愈", "宠物", "狗狗"]


def test_promotion_aliases_normalize() -> None:
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(_alias_normalization_payload())
    promo = normalized["xhs_promotion_package"]

    assert promo["title"]
    assert promo["body_main"]
    assert promo["link_hint"]
    assert promo["hashtags"] == ["宠物", "狗狗", "日常"]
    assert len(promo["variants"]) == 3
    assert len({variant["body_main"] for variant in promo["variants"]}) == 3
    assert all("你也来测测" not in variant["body_main"] for variant in promo["variants"])


def test_xhs_note_copy_uses_normal_note_structure() -> None:
    package = {
        "title": "原来我不是懒，是太容易被消耗了",
        "body_main": "最近才发现，我不是不想说话，也不是故意冷淡，只是很多时候真的需要一点时间把自己放回来。以前会因为这种状态有点内疚，现在反而觉得，能知道自己什么时候需要休息，也算是一种边界感。",
        "link_hint": "我把那个小测试放最后了，感兴趣可以自取。",
        "hashtags": ["情绪能量", "自我观察", "生活碎片", "性格观察"],
        "style": "情绪类笔记",
    }

    copy = quiz_product_service._full_xhs_copy(package, "fallback")

    assert copy.startswith("原来我不是懒，是太容易被消耗了\n\n最近才发现")
    assert "我把那个小入口放最后了" in copy
    assert "点击下方链接" not in copy
    assert "立即测试" not in copy
    assert "快来体验" not in copy
    assert copy.strip().endswith("#情绪能量 #自我观察 #生活碎片 #性格观察")


def test_xhs_note_copy_quality_rejects_test_in_body_opening() -> None:
    issues = quiz_product_generator._xhs_note_copy_issues(
        {
            "title": "原来我不是懒，是太容易被消耗了",
            "body_main": "这个测试可以帮你看到自己的状态。最近我发现自己很容易被一句话影响一天。",
            "link_hint": "我把那个小测试放最后了，感兴趣可以自取。",
            "hashtags": ["情绪能量"],
            "style": "情绪类笔记",
        }
    )

    assert any("first_80_percent banned term: 测试" in issue for issue in issues)
    assert any("first sentence mentions test" in issue for issue in issues)


def test_xhs_note_copy_quality_rejects_ad_title_terms() -> None:
    issues = quiz_product_generator._xhs_note_copy_issues(
        {
            "title": "快来测测你的隐藏状态",
            "body_main": "最近才发现，我不是不想说话，只是很多时候真的需要一点时间把自己放回来。",
            "link_hint": "我把那个小测试放最后了，感兴趣可以自取。",
            "hashtags": ["情绪能量"],
            "style": "情绪类笔记",
        }
    )

    assert any("xhs title banned term" in issue for issue in issues)


def test_xhs_note_copy_quality_requires_three_distinct_note_variants() -> None:
    variant = {
        "label": "共鸣版",
        "title": "原来我不是懒，是太容易被消耗了",
        "body_main": "最近才发现，和朋友聊天时我总会先照顾场面，心里不舒服也会先忍一下。后来发现这不是懂事，而是很习惯先把关系稳住。",
        "link_hint": "相关小入口放最后了，想顺手看看也可以。",
        "hashtags": ["情绪能量", "自我观察"],
        "style": "生活观察",
    }

    issues = quiz_product_generator._xhs_note_copy_issues(
        {
            "title": "原来我不是懒，是太容易被消耗了",
            "body_main": "最近才发现，和朋友聊天时我总会先照顾场面，心里不舒服也会先忍一下。后来发现这不是懂事，而是很习惯先把关系稳住。",
            "link_hint": "相关小入口放最后了，想顺手看看也可以。",
            "hashtags": ["情绪能量", "自我观察"],
            "style": "生活观察",
            "variants": [variant, variant, variant],
        }
    )

    assert any("xhs variants are not distinct" in issue for issue in issues)


def test_fallback_xhs_notes_are_product_specific() -> None:
    workplace = quiz_product_service._fallback_promotion_package("职场边界感测试")
    relationship = quiz_product_service._fallback_promotion_package("亲密关系安全感测试")

    assert workplace["title"] != relationship["title"]
    assert workplace["style"] != relationship["style"]
    assert "职场" in workplace["title"] or "上班" in workplace["body_main"]
    assert "关系" in relationship["title"] or "安全感" in relationship["body_main"]
    assert len({variant["title"] for variant in workplace["variants"]}) == 3


def test_options_dict_normalizes_to_option_list() -> None:
    payload = _alias_normalization_payload()
    payload["questions"][0]["choices"] = {
        "A": {"content": "抱抱它", "dimension_scores": payload["questions"][0]["choices"][0]["dimension_scores"]},
        "B": {"content": "陪它玩", "dimension_scores": payload["questions"][0]["choices"][1]["dimension_scores"]},
        "C": {"content": "给它空间", "dimension_scores": payload["questions"][0]["choices"][2]["dimension_scores"]},
    }

    normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)

    assert normalized["questions"][0]["options"][0]["label"] == "A"
    assert normalized["questions"][0]["options"][0]["text"] == "抱抱它"


def test_dimension_vector_string_level_converts_to_dict() -> None:
    payload = _alias_normalization_payload()
    payload["result_profiles"][0]["dimension_scores"] = "较高"

    normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)

    assert set(normalized["result_profiles"][0]["dimension_vector"]) == set(normalized["dimensions"])
    assert all(value == 75 for value in normalized["result_profiles"][0]["dimension_vector"].values())


def test_invalid_missing_option_text_gives_clear_error() -> None:
    payload = _alias_normalization_payload()
    payload["questions"][0]["choices"][0].pop("content", None)

    with pytest.raises(quiz_product_generator.AgentOutputNormalizationError) as exc_info:
        quiz_product_generator.normalize_quiz_agent_outputs(payload)

    message = str(exc_info.value)
    assert "stage=assemble" in message
    assert "section=questions" in message
    assert "item_index=0" in message
    assert "missing_field=option.text" in message
    assert "available_keys=" in message
    assert "raw_preview=" in message


def test_assembled_normalized_payload_passes_quiz_product_spec() -> None:
    payload = _alias_normalization_payload()
    payload["result_profiles"][0]["why_this_result"] = ["理由1", "理由2", "理由3"]
    payload["result_profiles"][0]["advantages"] = ["优势1", "优势2", "优势3"]
    payload["result_profiles"][0]["watchouts"] = ["盲点1", "盲点2"]
    normalized = quiz_product_generator.normalize_quiz_agent_outputs(payload)
    spec = QuizProductSpec.model_validate(normalized)

    assert spec.questions[0].question_text
    assert spec.result_profiles[0].key
    assert spec.xhs_promotion_package.title


def test_agent_prompts_include_strict_question_schema() -> None:
    assert "question_order" in QUESTION_WRITER_PROMPT
    assert "question_text" in QUESTION_WRITER_PROMPT
    assert "\"scores\"" in QUESTION_WRITER_PROMPT
    assert "禁止把 question_text 写成 question/text/title/prompt" in QUESTION_WRITER_PROMPT


def test_agent_prompts_include_strict_profile_schema_and_bans() -> None:
    assert "\"key\":\"profile_1\"" in RESULT_PROFILE_WRITER_PROMPT
    assert "dimension_vector" in RESULT_PROFILE_WRITER_PROMPT
    assert "dimension_analysis" in RESULT_PROFILE_WRITER_PROMPT
    assert "why_you_match" in RESULT_PROFILE_WRITER_PROMPT
    assert "禁止：dimension_vector 用数组" in RESULT_PROFILE_WRITER_PROMPT
    assert "中文等级" in RESULT_PROFILE_WRITER_PROMPT


def test_agent_prompts_include_strict_promotion_schema() -> None:
    assert "title" in XHS_PROMOTION_WRITER_PROMPT
    assert "body_main" in XHS_PROMOTION_WRITER_PROMPT
    assert "link_hint" in XHS_PROMOTION_WRITER_PROMPT
    assert "3 篇角度不同的正常小红书笔记" in XHS_PROMOTION_WRITER_PROMPT
    assert "variants" in XHS_PROMOTION_WRITER_PROMPT
    assert "hashtags 必须是数组" in XHS_PROMOTION_WRITER_PROMPT


def test_final_quiz_generation_failure_degrades_without_global_fallback(monkeypatch) -> None:
    class FailingLLM:
        model = "v4pro"

        def generate_json(self, system_prompt, user_prompt, **kwargs):
            raise RuntimeError("llm down")

    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="v4pro", quiz_generation_max_tokens=None))

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, FailingLLM(), generation_mode="final")

    assert generation.metadata["used_llm"] is True
    assert generation.metadata["used_fallback"] is False
    assert generation.metadata["degraded"] is True
    assert "topic_strategist" in generation.metadata["degraded_stage"]
    assert "self_review" in generation.metadata["degraded_stage"]
    assert generation.metadata["final_quality_gate_warnings"]
    assert len(generation.spec.questions) >= 15


def test_final_quiz_generation_allow_fallback_still_records_stage_degradation(monkeypatch) -> None:
    class FailingLLM:
        model = "v4pro"

        def generate_json(self, system_prompt, user_prompt, **kwargs):
            raise RuntimeError("llm down")

    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="v4pro", quiz_generation_max_tokens=None))

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, FailingLLM(), allow_fallback=True, generation_mode="final")

    assert generation.metadata["used_llm"] is True
    assert generation.metadata["used_fallback"] is False
    assert generation.metadata["degraded"] is True
    assert generation.metadata["model"] == "v4pro"
    assert generation.metadata["fallback_reason"] is None
    assert "plan" in generation.metadata["degraded_stage"]
    assert "questions" in generation.metadata["degraded_stage"]
    assert len(generation.spec.questions) >= 15


def _valid_fake_quiz_spec() -> QuizProductSpec:
    spec = _fallback_spec({"keyword": "赛博精神签"})
    payload = spec.model_dump()
    for question_index, question in enumerate(payload["questions"], start=1):
        question["question_text"] = f"{question['question_text']} #{question_index}"
        for option in question["options"]:
            option["text"] = f"{option['text']} #{question_index}"
    return QuizProductSpec.model_validate(payload)


class StagedFakeLLM:
    model = "deepseek-v4-pro"
    thinking_enabled = True
    reasoning_effort = "max"
    last_usage = {"total_tokens": 11}
    last_response_chars = 123

    def __init__(self, *, low_review_once: bool = False, low_score_key: str = "quality_score", low_score_value: int = 60) -> None:
        self.spec = _valid_fake_quiz_spec()
        self.calls: list[str] = []
        self.low_review_once = low_review_once
        self.low_score_key = low_score_key
        self.low_score_value = low_score_value
        self.review_calls = 0

    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：topic_strategist" in user_prompt:
            self.calls.append("topic_strategist")
            return {
                "refined_theme": self.spec.title,
                "target_user": "小红书用户",
                "content_angle": "轻互动测试",
                "emotional_hook": "最近的精神状态",
                "xhs_discussion_angle": "评论区讨论",
                "risk_notes": "avoid diagnosis",
            }
        if "阶段：plan" in user_prompt:
            self.calls.append("plan")
            return {
                "title": self.spec.title,
                "subtitle": self.spec.subtitle,
                "quiz_domain": self.spec.quiz_domain,
                "quiz_tone": self.spec.quiz_tone,
                "dimensions": self.spec.dimensions,
                "result_profile_blueprints": [{"key": profile.key, "name": profile.name} for profile in self.spec.result_profiles],
                "xhs_promotion_angle": "真实分享",
                "visual_style": "清爽结果卡",
                "scoring_strategy": "radar",
            }
        if "阶段：questions" in user_prompt:
            self.calls.append("questions")
            return {"questions": [question.model_dump() for question in self.spec.questions]}
        if "阶段：result_profiles" in user_prompt:
            self.calls.append("result_profiles")
            return {"result_profiles": [profile.model_dump() for profile in self.spec.result_profiles]}
        if "阶段：promotion" in user_prompt:
            self.calls.append("promotion")
            return {"xhs_promotion_package": self.spec.xhs_promotion_package.model_dump()}
        if "阶段：repair" in user_prompt:
            self.calls.append("repair")
            return self.spec.model_dump()
        self.calls.append("self_review")
        self.review_calls += 1
        review = {
            "pass": True,
            "quality_score": 92,
            "internet_sense_score": 91,
            "fun_score": 90,
            "shareability_score": 90,
            "ai_taste_risk": 18,
            "issues": [],
            "rewrite_instructions": [],
        }
        if self.low_review_once and self.review_calls == 1:
            review[self.low_score_key] = self.low_score_value
            review["pass"] = False
            review["issues"] = ["too thin"]
            review["rewrite_instructions"] = ["repair"]
        return review


def test_final_question_batches_have_progress_and_bounded_timeout(monkeypatch) -> None:
    spec = _fallback_spec({"keyword": "亲密关系"})

    class QuestionBatchLLM:
        model = "deepseek-v4-pro"
        timeout_seconds = 180
        retry_count = 2
        last_usage = {"total_tokens": 1}
        last_response_chars = 100

        def __init__(self) -> None:
            self.calls: list[dict[str, int]] = []

        def generate_json(self, system_prompt, user_prompt, **kwargs):
            self.calls.append({"timeout_seconds": self.timeout_seconds, "retry_count": self.retry_count})
            return {"questions": [question.model_dump() for question in spec.questions[:5]]}

    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(deepseek_request_timeout_seconds=180, llm_stage_timeout_seconds=90, llm_stage_max_retries=1),
    )
    llm = QuestionBatchLLM()
    progress: list[str] = []
    plan = {"quiz_domain": "relationship", "dimensions": spec.dimensions}

    questions = quiz_product_generator._generate_questions_in_batches(
        {"keyword": "亲密关系", "quiz_domain": "relationship"},
        plan,
        "context",
        llm,
        {},
        [],
        progress.append,
        generation_mode="final",
    )

    assert len(questions) == 18
    assert len(llm.calls) == 4
    assert all(call == {"timeout_seconds": 150, "retry_count": 0} for call in llm.calls)
    assert "questions:batch 1-5/18" in progress
    assert "questions:batch 16-18/18" in progress
    assert llm.timeout_seconds == 180
    assert llm.retry_count == 2


def test_final_profile_batches_have_progress_and_bounded_timeout(monkeypatch) -> None:
    spec = _fallback_spec({"keyword": "亲密关系"})

    class ProfileBatchLLM:
        model = "deepseek-v4-pro"
        timeout_seconds = 180
        retry_count = 2
        last_usage = {"total_tokens": 1}
        last_response_chars = 100

        def __init__(self) -> None:
            self.calls: list[dict[str, int]] = []

        def generate_json(self, system_prompt, user_prompt, **kwargs):
            self.calls.append({"timeout_seconds": self.timeout_seconds, "retry_count": self.retry_count})
            return {"result_profiles": [profile.model_dump() for profile in spec.result_profiles[:2]]}

    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(deepseek_request_timeout_seconds=180, llm_stage_timeout_seconds=90, llm_stage_max_retries=1),
    )
    llm = ProfileBatchLLM()
    progress: list[str] = []
    plan = {
        "quiz_domain": "relationship",
        "dimensions": spec.dimensions,
        "result_profile_blueprints": [{"key": profile.key, "name": profile.name} for profile in spec.result_profiles[:8]],
    }

    profiles = quiz_product_generator._generate_profiles_in_batches(
        plan,
        "context",
        llm,
        {},
        [],
        progress.append,
        generation_mode="final",
    )

    assert len(profiles) == 8
    assert len(llm.calls) == 4
    assert all(call == {"timeout_seconds": 150, "retry_count": 0} for call in llm.calls)
    assert "result_profiles:profile 1-2/8" in progress
    assert "result_profiles:profile 7-8/8" in progress
    assert llm.timeout_seconds == 180
    assert llm.retry_count == 2


def test_final_bulk_generation_temporarily_uses_flash_model() -> None:
    provider = DeepSeekProvider(settings=FakeDeepSeekSettings(), model="deepseek-v4-pro")
    provider.configured_model = "deepseek-v4-pro"
    provider.model = "deepseek-v4-pro"
    provider.thinking_enabled = True
    provider.reasoning_effort = "max"
    provider.timeout_seconds = 180
    provider.retry_count = 2

    with quiz_product_generator._bulk_generation_stage_overrides(provider, "final", 150, 0):
        assert provider.configured_model == "deepseek-v4-flash"
        assert provider.model == "deepseek-v4-flash"
        assert provider.thinking_enabled is False
        assert provider.reasoning_effort == ""
        assert provider.timeout_seconds == 150
        assert provider.retry_count == 0

    assert provider.configured_model == "deepseek-v4-pro"
    assert provider.model == "deepseek-v4-pro"
    assert provider.thinking_enabled is True
    assert provider.reasoning_effort == "max"
    assert provider.timeout_seconds == 180
    assert provider.retry_count == 2


class PreviewShortProfileLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：result_profiles" in user_prompt:
            self.calls.append("result_profiles")
            payload = self.spec.model_dump()
            short_detail = (
                "这张画像保留核心判断和可截图方向，用较短篇幅描述当前倾向、互动方式、情绪反应和可观察行为，"
                "便于用户快速理解自己的状态。这里会补足必要细节，但不展开成长篇报告，重点让结果名有记忆点，"
                "用户读完能马上理解自己落在哪种状态里。"
            )
            short_advice = "先把这个结果当作方向参考，保留最有共鸣的关键词，再挑一个能让自己更轻松的小动作去尝试。"
            for profile in payload["result_profiles"]:
                profile["detailed_description"] = short_detail
                profile["advice"] = short_advice
            return {"result_profiles": payload["result_profiles"]}
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class PreviewFailingProfileLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：result_profiles" in user_prompt:
            self.calls.append("result_profiles")
            raise RuntimeError("profile detail timeout")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class PreviewFailingQuestionLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：questions" in user_prompt:
            self.calls.append("questions")
            raise RuntimeError("question timeout")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class FinalFailingPromotionLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：promotion" in user_prompt:
            self.calls.append("promotion")
            raise RuntimeError("promotion timeout")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class FinalFailingPlanLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：plan" in user_prompt:
            self.calls.append("plan")
            raise RuntimeError("plan timeout")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class FinalFailingTopicLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：topic_strategist" in user_prompt:
            self.calls.append("topic_strategist")
            raise RuntimeError("topic timeout")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class FinalFailingRepairLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：repair" in user_prompt:
            self.calls.append("repair")
            raise RuntimeError("repair timeout")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class FinalFailingSelfReviewLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "自查完整 quiz product" in user_prompt:
            self.calls.append("self_review")
            raise RuntimeError("self review ssl eof")
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class PreviewTooShortProfileLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：result_profiles" in user_prompt:
            self.calls.append("result_profiles")
            payload = self.spec.model_dump()
            for profile in payload["result_profiles"]:
                profile["detailed_description"] = "太短"
                profile["advice"] = "短"
            return {"result_profiles": payload["result_profiles"]}
        return super().generate_json(system_prompt, user_prompt, **kwargs)


class PreviewIncompleteProfileLLM(StagedFakeLLM):
    def generate_json(self, system_prompt, user_prompt, **kwargs):
        if "阶段：result_profiles" in user_prompt:
            self.calls.append("result_profiles")
            payload = self.spec.model_dump()
            for profile in payload["result_profiles"]:
                profile["why_you_match"] = ["只有一条"]
                profile["strengths"] = []
                profile["blind_spots"] = ["只有一条"]
            return {"result_profiles": payload["result_profiles"]}
        return super().generate_json(system_prompt, user_prompt, **kwargs)


def test_staged_generation_runs_core_stages_and_assembles_schema(monkeypatch) -> None:
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="deepseek-v4-pro", quiz_generation_max_tokens=None))
    llm = StagedFakeLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="final")

    assert generation.spec.title == llm.spec.title
    assert llm.calls[0] == "topic_strategist"
    assert "plan" in llm.calls
    assert "questions" in llm.calls
    assert "result_profiles" in llm.calls
    assert "promotion" in llm.calls
    assert "self_review" in llm.calls
    assert generation.metadata["stages_run"][0] == "topic_strategist"
    assert "plan" in generation.metadata["stages_run"]
    assert "questions" in generation.metadata["stages_run"]
    assert "result_profiles" in generation.metadata["stages_run"]
    assert "promotion" in generation.metadata["stages_run"]
    assert generation.metadata["stage_metrics"]
    assert {metric["agent"] for metric in generation.metadata["stage_metrics"]} >= {
        "topic_strategist",
        "product_designer",
        "question_writer",
        "result_profile_writer",
        "xhs_promotion_writer",
        "quality_critic",
    }
    assert generation.metadata["thinking_enabled"] is True
    assert generation.metadata["reasoning_effort"] == "max"
    assert generation.metadata["self_review_score"] == 92
    assert generation.metadata["internet_sense_score"] == 91
    assert generation.metadata["fun_score"] == 90
    assert generation.metadata["shareability_score"] == 90
    assert generation.metadata["ai_taste_risk"] == 18
    assert "assemble" in generation.metadata["stages_run"]
    assert "programmatic_validation" in generation.metadata["stages_run"]
    assert "final_quality_gate" in generation.metadata["stages_run"]


def test_preview_mode_disables_self_review_and_repair(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    llm = StagedFakeLLM(low_review_once=True)

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="preview")

    assert "self_review" not in llm.calls
    assert "repair" not in llm.calls
    assert generation.metadata["generation_mode"] == "preview"
    assert generation.metadata["thinking_enabled"] is False
    assert generation.metadata["repair_count"] == 0


def test_preview_pipeline_has_at_most_five_llm_stages(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=32000,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    llm = StagedFakeLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="preview")

    assert llm.calls == ["topic_strategist", "plan", "questions", "result_profiles", "promotion"]
    llm_metrics = [metric for metric in generation.metadata["stage_metrics"] if not metric.get("skipped") and not metric.get("degraded")]
    assert [metric["stage"] for metric in llm_metrics] == ["topic_strategist", "plan", "questions", "result_profiles", "promotion"]
    assert len(llm_metrics) == 5
    assert llm.calls.count("questions") == 1
    assert llm.calls.count("result_profiles") == 1
    assert "self_review" not in llm.calls
    assert "repair" not in llm.calls


def test_preview_pipeline_ignores_strict_preview_flag(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_default_mode="preview",
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            strict_preview=True,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    llm = StagedFakeLLM(low_review_once=True)

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="preview")

    assert llm.calls == ["topic_strategist", "plan", "questions", "result_profiles", "promotion"]
    assert "self_review" not in llm.calls
    assert "repair" not in llm.calls
    assert generation.metadata["generation_mode"] == "preview"


def test_preview_mode_shortens_profile_text_requirements(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    llm = PreviewShortProfileLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="preview")

    assert len(generation.spec.result_profiles) == 6
    assert all(80 <= len(profile.detailed_description) <= 150 for profile in generation.spec.result_profiles)
    assert all(30 <= len(profile.advice) <= 60 for profile in generation.spec.result_profiles)
    assert "80-150" in quiz_product_generator._profile_copy_requirement("preview")


def test_preview_profile_short_text_is_padded_before_assemble(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, PreviewTooShortProfileLLM(), generation_mode="preview")

    assert len(generation.spec.result_profiles) == 6
    assert all(80 <= len(profile.detailed_description) <= 150 for profile in generation.spec.result_profiles)
    assert all(30 <= len(profile.advice) <= 60 for profile in generation.spec.result_profiles)


def test_preview_profile_missing_arrays_are_padded_before_assemble(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, PreviewIncompleteProfileLLM(), generation_mode="preview")

    assert len(generation.spec.result_profiles) == 6
    assert all(len(profile.why_you_match) >= 3 for profile in generation.spec.result_profiles)
    assert all(len(profile.strengths) >= 3 for profile in generation.spec.result_profiles)
    assert all(len(profile.blind_spots) >= 2 for profile in generation.spec.result_profiles)
    assert all(profile.metadata["preview_schema_safe"] is True for profile in generation.spec.result_profiles)


def test_final_mode_keeps_self_review_and_repair(monkeypatch) -> None:
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="deepseek-v4-pro", quiz_generation_max_tokens=None))
    llm = StagedFakeLLM(low_review_once=True)

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="final")

    assert "self_review" in llm.calls
    assert "repair" in llm.calls
    assert generation.metadata["generation_mode"] == "final"


def test_final_promotion_failure_degrades_instead_of_failing(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_preview_model="deepseek-v4-flash",
            quiz_final_model="deepseek-v4-pro",
            quiz_generation_max_tokens=None,
            deepseek_request_timeout_seconds=180,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
        ),
    )
    llm = FinalFailingPromotionLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "亲密关系"}, llm, generation_mode="final")

    assert generation.spec.xhs_promotion_package.title
    assert generation.metadata["generation_mode"] == "final"
    assert "promotion" in generation.metadata["degraded_stage"]
    assert "promotion" in llm.calls
    assert "self_review" in llm.calls


def test_final_plan_failure_degrades_instead_of_failing(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_preview_model="deepseek-v4-flash",
            quiz_final_model="deepseek-v4-pro",
            quiz_generation_max_tokens=None,
            deepseek_request_timeout_seconds=180,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
        ),
    )
    llm = FinalFailingPlanLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "亲密关系"}, llm, generation_mode="final")

    assert generation.spec.title
    assert "plan" in llm.calls
    assert "plan" in generation.metadata["degraded_stage"]
    assert generation.metadata["generation_mode"] == "final"


def test_final_topic_failure_degrades_instead_of_failing(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_preview_model="deepseek-v4-flash",
            quiz_final_model="deepseek-v4-pro",
            quiz_generation_max_tokens=None,
            deepseek_request_timeout_seconds=180,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
        ),
    )
    llm = FinalFailingTopicLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "亲密关系"}, llm, generation_mode="final")

    assert generation.spec.title
    assert "topic_strategist" in llm.calls
    assert "topic_strategist" in generation.metadata["degraded_stage"]
    assert generation.metadata["generation_mode"] == "final"


def test_final_self_review_failure_degrades_instead_of_failing(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_preview_model="deepseek-v4-flash",
            quiz_final_model="deepseek-v4-pro",
            quiz_generation_max_tokens=None,
            deepseek_request_timeout_seconds=180,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
        ),
    )
    llm = FinalFailingSelfReviewLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "亲密关系"}, llm, generation_mode="final")

    assert generation.spec.title
    assert "self_review" in llm.calls
    assert "self_review" in generation.metadata["degraded_stage"]
    assert generation.metadata["generation_mode"] == "final"
    assert generation.metadata["self_review_score"] is not None
    assert generation.metadata["final_quality_gate_warnings"]


def test_self_review_final_uses_bounded_timeout_and_no_retry(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(deepseek_request_timeout_seconds=180, llm_stage_timeout_seconds=91, llm_stage_max_retries=2),
    )

    assert quiz_product_generator._self_review_timeout_seconds("final") == 90
    assert quiz_product_generator._self_review_max_retries("final") == 0
    assert quiz_product_generator._self_review_timeout_seconds("preview") == 91
    assert quiz_product_generator._self_review_max_retries("preview") == 2


def test_self_review_uses_compact_review_payload() -> None:
    spec = _fallback_spec({"keyword": "亲密关系"})

    full_payload = json.dumps(spec.model_dump(), ensure_ascii=False)
    compact_payload = json.dumps(quiz_product_generator._compact_review_payload(spec), ensure_ascii=False)

    assert len(compact_payload) < len(full_payload)
    assert "score_ranges" not in compact_payload
    assert "result_mappings" not in compact_payload
    assert len(compact_payload) < 15000


def test_result_profile_timeout_and_retry_config_exists(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(result_profile_timeout_seconds=91, result_profile_max_retries=1, deepseek_request_timeout_seconds=180, deepseek_request_retry_count=4),
    )

    assert quiz_product_generator._profile_timeout_seconds("preview") == 91
    assert quiz_product_generator._profile_max_retries("preview") == 1
    assert quiz_product_generator._profile_max_retries("final") == 0


def test_degraded_profile_created_when_preview_profile_detail_fails(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    llm = PreviewFailingProfileLLM()

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="preview")

    assert len(generation.spec.result_profiles) == 6
    assert generation.spec.result_profiles[0].metadata["degraded_profile_detail"] is True
    assert any("result_profile detail failed" in str(metric) for metric in generation.metadata["stage_metrics"]) or "result_profiles" in llm.calls
    for profile in generation.spec.result_profiles:
        visible = profile.model_dump(exclude={"metadata"})
        _assert_no_internal_placeholder_terms(json.dumps(visible, ensure_ascii=False))


def test_degraded_questions_created_when_preview_question_generation_fails(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    artifacts = []

    generation = quiz_product_generator._generate_spec(
        {"keyword": "赛博精神签"},
        PreviewFailingQuestionLLM(),
        generation_mode="preview",
        artifact_callback=artifacts.append,
    )

    assert len(generation.spec.questions) == 15
    assert generation.spec.questions[0].model_dump().get("metadata", {}).get("degraded_questions") is True
    assert any(artifact["stage"] == "questions" and artifact["source"] == "degraded" for artifact in artifacts)
    assert generation.metadata["degraded"] is True
    assert "questions" in generation.metadata["degraded_stage"]
    assert all(set(option.scores).issubset(set(generation.spec.dimensions)) for question in generation.spec.questions for option in question.options)
    assert all(2 <= len(option.scores) <= 3 for question in generation.spec.questions for option in question.options)


def test_preview_degraded_output_assembles_into_valid_spec(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, PreviewFailingProfileLLM(), generation_mode="preview")

    assert isinstance(generation.spec, QuizProductSpec)
    assert len(generation.spec.questions) == 15
    assert len(generation.spec.result_profiles) == 6
    assert generation.metadata["degraded"] is True


def test_generation_records_artifacts_and_critics(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    artifacts = []

    generation = quiz_product_generator._generate_spec(
        {"keyword": "赛博精神签"},
        StagedFakeLLM(),
        generation_mode="preview",
        artifact_callback=artifacts.append,
    )

    stages = {artifact["stage"] for artifact in artifacts}
    assert {"topic_strategist", "plan", "result_blueprints", "questions", "result_profiles", "assemble", "programmatic_schema_critic"}.issubset(stages)
    assert "product_logic_critic" not in stages
    assert "safety_style_critic" not in stages
    assert artifacts[0]["raw_output_json"]
    assert artifacts[0]["normalized_json"]
    assert generation.metadata["artifacts"]


def test_generation_can_resume_from_successful_artifacts(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )
    first = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, StagedFakeLLM(), generation_mode="preview")

    class NoLLM(StagedFakeLLM):
        def generate_json(self, system_prompt, user_prompt, **kwargs):
            raise RuntimeError("should not call llm when artifacts can resume")

    resumed_artifacts = []
    second = quiz_product_generator._generate_spec(
        {"keyword": "赛博精神签"},
        NoLLM(),
        generation_mode="preview",
        resume_artifacts=first.metadata["artifacts"],
        artifact_callback=resumed_artifacts.append,
    )

    assert second.spec.title == first.spec.title
    assert any(artifact["source"] == "resumed" for artifact in resumed_artifacts)


def test_preview_stage_failure_degrades_instead_of_failing(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_generation_max_tokens=None,
            result_profile_timeout_seconds=90,
            result_profile_max_retries=1,
        ),
    )

    class PromotionFailLLM(StagedFakeLLM):
        def generate_json(self, system_prompt, user_prompt, **kwargs):
            if "阶段：promotion" in user_prompt:
                raise RuntimeError("promotion down")
            return super().generate_json(system_prompt, user_prompt, **kwargs)

    artifacts = []
    generation = quiz_product_generator._generate_spec(
        {"keyword": "赛博精神签"},
        PromotionFailLLM(),
        generation_mode="preview",
        artifact_callback=artifacts.append,
    )

    assert generation.spec.xhs_promotion_package.body_main
    assert any(artifact["stage"] == "promotion" and artifact["source"] == "degraded" for artifact in artifacts)


def test_duplicate_option_group_validation() -> None:
    spec = _valid_fake_quiz_spec()
    payload = spec.model_dump()
    payload["questions"][1]["options"] = payload["questions"][0]["options"]
    duplicate = QuizProductSpec.model_validate(payload)

    issues = quiz_product_generator._validate_quiz_quality(duplicate)

    assert any("duplicate option group" in issue for issue in issues)


def test_quiz_quality_rejects_survey_like_questions_without_scene_or_real_choices() -> None:
    spec = _valid_fake_quiz_spec()
    payload = spec.model_dump()
    payload["questions"][0]["question_text"] = "你有多容易回避冲突？"
    payload["questions"][0]["scenario"] = "评估你的回避水平"
    payload["questions"][0]["options"][0]["text"] = "非常符合"
    payload["questions"][0]["options"][1]["text"] = "比较符合"
    payload["questions"][0]["options"][2]["text"] = "不太符合"
    payload["questions"][0]["options"][3]["text"] = "完全不符合"
    survey_like = QuizProductSpec.model_validate(payload)

    issues = quiz_product_generator._validate_quiz_quality(survey_like)

    assert any("question too survey-like" in issue for issue in issues)
    assert any("question lacks concrete consumer scene cue" in issue for issue in issues)
    assert any("option text too scale-like" in issue for issue in issues)


def test_quiz_quality_rejects_low_taste_mashup_title() -> None:
    spec = _valid_fake_quiz_spec()
    payload = spec.model_dump()
    payload["title"] = "MBTI职场本命人格与赛博运势预言"
    payload["subtitle"] = "赛博运势预言"
    payload["product_title"] = "MBTI职场本命人格与赛博运势预言"
    low_taste = QuizProductSpec.model_validate(payload)

    issues = quiz_product_generator._validate_quiz_quality(low_taste)

    assert any("low quality title" in issue for issue in issues)
    assert any("weird workplace fortune mashup" in issue or "buzzword soup" in issue for issue in issues)


def test_self_review_low_score_triggers_repair(monkeypatch) -> None:
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="deepseek-v4-pro", quiz_generation_max_tokens=None))
    llm = StagedFakeLLM(low_review_once=True)

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="final")

    assert "repair" in llm.calls
    assert generation.metadata["repair_count"] == 1
    assert generation.metadata["self_review_score"] == 92


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("internet_sense_score", 70),
        ("fun_score", 70),
        ("shareability_score", 70),
        ("ai_taste_risk", 60),
    ],
)
def test_low_quality_subscores_trigger_repair(monkeypatch, key, value) -> None:
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="deepseek-v4-pro", quiz_generation_max_tokens=None))
    llm = StagedFakeLLM(low_review_once=True, low_score_key=key, low_score_value=value)

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="final")

    assert "repair" in llm.calls
    assert generation.metadata["repair_count"] == 1


def test_repair_is_limited_to_one_attempt_and_warns(monkeypatch) -> None:
    monkeypatch.setattr(quiz_product_generator, "get_settings", lambda: SimpleNamespace(quiz_generation_model="deepseek-v4-pro", quiz_generation_max_tokens=None))
    llm = StagedFakeLLM(low_review_once=True, low_score_key="quality_score", low_score_value=60)

    def always_low(system_prompt, user_prompt, **kwargs):
        result = StagedFakeLLM.generate_json(llm, system_prompt, user_prompt, **kwargs)
        if "自查完整 quiz product" in user_prompt:
            result["pass"] = False
            result["quality_score"] = 60
        return result

    llm.generate_json = always_low

    generation = quiz_product_generator._generate_spec({"keyword": "赛博精神签"}, llm, generation_mode="final")

    assert llm.calls.count("repair") == 1
    assert generation.metadata["repair_count"] == 1
    assert generation.metadata["final_quality_gate_warnings"]
    assert "final_quality_gate" in generation.metadata["degraded_stage"]


def test_final_repair_failure_degrades_instead_of_failing(monkeypatch) -> None:
    monkeypatch.setattr(
        quiz_product_generator,
        "get_settings",
        lambda: SimpleNamespace(
            quiz_generation_model="deepseek-v4-pro",
            deepseek_model_fast="deepseek-v4-flash",
            quiz_preview_model="deepseek-v4-flash",
            quiz_final_model="deepseek-v4-pro",
            quiz_generation_max_tokens=None,
            deepseek_request_timeout_seconds=180,
            llm_stage_timeout_seconds=90,
            llm_stage_max_retries=1,
        ),
    )
    llm = FinalFailingRepairLLM(low_review_once=True, low_score_key="quality_score", low_score_value=60)

    generation = quiz_product_generator._generate_spec({"keyword": "亲密关系"}, llm, generation_mode="final")

    assert "repair" in llm.calls
    assert generation.spec.title
    assert generation.metadata["repair_count"] == 1
    assert "repair" in generation.metadata["degraded_stage"]
    assert "final_quality_gate" in generation.metadata["degraded_stage"]
    assert generation.metadata["final_quality_gate_warnings"]


def test_seed_demo_use_llm_failure_does_not_fallback_without_flag(monkeypatch) -> None:
    db = {"hotspots": []}

    def fake_select(table, filters=None, limit=None, order="created_at.asc"):
        return list(db.get(table, []))[:limit] if limit else list(db.get(table, []))

    def fake_insert(table, rows):
        created = []
        for index, row in enumerate(rows, start=1):
            item = dict(row)
            item.setdefault("id", f"{table}-{index}")
            db.setdefault(table, []).append(item)
            created.append(item)
        return created

    def fail_generation(hotspot_id, **kwargs):
        assert kwargs["allow_fallback"] is False
        raise RuntimeError("llm down")

    monkeypatch.setattr(seed_demo_quiz, "select_rows", fake_select)
    monkeypatch.setattr(seed_demo_quiz, "insert_rows", fake_insert)
    monkeypatch.setattr(seed_demo_quiz, "generate_quiz_product_from_hotspot", fail_generation)

    with pytest.raises(RuntimeError, match="llm down"):
        seed_demo_quiz.seed_demo_quiz(use_llm=True)


def test_seed_demo_use_llm_allows_fallback_only_with_flag(monkeypatch) -> None:
    db = {"hotspots": [], "quiz_products": [], "quiz_questions": [], "quiz_access_codes": []}

    def fake_select(table, filters=None, limit=None, order="created_at.asc"):
        rows = list(db[table])
        return rows[:limit] if limit else rows

    def fake_insert(table, rows):
        created = []
        for index, row in enumerate(rows, start=len(db[table]) + 1):
            item = dict(row)
            item.setdefault("id", f"{table}-{index}")
            db[table].append(item)
            created.append(item)
        return created

    def fallback_generation(hotspot_id, **kwargs):
        assert kwargs["allow_fallback"] is True
        product = fake_insert("quiz_products", [{"id": "quiz-1", "slug": "fallback-quiz"}])[0]
        questions = [{"id": f"q-{index}", "quiz_product_id": "quiz-1"} for index in range(15)]
        metadata = {
            "used_llm": True,
            "used_fallback": True,
            "provider": "deepseek",
            "model": "v4pro",
            "elapsed_ms_total": 12,
            "prompt_chars_total": 100,
            "response_chars_total": 0,
            "token_usage_total": None,
            "fallback_reason": "RuntimeError: llm down",
        }
        product["generation_metadata"] = metadata
        return {"quiz_product": product, "questions": questions, "generation_metadata": metadata}

    monkeypatch.setattr(seed_demo_quiz, "select_rows", fake_select)
    monkeypatch.setattr(seed_demo_quiz, "insert_rows", fake_insert)
    monkeypatch.setattr(seed_demo_quiz, "generate_quiz_product_from_hotspot", fallback_generation)

    result = seed_demo_quiz.seed_demo_quiz(use_llm=True, allow_fallback=True)

    assert result["quiz_product_id"] == "quiz-1"
    assert result["slug"] == "fallback-quiz"
    assert result["used_llm"] is True
    assert result["used_fallback"] is True
    assert result["provider"] == "deepseek"
    assert result["model"] == "v4pro"


def test_unique_slug_falls_back_when_supabase_select_times_out(monkeypatch) -> None:
    def fail_select(*args, **kwargs):
        raise app_db.DatabaseError("Supabase select quiz_products timed out")

    monkeypatch.setattr(quiz_product_generator, "select_rows", fail_select)

    slug = quiz_product_generator._unique_slug("你的潜意识恋爱模式是什么")

    assert slug.startswith("你的潜意识恋爱模式是什么-")
    assert len(slug.rsplit("-", 1)[-1]) == 8


def test_seed_demo_use_llm_force_regenerate_calls_provider(monkeypatch) -> None:
    db = {"hotspots": [], "quiz_products": [], "quiz_questions": [], "quiz_access_codes": []}
    calls = []

    def fake_select(table, filters=None, limit=None, order="created_at.asc"):
        rows = list(db[table])
        for key, expression in (filters or {}).items():
            if expression.startswith("eq."):
                expected = expression[3:]
                rows = [row for row in rows if str(row.get(key)) == expected]
        return rows[:limit] if limit else rows

    def fake_insert(table, rows):
        created = []
        for index, row in enumerate(rows, start=len(db[table]) + 1):
            item = dict(row)
            item.setdefault("id", f"{table}-{index}")
            db[table].append(item)
            created.append(item)
        return created

    def llm_generation(hotspot_id, **kwargs):
        calls.append({"hotspot_id": hotspot_id, **kwargs})
        metadata = {
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "v4pro",
            "elapsed_ms_total": 21,
            "prompt_chars_total": 1234,
            "response_chars_total": 5678,
            "token_usage_total": 9012,
            "fallback_reason": None,
        }
        product = fake_insert("quiz_products", [{"slug": "llm-generated-quiz", "generation_metadata": metadata}])[0]
        questions = [{"id": f"q-{index}", "quiz_product_id": product["id"]} for index in range(15)]
        return {"quiz_product": product, "questions": questions, "generation_metadata": metadata}

    monkeypatch.setattr(seed_demo_quiz, "select_rows", fake_select)
    monkeypatch.setattr(seed_demo_quiz, "insert_rows", fake_insert)
    monkeypatch.setattr(seed_demo_quiz, "generate_quiz_product_from_hotspot", llm_generation)

    result = seed_demo_quiz.seed_demo_quiz(use_llm=True, force_regenerate=True)

    assert calls == [{"hotspot_id": "hotspots-1", "allow_fallback": False}]
    assert result["used_llm"] is True
    assert result["used_fallback"] is False
    assert result["provider"] == "deepseek"
    assert result["model"] == "v4pro"
    assert result["token_usage_total"] == 9012
    assert "force_regenerate" in result["stages_run"]


def test_seed_demo_existing_same_name_use_llm_does_not_bypass_provider(monkeypatch) -> None:
    existing_slug = seed_demo_quiz._slugify(seed_demo_quiz.load_demo_spec().title)
    db = {
        "hotspots": [{"id": "hotspot-1", "source": "demo", "keyword": "小红书关系人格演示"}],
        "quiz_products": [{"id": "old-quiz", "slug": existing_slug, "generation_metadata": {}}],
        "quiz_questions": [{"id": f"old-q-{index}", "quiz_product_id": "old-quiz"} for index in range(18)],
        "quiz_access_codes": [],
    }
    calls = []

    def fake_select(table, filters=None, limit=None, order="created_at.asc"):
        rows = list(db[table])
        for key, expression in (filters or {}).items():
            if expression.startswith("eq."):
                expected = expression[3:]
                rows = [row for row in rows if str(row.get(key)) == expected]
        return rows[:limit] if limit else rows

    def fake_insert(table, rows):
        created = []
        for index, row in enumerate(rows, start=len(db[table]) + 1):
            item = dict(row)
            item.setdefault("id", f"{table}-{index}")
            db[table].append(item)
            created.append(item)
        return created

    def llm_generation(hotspot_id, **kwargs):
        calls.append({"hotspot_id": hotspot_id, **kwargs})
        metadata = {
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "v4pro",
            "elapsed_ms_total": 30,
            "prompt_chars_total": 222,
            "response_chars_total": 333,
            "token_usage_total": 444,
            "fallback_reason": None,
        }
        product = fake_insert("quiz_products", [{"id": "new-quiz", "slug": "new-llm-quiz", "generation_metadata": metadata}])[0]
        questions = [{"id": f"new-q-{index}", "quiz_product_id": "new-quiz"} for index in range(15)]
        return {"quiz_product": product, "questions": questions, "generation_metadata": metadata}

    monkeypatch.setattr(seed_demo_quiz, "select_rows", fake_select)
    monkeypatch.setattr(seed_demo_quiz, "insert_rows", fake_insert)
    monkeypatch.setattr(seed_demo_quiz, "generate_quiz_product_from_hotspot", llm_generation)

    result = seed_demo_quiz.seed_demo_quiz(use_llm=True)

    assert calls == [{"hotspot_id": "hotspot-1", "allow_fallback": False}]
    assert result["quiz_product_id"] == "new-quiz"
    assert result["slug"] == "new-llm-quiz"
    assert result["used_llm"] is True
    assert result["model"] == "v4pro"


def test_seed_demo_local_hotspot_skips_supabase_hotspots_and_calls_provider(monkeypatch) -> None:
    db = {"quiz_products": [], "quiz_questions": [], "quiz_access_codes": []}
    calls = []

    def fake_select(table, filters=None, limit=None, order="created_at.asc"):
        assert table != "hotspots"
        rows = list(db[table])
        return rows[:limit] if limit else rows

    def fake_insert(table, rows):
        assert table != "hotspots"
        created = []
        for index, row in enumerate(rows, start=len(db[table]) + 1):
            item = dict(row)
            item.setdefault("id", f"{table}-{index}")
            db[table].append(item)
            created.append(item)
        return created

    def llm_generation(hotspot, **kwargs):
        calls.append({"hotspot": hotspot, **kwargs})
        metadata = {
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "v4pro",
            "elapsed_ms_total": 31,
            "prompt_chars_total": 222,
            "response_chars_total": 333,
            "token_usage_total": 444,
            "fallback_reason": None,
        }
        product = fake_insert("quiz_products", [{"id": "local-quiz", "slug": "local-llm-quiz", "generation_metadata": metadata}])[0]
        questions = [{"id": f"local-q-{index}", "quiz_product_id": "local-quiz"} for index in range(15)]
        return {"quiz_product": product, "questions": questions, "generation_metadata": metadata}

    monkeypatch.setattr(seed_demo_quiz, "select_rows", fake_select)
    monkeypatch.setattr(seed_demo_quiz, "insert_rows", fake_insert)
    monkeypatch.setattr(seed_demo_quiz, "generate_quiz_product_from_hotspot", llm_generation)

    result = seed_demo_quiz.seed_demo_quiz(use_llm=True, force_regenerate=True, local_hotspot=True)

    assert len(calls) == 1
    assert isinstance(calls[0]["hotspot"], dict)
    assert calls[0]["hotspot"]["source"] == "local"
    assert calls[0]["hotspot"]["recommended_test_type"]
    assert calls[0]["allow_fallback"] is False
    assert result["hotspot_source"] == "local"
    assert result["used_llm"] is True
    assert result["model"] == "v4pro"
    assert "local_hotspot" in result["stages_run"]
    assert "force_regenerate" in result["stages_run"]


def test_seed_three_local_hotspot_uses_three_local_domains(monkeypatch) -> None:
    calls = []

    def fake_seed_demo_quiz(**kwargs):
        calls.append(kwargs)
        return {
            "quiz_product_id": f"quiz-{len(calls)}",
            "slug": f"quiz-{len(calls)}",
            "access_code": kwargs["access_code_value"],
            "quiz_url": "http://demo.local/quiz/demo",
            "dashboard_url": "http://demo.local/dashboard",
            "hotspot_source": "local" if kwargs["local_hotspot"] else "supabase",
            "used_llm": kwargs["use_llm"],
            "used_fallback": False,
            "provider": "deepseek",
            "model": "v4pro",
            "generation_metadata": {},
            "stages_run": ["local_hotspot"],
            "elapsed_ms_total": None,
            "prompt_chars_total": None,
            "response_chars_total": None,
            "token_usage_total": None,
            "fulfillment_message": "ok",
        }

    monkeypatch.setattr(seed_three_demo_quizzes, "seed_demo_quiz", fake_seed_demo_quiz)

    results = seed_three_demo_quizzes.seed_three_demo_quizzes(
        base_url="http://demo.local",
        use_llm=True,
        force_regenerate=True,
        local_hotspot=True,
    )

    assert len(results) == 3
    assert all(call["local_hotspot"] is True for call in calls)
    assert [call["quiz_title"] for call in calls] == [
        "我在关系里的默认反应，可能很早就写好了",
        "如果狗狗会写日记，它会怎么描述你",
        "给你的精神状态抽一张赛博签",
    ]
    assert all(item["hotspot_source"] == "local" for item in results)


def test_seed_three_only_pet_generates_only_pet(monkeypatch) -> None:
    calls = []

    def fake_seed_demo_quiz(**kwargs):
        calls.append(kwargs)
        return {
            "quiz_product_id": "quiz-pet",
            "slug": "quiz-pet",
            "access_code": kwargs["access_code_value"],
            "quiz_url": "http://demo.local/quiz/pet",
            "dashboard_url": "http://demo.local/dashboard",
            "hotspot_source": "local",
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "deepseek-v4-pro",
            "generation_metadata": {},
            "stages_run": ["local_hotspot"],
            "elapsed_ms_total": None,
            "prompt_chars_total": None,
            "response_chars_total": None,
            "token_usage_total": None,
            "fulfillment_message": "ok",
        }

    monkeypatch.setattr(seed_three_demo_quizzes, "seed_demo_quiz", fake_seed_demo_quiz)

    results = seed_three_demo_quizzes.seed_three_demo_quizzes(only="pet", use_llm=True, local_hotspot=True)

    assert len(results) == 1
    assert results[0]["domain"] == "pet"
    assert calls[0]["quiz_title"] == "如果狗狗会写日记，它会怎么描述你"


def test_seed_three_continue_on_error_continues_later_items(monkeypatch) -> None:
    calls = []

    def fake_seed_demo_quiz(**kwargs):
        calls.append(kwargs["quiz_title"])
        if kwargs["quiz_title"] == "如果狗狗会写日记，它会怎么描述你":
            raise RuntimeError("pet failed")
        return {
            "quiz_product_id": f"quiz-{len(calls)}",
            "slug": f"quiz-{len(calls)}",
            "access_code": kwargs["access_code_value"],
            "quiz_url": "http://demo.local/quiz/demo",
            "dashboard_url": "http://demo.local/dashboard",
            "hotspot_source": "local",
            "used_llm": True,
            "used_fallback": False,
            "provider": "deepseek",
            "model": "deepseek-v4-pro",
            "generation_metadata": {},
            "stages_run": ["local_hotspot"],
            "elapsed_ms_total": None,
            "prompt_chars_total": None,
            "response_chars_total": None,
            "token_usage_total": None,
            "fulfillment_message": "ok",
        }

    monkeypatch.setattr(seed_three_demo_quizzes, "seed_demo_quiz", fake_seed_demo_quiz)

    results = seed_three_demo_quizzes.seed_three_demo_quizzes(continue_on_error=True, use_llm=True, local_hotspot=True)

    assert calls == [
        "我在关系里的默认反应，可能很早就写好了",
        "如果狗狗会写日记，它会怎么描述你",
        "给你的精神状态抽一张赛博签",
    ]
    assert len(results) == 3
    assert results[1]["ok"] is False
    assert results[1]["error"] == "pet failed"
    assert results[2]["domain"] == "cyber_fortune"


def test_quiz_submit_and_result_rendering_do_not_call_llm() -> None:
    submit_source = inspect.getsource(quiz_product_service.submit_quiz)
    result_source = inspect.getsource(quiz_product_service.get_result)
    render_source = inspect.getsource(quiz_pages.render_quiz_result)

    combined = submit_source + result_source + render_source
    assert "DeepSeekProvider" not in combined
    assert "generate_json" not in combined


def test_demo_fixture_matches_quiz_product_schema() -> None:
    payload = json.loads(Path("app/fixtures/demo_quiz_product.json").read_text(encoding="utf-8"))
    spec = QuizProductSpec.model_validate(payload)

    assert 15 <= len(spec.questions) <= 20
    assert 6 <= len(spec.result_profiles) <= 10
    assert len(spec.dimensions) == 6
    assert "测测" not in spec.title
    assert all(len(profile.detailed_description) >= 350 for profile in spec.result_profiles)
    assert all(set(profile.dimension_analysis) == set(spec.dimensions) for profile in spec.result_profiles)
    assert all(profile.share_text for profile in spec.result_profiles)
    assert spec.xhs_promotion_package.title


def test_three_demo_fixtures_match_quiz_product_schema() -> None:
    for item in seed_three_demo_quizzes.DEMO_QUIZZES:
        payload = json.loads(Path(item["fixture_path"]).read_text(encoding="utf-8"))
        spec = QuizProductSpec.model_validate(payload)

        assert 15 <= len(spec.questions) <= 20
        assert 6 <= len(spec.result_profiles) <= 10
        assert len(spec.dimensions) == 6
        assert "测测" not in spec.title
        assert all(len(question.options) >= 4 for question in spec.questions)
        assert all(set(profile.dimension_analysis) == set(spec.dimensions) for profile in spec.result_profiles)
        if spec.quiz_domain == "pet":
            assert any(profile.pet_inner_voice or profile.what_your_pet_wants_to_say for profile in spec.result_profiles)
        if spec.quiz_domain == "cyber_fortune":
            assert any(profile.cyber_oracle or profile.today_energy for profile in spec.result_profiles)
        promo = spec.xhs_promotion_package
        assert promo.title
        promo_text = " ".join([promo.title, promo.body_main, promo.link_hint])
        assert "快来测测" not in promo_text
        assert "巨准" not in promo_text


def test_seed_demo_quiz_dry_run_outputs_links() -> None:
    result = seed_demo_quiz.seed_demo_quiz(base_url="http://demo.local", dry_run=True)

    assert result["quiz_product_id"] == "dry-run"
    assert result["access_code"] == "DEMO2026"
    assert result["quiz_url"].startswith("http://demo.local/quiz/")
    assert result["dashboard_url"] == "http://demo.local/dashboard"
    assert "商品已发货" in result["fulfillment_message"]


def test_seed_three_demo_quizzes_dry_run_outputs_three_products() -> None:
    results = seed_three_demo_quizzes.seed_three_demo_quizzes(base_url="http://demo.local", dry_run=True)

    assert len(results) == 3
    assert {item["access_code"] for item in results} == {"FAMILY26", "DOGDIARY", "CYBER26"}
    assert all(item["quiz_url"].startswith("http://demo.local/quiz/") for item in results)
    assert all("fulfillment_message" in item for item in results)


def test_seed_demo_quiz_is_idempotent(monkeypatch) -> None:
    db = {"hotspots": [], "quiz_products": [], "quiz_questions": [], "quiz_access_codes": []}
    counters = {"hotspots": 0, "quiz_products": 0, "quiz_questions": 0, "quiz_access_codes": 0}

    def fake_select(table, filters=None, limit=None, order="created_at.asc"):
        rows = list(db[table])
        for key, expression in (filters or {}).items():
            if expression.startswith("eq."):
                expected = expression[3:]
                rows = [row for row in rows if str(row.get(key)) == expected]
        return rows[:limit] if limit else rows

    def fake_insert(table, rows):
        created = []
        for row in rows:
            counters[table] += 1
            item = dict(row)
            item.setdefault("id", f"{table}-{counters[table]}")
            db[table].append(item)
            created.append(item)
        return created

    monkeypatch.setattr(seed_demo_quiz, "select_rows", fake_select)
    monkeypatch.setattr(seed_demo_quiz, "insert_rows", fake_insert)

    first = seed_demo_quiz.seed_demo_quiz(base_url="http://demo.local")
    second = seed_demo_quiz.seed_demo_quiz(base_url="http://demo.local")

    assert {key: first[key] for key in ("quiz_product_id", "slug", "access_code", "quiz_url")} == {
        key: second[key] for key in ("quiz_product_id", "slug", "access_code", "quiz_url")
    }
    assert first["stages_run"] != second["stages_run"]
    assert len(db["hotspots"]) == 1
    assert len(db["quiz_products"]) == 1
    assert len(db["quiz_questions"]) == 18
    assert len(db["quiz_access_codes"]) == 1
