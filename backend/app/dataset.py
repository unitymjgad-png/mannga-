import csv
import json
from pathlib import Path
from typing import Iterable, Dict


FIELDNAMES = ["prompt", "completion"]


def scenario_completion(scenario: Dict) -> str:
    return json.dumps(scenario, ensure_ascii=False, separators=(",", ":"))


def export_adaption_csv(
    works: Iterable[Dict],
    output_path: Path,
) -> Dict:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    row_count = 0
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
        writer.writeheader()
        for work in works:
            prompt = work.get("prompt")
            scenario = work.get("scenario_json")
            if not prompt or not isinstance(scenario, dict):
                continue
            writer.writerow(
                {
                    "prompt": prompt,
                    "completion": scenario_completion(scenario),
                }
            )
            row_count += 1
    return {
        "path": str(output_path),
        "row_count": row_count,
        "fieldnames": FIELDNAMES,
    }
