"""一括バックアップ: 作品DBと生成画像を1つのzipにまとめる。

個人利用前提のローカルバックアップ用。zip内のパスはすべて相対パスにし、
DB内の画像パスも相対化してから入れる。設定ファイル（モデルへの絶対パスを
含む）は含めない。
"""

import json
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List

BACKUP_FORMAT_VERSION = 1
DB_ARCNAME = "data/manga.db"
MANIFEST_ARCNAME = "manifest.json"
README_ARCNAME = "README-backup.txt"

_SKIP_NAMES = {".DS_Store"}
_SKIP_DIRS = {"__pycache__", ".pytest_cache"}

_README = """完全ローカル漫画作成メーカー バックアップ

中身:
- data/manga.db : 作品データベース（SQLite）
- output/       : 生成画像
- manifest.json : バックアップの概要

復元手順:
1. アプリを停止する
2. zipを展開し、data/manga.db をプロジェクトの data/ へ上書きコピーする
3. output/ の中身をプロジェクトの output/ へコピーする
4. アプリを起動し、履歴から作品が開けることを確認する

注意:
- DB内の画像パスは相対パス（output/...）に変換して保存しています。
- 設定（モデルパス等）は含みません。復元先で設定画面から再指定してください。
"""


def _relative_image_path(raw: str, output_dir: Path) -> str:
    """絶対パスの画像パスを zip 内の相対パスへ変換する。"""
    if not raw:
        return raw
    path = Path(raw)
    if not path.is_absolute():
        return raw.replace("\\", "/")
    try:
        relative = path.resolve().relative_to(output_dir.resolve())
        return "output/" + relative.as_posix()
    except (ValueError, OSError):
        # output配下でない画像はファイル名だけ残し、絶対パスを漏らさない
        return "output/" + path.name


def _scrub_prefixes(value: str, prefixes: Iterable[str]) -> str:
    for prefix in prefixes:
        if prefix and prefix in value:
            value = value.replace(prefix + "/", "").replace(prefix, "")
    return value


def _sanitized_db_copy(database_path: Path, output_dir: Path, destination: Path) -> None:
    """SQLiteのバックアップ機能で整合性の取れた複製を作り、パスを相対化する。"""
    source = sqlite3.connect(str(database_path), timeout=30)
    try:
        copy = sqlite3.connect(str(destination))
        try:
            source.backup(copy)
            prefixes = sorted(
                {
                    str(output_dir.resolve()),
                    str(database_path.resolve().parent),
                    str(Path.home()),
                },
                key=len,
                reverse=True,
            )
            for table in ("pages", "panels"):
                try:
                    rows = copy.execute(
                        "SELECT id, image_path FROM {} WHERE image_path IS NOT NULL".format(table)
                    ).fetchall()
                except sqlite3.Error:
                    continue
                for row_id, image_path in rows:
                    copy.execute(
                        "UPDATE {} SET image_path = ? WHERE id = ?".format(table),
                        (_relative_image_path(image_path, output_dir), row_id),
                    )
            # エラーメッセージ等に紛れた絶対パスも落とす
            tables = [
                row[0]
                for row in copy.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            ]
            for table in tables:
                columns = [
                    row[1]
                    for row in copy.execute(
                        "PRAGMA table_info({})".format(table)
                    ).fetchall()
                    if (row[2] or "").upper() == "TEXT"
                ]
                for column in columns:
                    rows = copy.execute(
                        "SELECT rowid, {0} FROM {1} WHERE {0} LIKE '%/%'".format(
                            column, table
                        )
                    ).fetchall()
                    for rowid, value in rows:
                        if not isinstance(value, str):
                            continue
                        scrubbed = _scrub_prefixes(value, prefixes)
                        if scrubbed != value:
                            copy.execute(
                                "UPDATE {} SET {} = ? WHERE rowid = ?".format(
                                    table, column
                                ),
                                (scrubbed, rowid),
                            )
            copy.commit()
        finally:
            copy.close()
    finally:
        source.close()


def _image_files(output_dir: Path) -> List[Path]:
    if not output_dir.is_dir():
        return []
    files = []
    for path in sorted(output_dir.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name in _SKIP_NAMES:
            continue
        if any(part in _SKIP_DIRS for part in path.relative_to(output_dir).parts):
            continue
        files.append(path)
    return files


def create_backup_zip(
    database_path: Path, output_dir: Path, destination: Path
) -> Dict[str, object]:
    """DBと生成画像を destination のzipにまとめ、概要を返す。"""
    if not database_path.is_file():
        raise FileNotFoundError("Database not found: {}".format(database_path.name))
    destination.parent.mkdir(parents=True, exist_ok=True)
    images = _image_files(output_dir)
    image_bytes = sum(path.stat().st_size for path in images)

    with tempfile.TemporaryDirectory() as directory:
        db_copy = Path(directory) / "manga.db"
        _sanitized_db_copy(database_path, output_dir, db_copy)
        manifest = {
            "format_version": BACKUP_FORMAT_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": DB_ARCNAME,
            "image_count": len(images),
            "image_bytes": image_bytes,
            "includes_settings": False,
        }
        # 書き込み途中のzipを完成品と誤認しないよう、一時ファイル経由で置く
        temporary_zip = destination.with_suffix(destination.suffix + ".tmp")
        with zipfile.ZipFile(
            str(temporary_zip), "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            archive.write(str(db_copy), DB_ARCNAME)
            for path in images:
                arcname = "output/" + path.relative_to(output_dir).as_posix()
                archive.write(str(path), arcname)
            archive.writestr(
                MANIFEST_ARCNAME,
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
            archive.writestr(README_ARCNAME, _README)
        temporary_zip.replace(destination)

    return {
        "filename": destination.name,
        "image_count": len(images),
        "image_bytes": image_bytes,
        "backup_bytes": destination.stat().st_size,
    }
