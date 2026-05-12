from app.models import ContentPackage, TestQuestion, TestResult
from app.scoring import estimate_content_quality


def test_estimate_content_quality_happy_path() -> None:
    package = ContentPackage(
        topic="关系测试",
        titles=["a", "b", "c"],
        cover_text={"main": "main", "sub": "sub"},
        questions=[
            TestQuestion(
                question=f"q{i}",
                options={"A": "a", "B": "b", "C": "c", "D": "d"},
                scoring={"A": "t1", "B": "t2", "C": "t3", "D": "t4"},
            )
            for i in range(8)
        ],
        results=[
            TestResult(type=f"t{i}", summary="s", free_version="f", paid_version="p", advice="a")
            for i in range(4)
        ],
        caption="caption",
        hashtags=["#test"],
        cta="cta",
        compliance_note="本测试仅供娱乐和自我探索参考，不构成心理诊断或专业咨询建议。",
    )
    assert estimate_content_quality(package) == 100.0
