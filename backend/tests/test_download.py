from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi import HTTPException

from backend.app import main
from backend.app.db import Database


def test_download_page_returns_png_attachment(monkeypatch):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        database = Database(root / "manga.db")
        work = database.create_work(
            "genre=日常",
            {"genre": "日常", "synopsis": "テスト", "characters": []},
        )
        image_path = root / "page.png"
        image_path.write_bytes(b"png data")
        database.save_page(work["id"], 1, "4-grid", str(image_path))
        monkeypatch.setattr(main, "database", database)

        response = main.download_layout_image(work["id"], 1)

        assert response.path == str(image_path)
        assert response.media_type == "image/png"
        assert response.headers["content-disposition"] == (
            'attachment; filename="manga-page-1.png"'
        )


@pytest.mark.parametrize("page_exists,image_exists", [(False, False), (True, False)])
def test_download_page_returns_not_found_for_missing_page_or_image(
    monkeypatch, page_exists, image_exists
):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        database = Database(root / "manga.db")
        work = database.create_work(
            "genre=日常",
            {"genre": "日常", "synopsis": "テスト", "characters": []},
        )
        image_path = root / "missing.png"
        if page_exists:
            database.save_page(work["id"], 1, "4-grid", str(image_path))
        monkeypatch.setattr(main, "database", database)

        with pytest.raises(HTTPException) as error:
            main.download_layout_image(work["id"], 1)

        assert error.value.status_code == 404
