from app.compliance import REQUIRED_DISCLAIMER, check_forbidden_words


def test_forbidden_words_ignore_required_disclaimer() -> None:
    assert check_forbidden_words(REQUIRED_DISCLAIMER) == []


def test_forbidden_words_detect_real_risk() -> None:
    assert "治疗" in check_forbidden_words("这个测试不能承诺治疗效果")
