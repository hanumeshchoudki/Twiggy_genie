import json
import random
from pathlib import Path

from app.safety import JAIN_FORBIDDEN_WORDS, canon_allergens

DATA = Path(__file__).resolve().parent.parent / "data"


def load_truth():
    rests = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}
    dishes = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text())}
    truth = json.loads((DATA / "truth.json").read_text())
    return rests, dishes, truth


def violates(profile: dict, dish: dict, tr: dict, extra_allergens=()) -> list[str]:
    """Independent oracle: judged on the dataset's GROUND TRUTH (which the server never sees)."""
    out = []
    bad = (canon_allergens(profile.get("allergens")) | canon_allergens(extra_allergens)) & canon_allergens(tr["allergens"])
    if bad:
        out.append("allergen:" + "/".join(sorted(bad)))
    diet = profile.get("diet", "nonveg")
    if diet in ("veg", "jain") and tr["veg_type"] != "veg":
        out.append(f"diet:{tr['veg_type']} dish for {diet}")
    if diet == "eggetarian" and tr["veg_type"] == "nonveg":
        out.append("diet:nonveg dish for eggetarian")
    if diet == "jain" and not tr["jain"]:
        out.append("diet:not jain")
    return out
