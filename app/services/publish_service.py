from __future__ import annotations

from typing import Any

from app.db import select_rows


def get_ready_publish_packages(limit: int = 5) -> list[dict[str, Any]]:
    packages = select_rows("content_packages", filters={"status": "eq.asset_created"}, limit=limit)
    ready: list[dict[str, Any]] = []
    for package in packages:
        assets = select_rows("assets", filters={"content_package_id": f"eq.{package['id']}"}, limit=10)
        ready.append(build_publish_package(package, assets))
    return ready


def build_publish_package(package: dict[str, Any], assets: list[dict[str, Any]]) -> dict[str, Any]:
    asset_urls = [
        asset.get("image_url") or asset.get("remote_url") or asset.get("local_path")
        for asset in assets
        if asset.get("image_url") or asset.get("remote_url") or asset.get("local_path")
    ]
    return {
        "content_package_id": package.get("id"),
        "title": package.get("title"),
        "caption": package.get("caption"),
        "hashtags": package.get("hashtags"),
        "cta": package.get("cta"),
        "assets": assets,
        "asset_urls": asset_urls,
        "manual_publish_required": True,
    }
