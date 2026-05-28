from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path


DEFAULT_KEYWORDS = ["恋爱测试", "MBTI", "原生家庭", "职场人格", "宠物人格", "两性关系"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run MediaCrawler XHS search collection.")
    parser.add_argument("--keywords", default=",".join(DEFAULT_KEYWORDS), help="Comma-separated XHS keywords.")
    parser.add_argument("--project-dir", default=os.getenv("MEDIACRAWLER_PROJECT_DIR", "external/MediaCrawler"))
    parser.add_argument("--output-dir", default=os.getenv("MEDIACRAWLER_OUTPUT_DIR", "data/mediacrawler/xhs"))
    parser.add_argument("--max-items", type=int, default=int(os.getenv("MEDIACRAWLER_MAX_ITEMS", "30")))
    parser.add_argument("--login-type", default=os.getenv("MEDIACRAWLER_LOGIN_TYPE", "qrcode"))
    parser.add_argument("--save-option", default=os.getenv("MEDIACRAWLER_SAVE_OPTION", "json"))
    parser.add_argument("--headless", default="false")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if shutil.which("uv") is None:
        print("uv is not installed or not on PATH. Install uv first, then run this script again.")
        return 2

    project_dir = Path(args.project_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if not (project_dir / "main.py").exists():
        print(f"MediaCrawler not found at {project_dir}. Expected main.py.")
        return 2

    command = [
        "uv",
        "run",
        "main.py",
        "--platform",
        "xhs",
        "--lt",
        args.login_type,
        "--type",
        "search",
        "--keywords",
        args.keywords,
        "--save_data_option",
        args.save_option,
        "--save_data_path",
        str(output_dir.resolve()),
        "--headless",
        args.headless,
        "--get_comment",
        "false",
        "--get_sub_comment",
        "false",
    ]
    print("Running:", " ".join(command))
    print("If QR login, captcha, or risk-control appears, complete it manually in the browser window.")
    return subprocess.call(command, cwd=project_dir)


if __name__ == "__main__":
    raise SystemExit(main())
