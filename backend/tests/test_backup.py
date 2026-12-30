import json
import sqlite3
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi import HTTPException

from backend.app import main
from backend.app.backup import create_backup_zip
from backend.app.db import Database


def _make_workspace(root: Path):
    data_dir = root / "data"
    output_dir = root / "output"
    database = Database(data_dir / "manga.db")
    work = database.create_work(
        "genre=日常",
        {"genre": "日常", "synopsis": "テスト", "characters": []},
    )
    page_image = output_dir / "works" / work["id"] / "page-1.png"
    page_image.parent.mkdir(parents=True)
    page_image.write_bytes(b"page png")
    panel_image = output_dir / "works" / work["id"] / "panel-1.png"
    panel_image.write_bytes(b"panel png")
    (output_dir / ".DS_Store").write_bytes(b"junk")
    database.save_page(work["id"], 1, "4-grid", str(page_image))
    database.save_panel(work["id"], 1, "prompt", 42, str(panel_image))
    return data_dir, output_dir, database, work


def test_create_backup_zip_contains_db_images_and_manifest():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        data_dir, output_dir, _database, work = _make_workspace(root)
        destination = data_dir / "manga-backup.zip"

        result = create_backup_zip(data_dir / "manga.db", output_dir, destination)

        assert result["filename"] == "manga-backup.zip"
        assert result["image_count"] == 2
        assert result["backup_bytes"] == destination.stat().st_size
        with zipfile.ZipFile(destination) as archive:
            names = archive.namelist()
            assert "data/manga.db" in names
            assert "manifest.json" in names
            assert "README-backup.txt" in names
            assert "output/works/{}/page-1.png".format(work["id"]) in names
            assert "output/works/{}/panel-1.png".format(work["id"]) in names
            assert not any(name.endswith(".DS_Store") for name in names)
            # zip内のパスはすべて相対パス
            assert not any(name.startswith("/") for name in names)
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["image_count"] == 2
            assert manifest["includes_settings"] is False
            assert str(root) not in archive.read("manifest.json").decode("utf-8")
            assert str(root) not in archive.read("README-backup.txt").decode("utf-8")
            extracted_db = root / "extracted.db"
            extracted_db.write_bytes(archive.read("data/manga.db"))
        connection = sqlite3.connect(str(extracted_db))
        try:
            page_path = connection.execute(
                "SELECT image_path FROM pages"
            ).fetchone()[0]
            panel_path = connection.execute(
                "SELECT image_path FROM panels"
            ).fetchone()[0]
        finally:
            connection.close()
        # DB内の画像パスも絶対パスを含まない相対パスになっている
        assert page_path == "output/works/{}/page-1.png".format(work["id"])
        assert panel_path == "output/works/{}/panel-1.png".format(work["id"])
        assert str(root) not in page_path


def test_create_backup_zip_without_output_dir_still_backs_up_db():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        data_dir = root / "data"
        Database(data_dir / "manga.db")

        result = create_backup_zip(
            data_dir / "manga.db", root / "output", data_dir / "manga-backup.zip"
        )

        assert result["image_count"] == 0
        with zipfile.ZipFile(data_dir / "manga-backup.zip") as archive:
            assert "data/manga.db" in archive.namelist()


def test_create_backup_zip_missing_database_raises():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        with pytest.raises(FileNotFoundError):
            create_backup_zip(
                root / "data" / "manga.db",
                root / "output",
                root / "data" / "manga-backup.zip",
            )


def test_backup_export_and_download_api(monkeypatch):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        data_dir, output_dir, database, _work = _make_workspace(root)
        monkeypatch.setattr(main, "DATA_DIR", data_dir)
        monkeypatch.setattr(main, "DATABASE_PATH", data_dir / "manga.db")
        monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
        monkeypatch.setattr(main, "database", database)

        with pytest.raises(HTTPException) as error:
            main.download_backup()
        assert error.value.status_code == 404

        result = main.export_backup()
        assert result["image_count"] == 2

        response = main.download_backup()
        assert response.path == str(data_dir / "manga-backup.zip")
        assert response.media_type == "application/zip"
        assert response.headers["content-disposition"] == (
            'attachment; filename="manga-backup.zip"'
        )
