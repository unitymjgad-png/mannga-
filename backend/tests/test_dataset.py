import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.dataset import export_adaption_csv


def test_export_adaption_csv():
    works = [
        {
            "prompt": "ジャンル=コメディ",
            "scenario_json": {
                "title": "テスト",
                "pages": [{"panels": [{"scene": "玄関"}]}],
            },
        },
        {"prompt": "未保存", "scenario_json": None},
    ]
    with TemporaryDirectory() as directory:
        output = Path(directory) / "dataset.csv"
        result = export_adaption_csv(works, output)

        assert result["row_count"] == 1
        with output.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert rows[0]["prompt"] == "ジャンル=コメディ"
        assert '"title":"テスト"' in rows[0]["completion"]
