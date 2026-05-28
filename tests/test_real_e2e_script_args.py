from __future__ import annotations

from scripts.run_real_e2e_trial import build_parser


def test_real_e2e_parser_supports_resume_and_skip_flags() -> None:
    args = build_parser().parse_args(
        ["--yes-call-real-api", "--resume", "--skip-collection", "--skip-llm", "--limit", "3"]
    )

    assert args.yes_call_real_api is True
    assert args.resume is True
    assert args.skip_collection is True
    assert args.skip_llm is True
    assert args.limit == 3


def test_real_e2e_parser_defaults_to_no_real_api_confirmation() -> None:
    args = build_parser().parse_args([])

    assert args.yes_call_real_api is False
    assert args.resume is False
    assert args.skip_collection is False
    assert args.skip_llm is False
    assert args.limit == 3
