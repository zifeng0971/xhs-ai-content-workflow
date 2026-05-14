from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services.asset_service import generate_cover_assets


class FakeImageProvider:
    def __init__(self) -> None:
        self.calls = 0

    def generate_background(self, prompt: str, output_path: str) -> str:
        self.calls += 1
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"fake")
        return output_path


class FakeStorageProvider:
    def save_file(self, local_path: str, storage_path: str) -> str:
        return f"/storage/{storage_path}"


def test_generate_cover_assets_reuses_existing_cover(monkeypatch) -> None:
    image_provider = FakeImageProvider()
    updates: list[tuple[str, str, dict[str, Any]]] = []
    inserts: list[list[dict[str, Any]]] = []

    def fake_select_rows(table: str, filters: dict[str, str] | None = None, limit: int | None = None, order: str = "created_at.asc"):
        if table == "content_packages":
            return [{"id": "content-1", "title": "恋爱测试", "cover_text": {"main": "恋爱测试"}}]
        if table == "assets":
            return [{"id": "asset-1", "content_package_id": "content-1", "asset_type": "cover", "status": "created"}]
        return []

    monkeypatch.setattr("app.services.asset_service.select_rows", fake_select_rows)
    monkeypatch.setattr("app.services.asset_service.insert_rows", lambda table, rows: inserts.append(rows) or rows)
    monkeypatch.setattr("app.services.asset_service.update_row", lambda table, row_id, values: updates.append((table, row_id, values)) or [])

    result = generate_cover_assets(limit=1, image_provider=image_provider, storage_provider=FakeStorageProvider())

    assert result["generated"] == 0
    assert result["created"] == 0
    assert result["reused"] == 1
    assert result["skipped"] == 0
    assert image_provider.calls == 0
    assert inserts == []
    assert updates == [("content_packages", "content-1", {"status": "asset_created"})]


def test_generate_cover_assets_force_regenerates_existing_cover(monkeypatch) -> None:
    image_provider = FakeImageProvider()
    inserted_rows: list[dict[str, Any]] = []

    def fake_select_rows(table: str, filters: dict[str, str] | None = None, limit: int | None = None, order: str = "created_at.asc"):
        if table == "content_packages":
            return [{"id": "content-1", "title": "恋爱测试", "cover_text": {"main": "恋爱测试", "sub": "关系模式"}}]
        if table == "assets":
            return [{"id": "asset-1", "content_package_id": "content-1", "asset_type": "cover", "status": "created"}]
        return []

    monkeypatch.setattr("app.services.asset_service.select_rows", fake_select_rows)
    monkeypatch.setattr("app.services.asset_service.create_cover_image", lambda *args, **kwargs: args[1])
    monkeypatch.setattr(
        "app.services.asset_service.insert_rows",
        lambda table, rows: inserted_rows.extend(rows) or rows,
    )
    monkeypatch.setattr("app.services.asset_service.update_row", lambda *args, **kwargs: [])

    result = generate_cover_assets(
        limit=1,
        image_provider=image_provider,
        storage_provider=FakeStorageProvider(),
        force=True,
    )

    assert result["generated"] == 1
    assert result["created"] == 1
    assert result["reused"] == 0
    assert image_provider.calls == 1
    assert len(inserted_rows) == 1
    assert inserted_rows[0]["content_package_id"] == "content-1"
    assert inserted_rows[0]["asset_type"] == "cover"
