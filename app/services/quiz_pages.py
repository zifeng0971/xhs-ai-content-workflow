from __future__ import annotations

import json
from html import escape
from typing import Any

from app.quiz_content_safety import sanitize_result_content


DISCLAIMER = "本测试仅供娱乐和自我探索参考，不构成心理诊断或专业咨询建议。"


def render_quiz_landing(quiz: dict[str, Any], error: str = "") -> str:
    return _page(
        quiz.get("title") or "心理测试",
        f"""
        <section class="hero landing-hero">
          <div class="eyebrow">XHS QUIZ PRODUCT</div>
          <h1>{escape(quiz.get("title") or "心理测试")}</h1>
          <p class="lead">{escape(quiz.get("subtitle") or "")}</p>
          <div class="panel landing-card">
            <label>验证码</label>
            <input id="access-code" autocomplete="one-time-code" placeholder="请输入发货验证码">
            <button class="primary" onclick="verifyCode()">开始测试</button>
            <p id="error" class="error">{escape(error)}</p>
          </div>
          <p class="muted disclaimer">{DISCLAIMER}</p>
        </section>
        <script>
        async function verifyCode() {{
          const code = document.getElementById('access-code').value.trim();
          const response = await fetch('/quiz/{escape(quiz["slug"])}/verify', {{
            method: 'POST',
            headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify({{access_code: code}})
          }});
          const body = await response.json();
          if (!response.ok || !body.ok) {{
            document.getElementById('error').textContent = body.error || '验证码无效';
            return;
          }}
          location.href = '/quiz/{escape(quiz["slug"])}/take?session_id=' + body.data.session_id;
        }}
        </script>
        """,
    )


def render_quiz_take(quiz: dict[str, Any], questions: list[dict[str, Any]], session_id: str) -> str:
    safe_questions = json.dumps(questions, ensure_ascii=False)
    return _page(
        quiz.get("title") or "开始测试",
        f"""
        <section>
          <div class="topbar">
            <span>{escape(quiz.get("title") or "开始测试")}</span>
            <strong id="step"></strong>
          </div>
          <h1>{escape(quiz.get("title") or "开始测试")}</h1>
          <p class="lead">{escape(quiz.get("subtitle") or "")}</p>
          <div class="progress"><span id="bar"></span></div>
          <div class="panel question-card">
            <h2 id="question"></h2>
            <div id="options" class="options"></div>
            <div class="actions">
              <button class="secondary" onclick="prevQuestion()">上一题</button>
              <button class="primary" onclick="nextQuestion()" id="next">下一题</button>
            </div>
            <div class="submit-status muted" id="submit-status"></div>
          </div>
        </section>
        <script>
        const questions = {safe_questions};
        const sessionId = {json.dumps(session_id)};
        let index = 0;
        let autoTimer = null;
        let isSubmitting = false;
        const answers = {{}};
        function render() {{
          const q = questions[index];
          document.getElementById('step').textContent = `${{index + 1}} / ${{questions.length}}`;
          document.getElementById('bar').style.width = `${{(index + 1) / questions.length * 100}}%`;
          document.getElementById('question').textContent = q.question_text;
          document.getElementById('options').innerHTML = (q.options_json || []).map(option => `
            <button class="option ${{answers[q.question_order] === option.label ? 'selected' : ''}}"
              onclick="choose(${{q.question_order}}, '${{option.label}}')">
              <span class="option-emoji">${{option.emoji || ''}}</span>
              <span class="option-copy"><strong>${{option.label}}</strong><em>${{option.text}}</em></span>
            </button>`).join('');
          document.getElementById('next').textContent = index === questions.length - 1 ? '提交结果' : '下一题';
        }}
        function choose(order, label) {{
          if (isSubmitting) return;
          answers[order] = label;
          render();
          clearTimeout(autoTimer);
          autoTimer = setTimeout(() => nextQuestion(true), index === questions.length - 1 ? 480 : 360);
        }}
        function prevQuestion() {{
          clearTimeout(autoTimer);
          document.getElementById('submit-status').textContent = '';
          if (index > 0) {{ index--; render(); }}
        }}
        async function nextQuestion(auto = false) {{
          clearTimeout(autoTimer);
          if (isSubmitting) return;
          if (!answers[questions[index].question_order]) return;
          if (index < questions.length - 1) {{ index++; render(); return; }}
          isSubmitting = true;
          document.getElementById('next').disabled = true;
          document.getElementById('submit-status').textContent = '正在计算你的结果...';
          const payload = Object.entries(answers).map(([order, label]) => ({{question_order: Number(order), label}}));
          const controller = new AbortController();
          const timeoutId = setTimeout(() => controller.abort(), 16000);
          try {{
            const response = await fetch('/quiz/{escape(quiz["slug"])}/submit', {{
              method: 'POST',
              headers: {{'Content-Type': 'application/json'}},
              body: JSON.stringify({{session_id: sessionId, answers: payload}}),
              signal: controller.signal
            }});
            let body = {{}};
            try {{
              body = await response.json();
            }} catch (parseError) {{
              body = {{ok: false, error: '服务返回异常，请再试一次。'}};
            }}
            if (response.ok && body.ok) {{
              location.href = '/quiz/result/' + sessionId;
              return;
            }}
            document.getElementById('submit-status').textContent = body.error || '提交失败，请再试一次。';
          }} catch (error) {{
            const message = error && error.name === 'AbortError'
              ? '计算结果超时，可能是网络或数据库响应慢。请点“提交结果”重试。'
              : '网络连接不稳定，结果还没有保存。请点“提交结果”重试。';
            document.getElementById('submit-status').textContent = message;
          }} finally {{
            clearTimeout(timeoutId);
            isSubmitting = false;
            document.getElementById('next').disabled = false;
          }}
        }}
        render();
        </script>
        """,
    )


def render_quiz_result(data: dict[str, Any]) -> str:
    quiz = data["quiz"]
    result = sanitize_result_content(data.get("result") or {})
    profile = result.get("matched_profile") or result.get("result_profile") or {}
    second_profile = result.get("second_best_profile") or {}
    scores = result.get("user_dimension_scores") or result.get("dimension_scores") or {}
    vector = profile.get("dimension_vector") or {}
    dimension_analysis = profile.get("dimension_analysis") or {}
    confidence = _confidence_label(str(result.get("match_confidence") or ""))
    similarity = _similarity_label(result.get("similarity_score") or result.get("similarity"))
    return _page(
        profile.get("name") or "测试结果",
        f"""
        <section class="result-page">
          <p class="muted">{escape(quiz.get("title") or "")}</p>
          <div class="result-card">
            <div class="eyebrow">RESULT CARD</div>
            <h1>{escape(profile.get("result_card_title") or profile.get("name") or "测试结果")}</h1>
            <h2>{escape(profile.get("name") or "")}</h2>
            <p class="subtitle">{escape(profile.get("subtitle") or "")}</p>
            <p class="one-liner">{escape(profile.get("one_liner") or profile.get("summary") or "")}</p>
            <div class="tags">{''.join(f"<span>{escape(str(tag))}</span>" for tag in profile.get("tags", []))}</div>
          </div>
          <div class="panel insight-card">
            <h2>你的核心模式</h2>
            <p>{escape(_core_pattern_sentence(profile, scores))}</p>
            <div class="insight-grid">
              <div><span>第一反应</span><strong>{escape(_top_dimension_label(scores))}</strong></div>
              <div><span>结果稳定度</span><strong>{escape(confidence)}</strong></div>
            </div>
          </div>
          <div class="panel radar-card">
            {_radar_svg(scores, vector)}
          </div>
          <div class="panel content-card">
            <h2>结果解读</h2>
            <p>{escape(profile.get("summary") or "")}</p>
            <p>{escape(profile.get("detailed_description") or "")}</p>
            <div class="metric-row">
              <div><span>匹配程度</span><strong>{escape(similarity)}</strong></div>
              <div><span>结果稳定度</span><strong>{escape(confidence)}</strong></div>
            </div>
            <p class="muted">第二接近画像：{escape(second_profile.get("name") or "暂无")}。如果两个画像接近，说明你最近的反应模式可能处在切换期。</p>
            <h2>维度解读</h2>
            {_render_dimension_analysis(dimension_analysis, scores)}
            {_render_domain_sections(profile)}
            <h2>你的使用说明书</h2>
            <h3>为什么是你</h3>
            {_render_bullets(profile.get("why_you_match") or [])}
            <h3>优势</h3>
            {_render_bullets(profile.get("strengths") or [])}
            <h3>盲区</h3>
            {_render_bullets(profile.get("blind_spots") or [])}
            <h3>建议</h3>
            <p>{escape(profile.get("advice") or "")}</p>
          </div>
          <p class="muted">{DISCLAIMER}</p>
        </section>
        """,
    )


def _radar_svg(scores: dict[str, float], vector: dict[str, float]) -> str:
    labels = _select_chart_dimensions(scores)
    if not labels:
        return "<p class='muted'>暂无雷达图数据</p>"
    center = 180
    radius = 112
    user_points = _polygon_points(labels, scores, center, radius)
    profile_points = _polygon_points(labels, vector, center, radius)
    axes = []
    rings = []
    import math

    for ratio in (0.25, 0.5, 0.75, 1):
        ring_scores = {label: ratio * 100 for label in labels}
        rings.append(f"<polygon points='{_polygon_points(labels, ring_scores, center, radius)}' fill='none' stroke='#e8dfee' stroke-width='1'/>")
    for i, label in enumerate(labels):
        angle = -math.pi / 2 + 2 * math.pi * i / len(labels)
        x = center + radius * math.cos(angle)
        y = center + radius * math.sin(angle)
        tx = center + (radius + 42) * math.cos(angle)
        ty = center + (radius + 24) * math.sin(angle)
        anchor = "middle"
        if math.cos(angle) > 0.35:
            anchor = "start"
        elif math.cos(angle) < -0.35:
            anchor = "end"
        axes.append(f"<line x1='{center}' y1='{center}' x2='{x:.1f}' y2='{y:.1f}' stroke='#ddd4e5'/>")
        axes.append(f"<text x='{tx:.1f}' y='{ty:.1f}' font-size='12' fill='#55485d' text-anchor='{anchor}'>{escape(label)}</text>")
    return (
        "<div class='legend'><span><i class='user'></i>你的得分</span><span><i class='profile'></i>匹配画像</span></div>"
        "<svg viewBox='0 0 360 330' role='img' aria-label='结果雷达图'>"
        "<defs><filter id='softShadow' x='-20%' y='-20%' width='140%' height='140%'><feDropShadow dx='0' dy='6' stdDeviation='8' flood-color='#b96b93' flood-opacity='.18'/></filter></defs>"
        + "".join(rings)
        + "".join(axes)
        + f"<polygon points='{profile_points}' fill='rgba(148, 103, 189, .18)' stroke='#9467bd' stroke-width='2'/>"
        + f"<polygon points='{user_points}' fill='rgba(236, 72, 153, .24)' stroke='#db2777' stroke-width='3' filter='url(#softShadow)'/>"
        + "</svg>"
    )


def _polygon_points(labels: list[str], values: dict[str, Any], center: int, radius: int) -> str:
    import math

    points = []
    for i, label in enumerate(labels):
        value = max(0, min(100, float(values.get(label) or 0))) / 100
        angle = -math.pi / 2 + 2 * math.pi * i / len(labels)
        points.append(f"{center + radius * value * math.cos(angle):.1f},{center + radius * value * math.sin(angle):.1f}")
    return " ".join(points)


def _render_bullets(items: list[Any]) -> str:
    if not items:
        return "<p class='muted'>暂无内容</p>"
    return "<ul class='bullets'>" + "".join(f"<li>{escape(str(item))}</li>" for item in items) + "</ul>"


def _render_chips(items: list[Any]) -> str:
    if not items:
        return "<p class='muted'>暂无内容</p>"
    return "<div class='chips'>" + "".join(f"<span>{escape(str(item))}</span>" for item in items) + "</div>"


def _render_domain_sections(profile: dict[str, Any]) -> str:
    sections: list[tuple[str, list[str]]] = []
    if profile.get("pet_inner_voice") or profile.get("what_your_pet_wants_to_say"):
        sections.append(
            (
                "它可能想对你说",
                [
                    str(profile.get("pet_inner_voice") or ""),
                    str(profile.get("what_your_pet_wants_to_say") or ""),
                    str(profile.get("owner_pet_dynamic") or ""),
                ],
            )
        )
    if profile.get("cyber_oracle") or profile.get("today_energy"):
        sections.append(
            (
                "今日精神签文",
                [
                    str(profile.get("cyber_oracle") or ""),
                    str(profile.get("today_energy") or ""),
                    f"宜：{profile.get('lucky_hint') or ''}",
                    f"忌：{profile.get('avoid_hint') or ''}",
                ],
            )
        )
    if profile.get("workplace_positioning"):
        sections.append(
            (
                "你的职场使用说明书",
                [
                    str(profile.get("workplace_positioning") or ""),
                    str(profile.get("collaboration_style") or ""),
                    str(profile.get("energy_drain_source") or ""),
                    str(profile.get("survival_manual") or ""),
                ],
            )
        )
    if profile.get("city_match_type"):
        sections.append(
            (
                "你的城市生活说明书",
                [
                    str(profile.get("city_match_type") or ""),
                    str(profile.get("life_rhythm") or ""),
                    str(profile.get("ideal_scene") or ""),
                    str(profile.get("unsuitable_city_traits") or ""),
                ],
            )
        )
    return "".join(f"<h2>{escape(title)}</h2>{_render_bullets([item for item in items if item])}" for title, items in sections)


def _render_dimension_analysis(analysis: dict[str, Any], scores: dict[str, float]) -> str:
    dimensions = _select_chart_dimensions(scores, limit=8)
    if not dimensions:
        return "<p class='muted'>暂无维度解读</p>"
    use_fallback = _analysis_looks_repeated(analysis, dimensions)
    rows = []
    for dimension in dimensions:
        text = "" if use_fallback else analysis.get(dimension) if isinstance(analysis, dict) else ""
        score = scores.get(dimension, 0)
        readable_text = str(text).strip() or _fallback_dimension_copy(str(dimension), float(score or 0))
        rows.append(
            "<div class='dimension-row'>"
            f"<div><strong>{escape(str(dimension))}</strong><span>{escape(_score_band(float(score or 0)))}</span></div>"
            f"<p>{escape(readable_text)}</p>"
            "</div>"
        )
    return "<div class='dimension-list'>" + "".join(rows) + "</div>"


def _analysis_looks_repeated(analysis: dict[str, Any], dimensions: list[str]) -> bool:
    if not isinstance(analysis, dict):
        return False
    texts = [str(analysis.get(dimension) or "").strip() for dimension in dimensions]
    non_empty = [text for text in texts if text]
    if len(non_empty) < 2:
        return False
    return len(set(non_empty)) <= max(1, len(non_empty) // 3)


def _select_chart_dimensions(scores: dict[str, Any], limit: int = 6) -> list[str]:
    seen: set[str] = set()
    labels: list[str] = []
    ordered = sorted(scores.items(), key=lambda item: float(item[1] or 0), reverse=True)
    for label, _ in ordered:
        clean = str(label).strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        labels.append(clean)
        if len(labels) >= limit:
            break
    return labels


def _confidence_label(value: str) -> str:
    labels = {
        "high": "很稳定",
        "medium": "较稳定",
        "exploratory": "探索型",
    }
    return labels.get(value, "探索型")


def _similarity_label(value: Any) -> str:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return "可参考"
    if score >= 0.95:
        return "很高"
    if score >= 0.85:
        return "较高"
    if score >= 0.7:
        return "中等"
    return "可参考"


def _top_dimension_label(scores: dict[str, Any]) -> str:
    dimensions = _select_chart_dimensions(scores, limit=1)
    return dimensions[0] if dimensions else "暂不明显"


def _core_pattern_sentence(profile: dict[str, Any], scores: dict[str, Any]) -> str:
    top_dimension = _top_dimension_label(scores)
    one_liner = str(profile.get("one_liner") or profile.get("summary") or "").strip()
    if one_liner:
        return one_liner
    if top_dimension != "暂不明显":
        return f"你的选择最集中在“{top_dimension}”，说明这更像你遇到压力时最容易启动的反应。"
    return "你的选择比较分散，这个结果更适合作为近期状态参考。"


def _fallback_dimension_copy(dimension: str, score: float) -> str:
    if score >= 75:
        return f"这个维度很突出，说明“{dimension}”是你当前反应模式里最容易被看见的一面。"
    if score >= 45:
        return f"这个维度处在中间区间，通常会被情境触发，不一定每次都出现。"
    return f"这个维度相对不明显，说明它不是你当下最常使用的应对方式。"


def _score_band(score: float) -> str:
    if score >= 75:
        return "高"
    if score >= 45:
        return "中"
    return "低"


def _page(title: str, body: str) -> str:
    return f"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: linear-gradient(160deg, #fff7fb 0%, #f4fbff 48%, #fffaf1 100%); color: #241825; }}
    section {{ max-width: 680px; margin: 0 auto; padding: 32px 16px 56px; }}
    .hero {{ min-height: 100vh; display: flex; flex-direction: column; justify-content: center; align-items: center; }}
    .landing-hero {{ text-align: center; padding: 28px 18px; background: radial-gradient(circle at 50% 0%, rgba(255,255,255,.82), rgba(255,255,255,0) 42%); }}
    .landing-hero h1 {{ max-width: 420px; font-size: 40px; line-height: 1.12; margin-left: auto; margin-right: auto; }}
    .landing-hero .lead {{ max-width: 420px; margin-left: auto; margin-right: auto; line-height: 1.85; }}
    .landing-card {{ width: 100%; max-width: 420px; margin-left: auto; margin-right: auto; text-align: center; }}
    .landing-card input {{ text-align: center; max-width: 340px; margin: 0 auto; display: block; }}
    .landing-card button {{ width: 100%; max-width: 340px; display: block; margin-left: auto; margin-right: auto; }}
    .disclaimer {{ max-width: 380px; opacity: .68; font-size: 12px; }}
    .eyebrow, .topbar {{ color: #9d174d; font-size: 12px; font-weight: 800; letter-spacing: 0; }}
    .topbar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px; }}
    h1 {{ font-size: 34px; line-height: 1.12; margin: 0 0 12px; }}
    h2 {{ font-size: 18px; margin: 24px 0 10px; }}
    p {{ line-height: 1.75; }}
    .lead {{ color: #5f4b5f; font-size: 16px; margin: 0 0 18px; }}
    .subtitle {{ color: #9d174d; font-weight: 700; margin: -4px 0 10px; }}
    .result-card {{ background: linear-gradient(135deg, #fff, #fff5fa); border: 1px solid #ead4e2; border-radius: 22px; padding: 24px; box-shadow: 0 20px 50px rgba(157, 23, 77, .12); margin-bottom: 18px; }}
    .result-card h2 {{ margin: 0 0 8px; color: #9d174d; }}
    .one-liner {{ font-size: 18px; line-height: 1.6; color: #3b263d; font-weight: 750; }}
    .panel {{ background: rgba(255,255,255,.86); border: 1px solid rgba(216, 180, 210, .65); border-radius: 18px; padding: 20px; margin: 18px 0; box-shadow: 0 18px 50px rgba(157, 23, 77, .09); backdrop-filter: blur(10px); }}
    .insight-card h2 {{ margin-top: 0; }}
    .insight-card p {{ font-size: 17px; color: #322337; margin-bottom: 16px; }}
    .insight-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
    .insight-grid div {{ background: #fff; border: 1px solid #ead4e2; border-radius: 14px; padding: 14px; }}
    .insight-grid span {{ display: block; color: #766676; font-size: 12px; margin-bottom: 6px; }}
    .insight-grid strong {{ color: #9d174d; font-size: 18px; line-height: 1.35; }}
    label {{ display: block; font-weight: 750; margin-bottom: 8px; }}
    input {{ width: 100%; padding: 15px 14px; border: 1px solid #e3c6d8; border-radius: 14px; font-size: 16px; background: white; }}
    button {{ border: 0; padding: 14px 18px; border-radius: 14px; cursor: pointer; margin-top: 12px; font-weight: 750; font-size: 15px; }}
    .primary {{ background: linear-gradient(135deg, #db2777, #7c3aed); color: white; box-shadow: 0 10px 24px rgba(219, 39, 119, .24); }}
    .secondary {{ background: #fff; color: #4a304f; border: 1px solid #e5cadd; }}
    .muted {{ color: #766676; font-size: 13px; }}
    .error {{ color: #b42318; }}
    .progress {{ height: 10px; background: rgba(255,255,255,.75); border: 1px solid #ead4e2; border-radius: 99px; overflow: hidden; margin: 18px 0; }}
    .progress span {{ display: block; height: 100%; background: linear-gradient(90deg, #fb7185, #8b5cf6); width: 0; transition: width .25s ease; }}
    .question-card h2 {{ font-size: 22px; line-height: 1.4; }}
    .options {{ display: grid; gap: 12px; }}
    .option {{ width: 100%; background: #fff; color: #2c2030; text-align: left; border: 1px solid #ead4e2; display: grid; grid-template-columns: 42px 1fr; gap: 10px; align-items: center; min-height: 74px; }}
    .option.selected {{ border-color: #db2777; box-shadow: 0 0 0 3px rgba(219,39,119,.12); background: #fff5fa; }}
    .option-emoji {{ font-size: 24px; text-align: center; }}
    .option-copy strong {{ display: block; color: #9d174d; margin-bottom: 3px; }}
    .option-copy em {{ font-style: normal; line-height: 1.5; }}
    .actions {{ display: flex; justify-content: space-between; gap: 12px; }}
    .actions button {{ flex: 1; }}
    button:disabled {{ opacity: .62; cursor: wait; }}
    .submit-status {{ min-height: 20px; margin-top: 12px; text-align: center; }}
    .tags span, .chips span {{ display: inline-block; background: white; border: 1px solid #ead4e2; padding: 7px 11px; border-radius: 99px; margin: 0 7px 7px 0; font-size: 13px; color: #713f63; }}
    .legend {{ display: flex; justify-content: center; gap: 16px; margin-bottom: 6px; color: #5f4b5f; font-size: 13px; }}
    .legend i {{ display: inline-block; width: 10px; height: 10px; border-radius: 99px; margin-right: 6px; }}
    .legend .user {{ background: #db2777; }}
    .legend .profile {{ background: #9467bd; }}
    svg {{ width: 100%; max-width: 460px; display: block; margin: 0 auto; }}
    .metric-row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 18px 0; }}
    .metric-row div {{ background: #fff6fb; border: 1px solid #ead4e2; border-radius: 14px; padding: 14px; }}
    .metric-row span {{ display: block; color: #766676; font-size: 12px; }}
    .metric-row strong {{ display: block; color: #9d174d; font-size: 22px; margin-top: 4px; }}
    .bullets {{ padding-left: 20px; line-height: 1.75; }}
    .dimension-list {{ display: grid; gap: 12px; }}
    .dimension-row {{ border: 1px solid #ead4e2; border-radius: 14px; padding: 14px; background: #fff; }}
    .dimension-row div {{ display: flex; justify-content: space-between; color: #9d174d; }}
    .dimension-row p {{ margin: 8px 0 0; }}
    .share-box {{ background: #fff6fb; border: 1px dashed #db2777; border-radius: 14px; padding: 14px; line-height: 1.7; }}
    .share-box.caption {{ margin-top: 10px; background: #f8fbff; border-color: #8b5cf6; }}
    @media (max-width: 420px) {{
      section {{ padding-left: 14px; padding-right: 14px; }}
      h1 {{ font-size: 30px; }}
      .panel {{ padding: 16px; border-radius: 16px; }}
      .metric-row {{ grid-template-columns: 1fr; }}
      .insight-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>{body}</body>
</html>
"""
