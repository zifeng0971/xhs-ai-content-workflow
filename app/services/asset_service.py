from __future__ import annotations

import textwrap
import uuid
import warnings
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.config import get_settings
from app.db import insert_rows, select_rows, update_row
from app.providers.image_base import ImageProvider
from app.providers.mock_image import MockImageProvider
from app.providers.nano_banana import NanoBananaProvider
from app.providers.openai_image import OpenAIImageProvider
from app.providers.storage_factory import get_storage_provider
from app.providers.storage_base import StorageProvider


def get_image_provider() -> ImageProvider:
    settings = get_settings()
    provider = settings.image_provider.lower()
    if provider == "mock":
        return MockImageProvider()
    if provider == "openai":
        return OpenAIImageProvider(settings)
    if provider in {"nano_banana", "nanobanana"}:
        return NanoBananaProvider(settings)
    raise RuntimeError(f"Unsupported IMAGE_PROVIDER: {settings.image_provider}")


def _load_font(size: int) -> ImageFont.ImageFont:
    settings = get_settings()
    if settings.font_path and Path(settings.font_path).exists():
        return ImageFont.truetype(settings.font_path, size=size)
    warnings.warn("FONT_PATH is not configured or does not exist; using PIL default font.", RuntimeWarning)
    return ImageFont.load_default()


def _draw_wrapped(draw: ImageDraw.ImageDraw, text: str, xy: tuple[int, int], font: ImageFont.ImageFont, fill: str, width: int) -> int:
    lines: list[str] = []
    for paragraph in text.splitlines() or [text]:
        lines.extend(textwrap.wrap(paragraph, width=width, break_long_words=True) or [""])
    x, y = xy
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        bbox = draw.textbbox((x, y), line, font=font)
        y += bbox[3] - bbox[1] + 18
    return y


def create_cover_image(
    background_path: str,
    output_path: str,
    main_title: str,
    subtitle: str,
    template_style: str = "love",
) -> str:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    image = Image.open(background_path).convert("RGB").resize((1024, 1536))
    overlay = Image.new("RGBA", image.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle((96, 260, 928, 1080), radius=48, fill=(255, 255, 255, 188))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)
    main_font = _load_font(74)
    sub_font = _load_font(38)
    y = _draw_wrapped(draw, main_title, (150, 360), main_font, "#262220", 11)
    _draw_wrapped(draw, subtitle, (150, y + 50), sub_font, "#5F5652", 18)
    image.save(output, quality=94)
    return str(output)


def generate_cover_assets(
    limit: int = 3,
    image_provider: ImageProvider | None = None,
    storage_provider: StorageProvider | None = None,
    force: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    image_provider = image_provider or get_image_provider()
    storage_provider = storage_provider or get_storage_provider()
    packages = select_rows("content_packages", filters={"status": "eq.approved_for_asset"}, limit=limit)
    errors: list[dict[str, Any]] = []
    generated_count = 0
    reused_count = 0
    skipped_count = 0
    processed_count = 0

    for package in packages:
        content_id = package.get("id")
        if not content_id:
            skipped_count += 1
            continue
        try:
            existing_cover_assets = [
                asset
                for asset in select_rows("assets", filters={"content_package_id": f"eq.{content_id}"}, limit=10)
                if asset.get("asset_type") == "cover" and asset.get("status") == "created"
            ]
            if existing_cover_assets and not force:
                update_row("content_packages", content_id, {"status": "asset_created"})
                reused_count += 1
                processed_count += 1
                continue

            asset_id = str(uuid.uuid4())
            cover_text = package.get("cover_text") or {}
            main_title = cover_text.get("main") or package.get("title") or "心理测试"
            subtitle = cover_text.get("sub") or "轻松探索你的内在模式"
            work_dir = Path(settings.local_storage_dir) / "generated" / asset_id
            background_path = work_dir / "background.png"
            output_path = work_dir / "cover.png"
            prompt = f"小红书心理测试封面背景，柔和、干净、适合文字排版：{main_title}"
            image_provider.generate_background(prompt, str(background_path))
            create_cover_image(str(background_path), str(output_path), main_title, subtitle)
            image_url = storage_provider.save_file(str(output_path), f"covers/{asset_id}.png")
            insert_rows(
                "assets",
                [
                    {
                        "id": asset_id,
                        "content_package_id": content_id,
                        "asset_type": "cover",
                        "provider": settings.image_provider,
                        "prompt": prompt,
                        "local_path": image_url if image_url.startswith("/storage/") else None,
                        "remote_url": image_url if image_url.startswith("http") else None,
                        "image_url": image_url,
                        "status": "created",
                    }
                ],
            )
            update_row("content_packages", content_id, {"status": "asset_created"})
            generated_count += 1
            processed_count += 1
        except Exception as exc:
            errors.append({"content_package_id": package.get("id"), "error": str(exc)})

    return {
        "processed": processed_count,
        "created": generated_count,
        "generated": generated_count,
        "reused": reused_count,
        "skipped": skipped_count,
        "errors": errors,
    }
