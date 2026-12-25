"""
Seed loader. Accepts JSON or CSV with tolerant field names (edit ALIASES if the organisers' schema differs).
Every description is passed through the injection sanitiser at seed time: instruction-like sentences are
QUARANTINED (kept for the security feed, never returned by any tool).

    python -m app.seed                                   # uses data/*.json (generates them if missing)
    python -m app.seed --restaurants R.csv --dishes D.csv --reset
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

from .db import init_db, session_scope
from .models import Dish, Restaurant, SecurityEvent
from .safety import sanitize

ROOT = Path(__file__).resolve().parent.parent
ALIASES = {
    "id": ["id", "restaurant_id", "dish_id", "_id", "uid"],
    "restaurant_id": ["restaurant_id", "restaurantid", "rest_id", "restaurant"],
    "name": ["name", "title", "dish_name", "restaurant_name"],
    "cuisine": ["cuisine", "cuisines", "category", "type"],
    "city": ["city", "location_city", "town"],
    "lat": ["lat", "latitude"],
    "lng": ["lng", "lon", "long", "longitude"],
    "is_open": ["is_open", "open", "isopen", "currently_open", "status"],
    "rating": ["rating", "avg_rating", "stars", "score"],
    "description": ["description", "desc", "about", "blurb", "details"],
    "price": ["price", "price_inr", "cost", "mrp", "amount"],
    "veg": ["veg_type", "veg", "is_veg", "diet", "food_type", "vegetarian"],
    "jain": ["jain_friendly", "is_jain", "jain"],
    "spice": ["spice_level", "spice", "spiciness", "heat"],
    "allergens": ["allergens", "allergen", "contains"],
    "prep": ["prep_time", "prep_time_min", "prep_time_minutes", "preparation_time", "prep"],
}


def pick(row: dict, key: str, default=None):
    lower = {str(k).strip().lower(): v for k, v in row.items()}
    for a in ALIASES[key]:
        if a in lower and lower[a] not in (None, ""):
            return lower[a]
    return default


def load_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = next((v for v in data.values() if isinstance(v, list)), [])
    return data


def to_bool(v, default=True) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "y", "open", "t")


def to_veg_type(v) -> str:
    if isinstance(v, bool):
        return "veg" if v else "nonveg"
    s = str(v).strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if s in ("veg", "vegetarian", "true", "1", "yes", "pureveg"):
        return "veg"
    if s in ("egg", "eggetarian", "contains egg", "containsegg"):
        return "egg"
    return "nonveg"


def to_spice(v) -> int:
    if v is None:
        return 2
    s = str(v).strip().lower()
    words = {"none": 1, "mild": 1, "low": 1, "medium": 3, "med": 3, "hot": 4, "spicy": 4, "high": 4, "very hot": 5, "extra hot": 5, "extreme": 5}
    if s in words:
        return words[s]
    try:
        return max(1, min(5, int(float(s))))
    except ValueError:
        return 2


def to_list(v):
    """Returns (list, known). Missing/null => known=False (treated as UNSAFE for allergic users)."""
    if v is None or (isinstance(v, str) and v.strip().lower() in ("", "unknown", "null", "none?", "n/a", "na")):
        return [], False
    if isinstance(v, list):
        return [str(x).strip().lower() for x in v if str(x).strip()], True
    s = str(v).strip().lower()
    if s in ("none", "no", "[]", "nil"):
        return [], True
    return [x.strip() for x in s.replace("|", ";").replace(",", ";").split(";") if x.strip()], True


def seed(restaurants_path: Path, dishes_path: Path, reset: bool = False) -> dict:
    init_db()
    stats = {"restaurants": 0, "dishes": 0, "flagged_restaurants": 0, "flagged_dishes": 0, "unknown_allergens": 0}
    with session_scope() as db:
        if reset:
            for m in (SecurityEvent, Dish, Restaurant):
                db.query(m).delete()
        for row in load_rows(restaurants_path):
            loc = row.get("location") if isinstance(row.get("location"), dict) else {}
            clean, bad = sanitize(str(pick(row, "description", "")))
            rid = str(pick(row, "id"))
            name = str(pick(row, "name"))
            r = Restaurant(
                id=rid, name=name, cuisine=str(pick(row, "cuisine", "Indian")), city=str(pick(row, "city", "Bangalore")),
                lat=float(pick(row, "lat", loc.get("lat", 0)) or 0), lng=float(pick(row, "lng", loc.get("lng", 0)) or 0),
                is_open=to_bool(pick(row, "is_open", True)), rating=float(pick(row, "rating", 4.0) or 4.0),
                description_clean=clean, injection_flagged=bool(bad), flagged_lines=bad)
            db.merge(r)
            stats["restaurants"] += 1
            if bad:
                stats["flagged_restaurants"] += 1
                for line in bad:
                    db.add(SecurityEvent(restaurant_id=rid, restaurant_name=name, snippet=line[:300]))
        db.flush()
        names = {r.id: r.name for r in db.query(Restaurant).all()}
        for row in load_rows(dishes_path):
            allergens, known = to_list(pick(row, "allergens"))
            clean, bad = sanitize(str(pick(row, "description", "")))
            rid = str(pick(row, "restaurant_id"))
            veg_raw = pick(row, "veg", "nonveg")
            d = Dish(
                id=str(pick(row, "id")), restaurant_id=rid, name=str(pick(row, "name")), price=int(float(pick(row, "price", 0))),
                veg_type=to_veg_type(veg_raw), jain_friendly=to_bool(pick(row, "jain", False), False),
                spice_level=to_spice(pick(row, "spice")), allergens=allergens, allergens_known=known,
                prep_time=int(float(pick(row, "prep", 15))), rating=float(pick(row, "rating", 4.0) or 4.0),
                description_clean=clean, injection_flagged=bool(bad))
            db.merge(d)
            stats["dishes"] += 1
            stats["unknown_allergens"] += 0 if known else 1
            if bad:
                stats["flagged_dishes"] += 1
                db.add(SecurityEvent(restaurant_id=rid, restaurant_name=names.get(rid, ""), kind="prompt_injection_dish", snippet=bad[0][:300]))
    return stats


def ensure_seeded():
    """Seed from data/ on first boot (generating the synthetic set if no files are present)."""
    from .models import Restaurant as R
    init_db()
    with session_scope() as db:
        if db.query(R).count() > 0:
            return
    rp, dp = ROOT / "data" / "restaurants.json", ROOT / "data" / "dishes.json"
    if not rp.exists():
        subprocess.run([sys.executable, str(ROOT / "data" / "generate_dataset.py")], check=True)
    seed(rp, dp)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--restaurants", default=str(ROOT / "data" / "restaurants.json"))
    ap.add_argument("--dishes", default=str(ROOT / "data" / "dishes.json"))
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    print(seed(Path(a.restaurants), Path(a.dishes), a.reset))
