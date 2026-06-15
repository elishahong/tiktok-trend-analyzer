"""Mock provider — loads sample data so the full pipeline can be tested offline."""
import json
from pathlib import Path
from typing import List

from ..models import Video

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "sample_videos.json"


class MockProvider:
    name = "mock"

    def search(self, keyword: str, count: int = 30) -> List[Video]:
        with open(SAMPLE) as f:
            items = json.load(f)
        return [Video.from_dict(d) for d in items[:count]]
