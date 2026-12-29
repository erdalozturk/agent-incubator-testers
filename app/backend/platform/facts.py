"""The runtime and bundled client read the same versioned facts."""
import json
from pathlib import Path

SHARED = Path(__file__).resolve().parents[2] / "shared"


def load(name: str):
    return json.loads((SHARED / (name + ".json")).read_text(encoding="utf-8"))
