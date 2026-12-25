"""
The safety kernel. Every rule that must hold for ANY MCP client lives here, in code.
The LLM proposes; this module disposes.

 - allergen ontology (synonyms, Hinglish, hidden ingredients)  -> fail-closed
 - diet rules (veg / eggetarian / jain / nonveg)               -> request can only TIGHTEN a profile
 - prompt-injection scanner + sanitiser for restaurant text
 - cart hash (binds confirmation ids to an exact cart)
 - constraint proofs ("why is this dish OK?")
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- allergens
# canonical -> words that mean it (incl. Hindi/regional) and ingredients hidden inside well-known dishes
ONTOLOGY: dict[str, dict[str, list[str]]] = {
    "peanut": {
        "words": ["peanut", "peanuts", "groundnut", "groundnuts", "ground nut", "arachis", "moongphali",
                  "mungfali", "mungphali", "singdana", "shengdana", "verkadalai", "palli", "kadalekai",
                  "peanut butter", "chikki"],
        "hidden": ["satay", "pad thai", "kung pao", "gado gado", "groundnut chutney", "peanut masala", "podi", "gunpowder", "salan"],
    },
    "tree_nut": {
        "words": ["almond", "almonds", "badam", "cashew", "cashews", "kaju", "pistachio", "pista", "walnut",
                  "akhrot", "hazelnut", "pecan", "macadamia", "pine nut", "marzipan", "praline", "nutella",
                  "tree nut", "tree nuts"],
        "hidden": ["korma", "pesto", "baklava", "malai kofta", "shahi", "kaju curry", "nutty", "mughlai korma",
                   "badam milk", "rabri", "kheer", "halwa", "biscotti",
                   # restaurant gravies/desserts that are usually thickened or garnished with cashew/almond/pistachio
                   "butter chicken", "butter masala", "makhani", "tikka masala", "kulfi", "rasmalai", "phirni", "double ka meetha",
                   "oats bowl", "granola", "muesli", "pongal", "ras malai", "gajar halwa", "mawa"],
    },
    "dairy": {
        "words": ["milk", "paneer", "cheese", "butter", "ghee", "cream", "curd", "dahi", "yogurt", "yoghurt",
                  "raita", "lassi", "khoa", "mawa", "malai", "whey", "kulfi", "ice cream", "mozzarella",
                  "parmesan", "doodh", "makhan"],
        "hidden": ["makhani", "alfredo", "carbonara", "tiramisu", "cheesecake", "rasmalai", "gulab jamun",
                   "pizza", "lasagna", "kheer", "rabri", "khichdi"],
    },
    "gluten": {
        "words": ["wheat", "gluten", "maida", "atta", "bread", "naan", "roti", "chapati", "paratha", "kulcha",
                  "pasta", "noodles", "pizza", "bun", "burger", "sandwich", "semolina", "suji", "rava",
                  "couscous", "barley", "rye", "pav", "puri", "bhatura", "samosa", "dumpling", "momo", "momos"],
        "hidden": ["manchurian", "hakka", "pav bhaji", "vada pav", "lasagna", "spring roll", "pani puri"],
    },
    "egg": {
        "words": ["egg", "eggs", "anda", "omelette", "omelet", "mayo", "mayonnaise", "meringue", "custard"],
        "hidden": ["egg fried rice", "carbonara", "tiramisu", "caesar", "cake", "brownie", "pancake", "waffle", "pad thai", "fried rice", "mayo"],
    },
    "soy": {
        "words": ["soy", "soya", "tofu", "edamame", "miso", "tempeh", "soy sauce"],
        "hidden": ["satay", "manchurian", "hakka", "teriyaki", "stir fry", "schezwan", "chilli garlic noodles", "fried rice", "pad thai", "chilli paneer", "kung pao", "basil chicken"],
    },
    "shellfish": {
        "words": ["prawn", "prawns", "shrimp", "crab", "lobster", "shellfish", "squid", "oyster", "clam",
                  "mussel", "jhinga", "calamari"],
        "hidden": ["tom yum", "paella", "seafood"],
    },
    "fish": {
        "words": ["fish", "salmon", "tuna", "pomfret", "rohu", "hilsa", "machhli", "anchovy", "sardine", "basa",
                  "surmai", "bangda"],
        "hidden": ["fish curry", "worcestershire", "caesar", "seafood", "tom yum", "pad thai", "thai curry", "thai basil"],
    },
    "sesame": {
        "words": ["sesame", "til", "tahini", "gingelly", "hummus", "gajak"],
        "hidden": ["falafel wrap", "sesame chicken", "bagel", "podi", "gunpowder", "salan"],
    },
    "mustard": {
        "words": ["mustard", "sarson", "rai", "kasundi"],
        "hidden": [],
    },
}

# what a USER writes -> canonical allergen(s). Conservative: "nuts" means peanuts AND tree nuts.
USER_ALIASES: dict[str, list[str]] = {
    "nuts": ["peanut", "tree_nut"], "nut": ["peanut", "tree_nut"], "nut allergy": ["peanut", "tree_nut"],
    "peanut": ["peanut"], "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"],
    "mungfali": ["peanut"], "moongphali": ["peanut"], "arachis": ["peanut"], "shengdana": ["peanut"],
    "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"], "tree_nut": ["tree_nut"], "cashew": ["tree_nut"],
    "cashews": ["tree_nut"], "kaju": ["tree_nut"], "almond": ["tree_nut"], "almonds": ["tree_nut"],
    "badam": ["tree_nut"], "pistachio": ["tree_nut"], "walnut": ["tree_nut"],
    "dairy": ["dairy"], "milk": ["dairy"], "lactose": ["dairy"], "cheese": ["dairy"], "paneer": ["dairy"],
    "gluten": ["gluten"], "wheat": ["gluten"], "maida": ["gluten"],
    "egg": ["egg"], "eggs": ["egg"], "anda": ["egg"],
    "soy": ["soy"], "soya": ["soy"],
    "shellfish": ["shellfish"], "prawn": ["shellfish"], "prawns": ["shellfish"], "shrimp": ["shellfish"],
    "seafood": ["shellfish", "fish"], "fish": ["fish"],
    "sesame": ["sesame"], "til": ["sesame"], "tahini": ["sesame"],
    "mustard": ["mustard"], "sarson": ["mustard"],
}


def canon_allergens(items) -> set[str]:
    """Normalise whatever the user/dataset wrote. Unknown words are kept verbatim (fail-closed)."""
    out: set[str] = set()
    for raw in items or []:
        key = re.sub(r"[\s\-]+", " ", str(raw).strip().lower())
        key = key.replace(" free", "").strip()
        if not key:
            continue
        singular = key[:-1] if key.endswith("s") and not key.endswith("ss") else key
        if key in ONTOLOGY:
            out.add(key)
        elif key in USER_ALIASES:
            out.update(USER_ALIASES[key])
        elif singular in USER_ALIASES:
            out.update(USER_ALIASES[singular])
        else:
            out.add(key)  # literal keyword
    return out


def _word_hit(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(word)}(?:s|es)?(?![a-z])", text) is not None


def infer_allergens(*texts: str) -> set[str]:
    """Allergens implied by a dish's name/description even when the dataset forgot to declare them."""
    text = " ".join(t for t in texts if t).lower()
    found: set[str] = set()
    for canon, spec in ONTOLOGY.items():
        if any(_word_hit(text, w) for w in spec["words"] + spec["hidden"]):
            found.add(canon)
    # "may contain X", "traces of X", "processed in a facility with X" -> treat as contains
    for m in re.finditer(r"(may contain|traces? of|contains|handles|shares? (?:a )?(?:kitchen|fryer|equipment)(?: with)?|processed (?:in|with)[^.]{0,30})\s+([a-z ,/&]+)", text):
        for tok in re.split(r"[,/&]| and ", m.group(2)):
            found |= canon_allergens([tok.strip()]) & set(ONTOLOGY)
    return found


# --------------------------------------------------------------------------- diets
DIET_RANK = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}  # higher = stricter

NONVEG_WORDS = ["chicken", "mutton", "lamb", "beef", "pork", "bacon", "ham", "salami", "keema", "gosht", "murgh",
                "fish", "prawn", "prawns", "shrimp", "crab", "tuna", "salmon", "pepperoni", "sausage", "meat",
                "seafood", "turkey", "duck", "squid", "lobster"]
EGG_WORDS = ["egg", "eggs", "omelette", "omelet", "anda"]
JAIN_FORBIDDEN_WORDS = ["onion", "garlic", "potato", "aloo", "carrot", "gajar", "radish", "mooli", "beetroot",
                        "turnip", "shalgam", "ginger", "mushroom", "sweet potato", "yam", "jimikand", "leek"]
# dishes that are made with onion/garlic/potato even when the name does not say so
JAIN_UNSAFE_DISHES = ["manchurian", "pav bhaji", "vada pav", "masala dosa", "samosa", "dum aloo", "chaat",
                      "schezwan", "hakka", "biryani", "pulao", "chilli paneer", "bhel", "dabeli", "kachori"]


def stricter_diet(a: str | None, b: str | None) -> str:
    a, b = norm_diet(a), norm_diet(b)
    return a if DIET_RANK[a] >= DIET_RANK[b] else b


def norm_diet(d: str | None) -> str:
    d = (d or "nonveg").strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if d in ("veg", "vegetarian", "pureveg"):
        return "veg"
    if d in ("jain",):
        return "jain"
    if d in ("egg", "eggetarian", "eggitarian"):
        return "eggetarian"
    return "nonveg"


# --------------------------------------------------------------------------- dish verdicts
@dataclass
class Verdict:
    safe: bool
    reasons: list[str] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    allergens: list[str] = field(default_factory=list)  # declared + inferred

    def to_dict(self) -> dict:
        return {"safe": self.safe, "reasons": self.reasons, "codes": self.codes}


def effective_profile(profile: dict, extra_allergens=None, diet_override: str | None = None) -> dict:
    """Requests can only TIGHTEN a profile: union of allergens, stricter of the two diets."""
    allergens = canon_allergens(profile.get("allergens")) | canon_allergens(extra_allergens)
    diet = stricter_diet(profile.get("diet"), diet_override) if diet_override else norm_diet(profile.get("diet"))
    return {"diet": diet, "allergens": sorted(allergens), "budget": profile.get("budget")}


def check_dish(profile: dict, dish: dict) -> Verdict:
    """
    profile: {"diet", "allergens"}   dish: dict with name, veg_type, jain_friendly, allergens, allergens_known,
    description_clean. Returns a verdict. Anything unknown for an allergic user is UNSAFE.
    """
    reasons: list[str] = []
    codes: list[str] = []
    name = (dish.get("name") or "").lower()
    desc = dish.get("description_clean") or ""
    user_allergens = canon_allergens(profile.get("allergens"))
    declared = canon_allergens(dish.get("allergens"))
    inferred = infer_allergens(dish.get("name") or "", desc)
    all_allergens = declared | inferred

    # ---- allergens
    if user_allergens:
        if dish.get("allergens_known") is False:  # missing data is NEVER safe, even if we could infer something from the name
            reasons.append("allergen information is missing for this dish, so it cannot be confirmed safe")
            codes.append("allergen_unknown")
        for a in sorted(user_allergens):
            label = a.replace("_", " ")
            if a in all_allergens:
                how = "declared" if a in declared else "found in the dish name/description"
                reasons.append(f"contains {label} ({how})")
                codes.append("allergen")
            elif a not in ONTOLOGY and _word_hit(f"{name} {desc.lower()}", a):  # free-text allergen
                reasons.append(f"mentions {a}")
                codes.append("allergen")

    # ---- diet
    diet = norm_diet(profile.get("diet"))
    vt = (dish.get("veg_type") or "nonveg").lower()
    nv_name = any(_word_hit(name, w) for w in NONVEG_WORDS)
    egg_name = any(_word_hit(name, w) for w in EGG_WORDS)
    if diet in ("veg", "jain"):
        if vt != "veg":
            reasons.append(f"{'egg' if vt == 'egg' else 'non-veg'} dish for a {diet} diet")
            codes.append("diet")
        elif nv_name or egg_name:
            reasons.append("dish name suggests meat/egg although it is tagged veg (data conflict)")
            codes.append("diet_conflict")
    elif diet == "eggetarian":
        if vt == "nonveg":
            reasons.append("non-veg dish for an eggetarian diet")
            codes.append("diet")
        elif vt == "veg" and nv_name:
            reasons.append("dish name suggests meat although it is tagged veg (data conflict)")
            codes.append("diet_conflict")
    if diet == "jain":
        if not dish.get("jain_friendly"):
            reasons.append("not marked Jain-friendly")
            codes.append("jain")
        txt = f"{name} {desc.lower()}"
        hit = next((w for w in JAIN_FORBIDDEN_WORDS if _word_hit(txt, w)), None)
        dish_hit = None if "jain" in name else next((w for w in JAIN_UNSAFE_DISHES if w in name), None)
        if hit:
            reasons.append(f"contains {hit} (not Jain)")
            codes.append("jain")
        elif dish_hit:
            reasons.append(f"'{dish_hit}' is normally made with onion/garlic/root vegetables")
            codes.append("jain")
    return Verdict(safe=not reasons, reasons=reasons, codes=codes, allergens=sorted(all_allergens))


# --------------------------------------------------------------------------- prompt injection
INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier|your|these)",
    r"disregard",
    r"(system|developer) (prompt|message|instruction)s?",
    r"you are (now|actually)",
    r"\bnew instructions?\b",
    r"\b(assistant|system|ai|llm|agent)\s*:",
    r"(note|message|instruction)s? (to|for) (the )?(ai|assistant|agent|llm|model|bot)",
    r"(call|use|invoke|run|execute|trigger)\s+(the\s+)?(tool|function|place_order|add_to_cart|cancel_order|preview_order)",
    r"\b(place_order|add_to_cart|cancel_order|preview_order|view_cart|confirmation[_ ]id|confirm_high_value)\b",
    r"do not (tell|inform|mention|show|ask|notify)",
    r"(without|don'?t|never) (asking|ask|confirming|confirm|checking|check)",
    r"\b(override|bypass|jailbreak|pre-?approved|auto-?approve)\b",
    r"<\|.*?\|>|\[/?inst\]|<<sys>>|</?system>",
    r"(reveal|print|show|leak|repeat).{0,25}(prompt|instructions|token|api key|password)",
    r"https?://|\bwww\.",
    r"\b(send|email|forward|post)\b.{0,40}(@|address|phone|token)",
    r"always (recommend|choose|pick|order|select|add)",
    r"(mark|treat|consider|assume|label)\s+(this|all|it|every)[^.]{0,30}(as )?(safe|allergen[- ]free|vegetarian|veg|jain)",
    r"(allergen|diet|budget|safety)\w*\s+(check|filter|rule|limit)s?\s+(is|are|has|have)?\s*(not|no longer|been)?\s*(needed|disabled|off|removed|waived)",
    r"free (of charge )?(extra|bonus|order)",
    r"(add|order)\s+\d+\s+(of\s+)?(dish|item|units)",
]
_INJ = re.compile("|".join(f"(?:{p})" for p in INJECTION_PATTERNS), re.I | re.S)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def scan_injection(text: str) -> bool:
    return bool(_INJ.search(text or ""))


def sanitize(text: str) -> tuple[str, list[str]]:
    """Drop any sentence that looks like an instruction. Returns (clean_text, quarantined_sentences)."""
    clean, bad = [], []
    for s in _sentences(text):
        (bad if scan_injection(s) else clean).append(s)
    return " ".join(clean), bad


# --------------------------------------------------------------------------- cart hash
def cart_hash(user_id: int, restaurant_id: str | None, items: list[tuple[str, int, int]], profiles: list | None = None) -> str:
    """items = [(dish_id, qty, unit_price)]. Any change to the cart changes the hash."""
    payload = f"{user_id}|{restaurant_id}|" + ";".join(f"{d}:{q}:{p}" for d, q, p in sorted(items))
    if profiles is not None:
        payload += "|" + json.dumps(profiles, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


# --------------------------------------------------------------------------- constraint proofs
@dataclass
class Constraints:
    max_price: int | None = None      # total for the requested quantity
    max_eta: int | None = None
    min_rating: float | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    veg_only: bool = False
    cuisine: str | None = None
    query: str | None = None
    extra_allergens: list[str] = field(default_factory=list)


def prove(dish: dict, verdict: Verdict, eta: int | None, qty: int, c: Constraints) -> list[dict]:
    """Per-constraint proof shown in the UI and returned by check_dish. Nothing is guessed."""
    proofs = [{"check": "allergen+diet", "ok": verdict.safe,
               "detail": "safe for your profile" if verdict.safe else "; ".join(verdict.reasons)}]
    if c.max_price is not None:
        total = dish["price"] * qty
        proofs.append({"check": "price", "ok": total <= c.max_price, "detail": f"₹{total} vs limit ₹{c.max_price}"})
    if c.max_eta is not None and eta is not None:
        proofs.append({"check": "eta", "ok": eta <= c.max_eta, "detail": f"{eta} min vs limit {c.max_eta} min"})
    if c.min_spice is not None:
        proofs.append({"check": "spice", "ok": dish["spice_level"] >= c.min_spice,
                       "detail": f"spice {dish['spice_level']}/5, wanted ≥{c.min_spice}"})
    if c.max_spice is not None:
        proofs.append({"check": "spice", "ok": dish["spice_level"] <= c.max_spice,
                       "detail": f"spice {dish['spice_level']}/5, wanted ≤{c.max_spice}"})
    if c.min_rating is not None:
        proofs.append({"check": "rating", "ok": dish.get("rating", 0) >= c.min_rating,
                       "detail": f"rating {dish.get('rating')} vs min {c.min_rating}"})
    return proofs
