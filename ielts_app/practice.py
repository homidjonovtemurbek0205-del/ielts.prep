import json
from pathlib import Path


PRACTICE_DATA = json.loads(
    (Path(__file__).resolve().parent / "practice_data.json").read_text(encoding="utf-8")
)
