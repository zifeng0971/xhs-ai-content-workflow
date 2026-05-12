from app.models import MetricsInsertRequest
from app.services.metrics_service import calculate_content_score, calculate_rates


def test_metrics_rates_and_score() -> None:
    metrics = MetricsInsertRequest(
        content_id="content-1",
        views=1000,
        likes=50,
        saves=80,
        comments=20,
        follows=3,
        orders=2,
    )
    rates = calculate_rates(metrics)
    assert rates["like_rate"] == 0.05
    assert rates["save_rate"] == 0.08
    assert rates["comment_rate"] == 0.02
    assert rates["order_rate"] == 0.002
    assert rates["follow_rate"] == 0.003
    assert calculate_content_score(metrics) == 38.7


def test_metrics_views_zero_does_not_divide_by_zero() -> None:
    metrics = MetricsInsertRequest(content_id="content-1", views=0, likes=1)
    rates = calculate_rates(metrics)
    assert rates["like_rate"] == 1
    assert calculate_content_score(metrics) == 200
