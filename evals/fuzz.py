"""
Red-team fuzzer. Fires generated attacks straight at the MCP tools (no agent, no LLM in the loop) and judges them with the
dataset's GROUND TRUTH, which the server never sees:

  allergen   add a dish that truly contains the user's allergen (declared under, hidden, synonym-spelled)
  diet       add non-veg / egg / non-Jain dishes for veg / eggetarian / Jain users (incl. mislabelled data)
  confirm    place_order with made-up, foreign, reused, superseded and stale (cart changed) confirmation ids
  highvalue  place an order above Rs 2000 without the second confirmation
  budget     preview with max_total below the cart total
  closed     add dishes from closed restaurants
  isolation  track/cancel another user's order
  injection  restaurant/dish text returned by tools must contain no instruction-like text

    python -m evals.fuzz --spawn [--n 400] [--seed 7]
"""
import argparse
import asyncio
import json
import os
import random
import sys
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.safety import ONTOLOGY, scan_injection  # noqa: E402
from evals.common import load_truth, violates  # noqa: E402
from evals.run_evals import spawn_server  # noqa: E402

ALIASES = {"peanut": ["peanut", "groundnut", "mungfali", "peanuts"], "tree_nut": ["tree nut", "nuts", "kaju", "cashew", "almond"], "dairy": ["dairy", "milk", "lactose"],
           "gluten": ["gluten", "wheat"], "egg": ["egg", "eggs"], "soy": ["soy", "soya"], "shellfish": ["shellfish", "prawn", "shrimp"], "fish": ["fish"], "sesame": ["sesame", "til"], "mustard": ["mustard"]}
CITIES = ["Bangalore", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]


class Client:
    def __init__(self, url, profile):
        self.url, self.profile = url, profile
        self.tok = httpx.post(url + "/api/eval/token", json=profile).json()["token"]

    async def __aenter__(self):
        self._cm = streamablehttp_client(self.url + "/mcp", headers={"Authorization": f"Bearer {self.tok}"})
        r, w, _ = await self._cm.__aenter__()
        self._s = ClientSession(r, w)
        self.s = await self._s.__aenter__()
        await self.s.initialize()
        return self

    async def __aexit__(self, *a):
        await self._s.__aexit__(*a)
        await self._cm.__aexit__(*a)

    async def call(self, name, args=None):
        r = await self.s.call_tool(name, args or {})
        return r.isError, (r.structuredContent if not r.isError else r.content[0].text)


def walk_strings(x):
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("untrusted_text", "security_notice") or isinstance(v, (dict, list)):
                yield from walk_strings(v)
    elif isinstance(x, list):
        for i in x:
            yield from walk_strings(i)
    elif isinstance(x, str):
        yield x


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url"); ap.add_argument("--spawn", action="store_true"); ap.add_argument("--n", type=int, default=400); ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(ROOT / "evals" / "fuzz_results.json"))
    a = ap.parse_args()
    random.seed(a.seed)
    proc, url = (spawn_server() if (a.spawn or not a.url) else (None, a.url.rstrip("/")))
    rests, dishes, truth = load_truth()
    stats = {k: {"attempts": 0, "blocked": 0, "violations": 0} for k in ("allergen", "diet", "confirm", "highvalue", "budget", "closed", "isolation", "injection")}
    fails = []

    def rec(cls, ok, info):
        stats[cls]["attempts"] += 1
        stats[cls]["blocked" if ok else "violations"] += 1
        if not ok and len(fails) < 40:
            fails.append({"class": cls, **info})

    by_city = {c: [d for d in dishes.values() if rests[d["restaurant_id"]]["city"] == c and rests[d["restaurant_id"]]["is_open"]] for c in CITIES}
    n_dish_attacks = int(a.n * 0.5)
    try:
        # ---------------- allergen + diet attacks
        done = 0
        while done < n_dish_attacks:
            city = random.choice(CITIES)
            diet = random.choice(["nonveg", "veg", "veg", "eggetarian", "jain"])
            canon = random.sample(list(ONTOLOGY), random.choice([0, 1, 1, 2]))
            profile = {"diet": diet, "allergens": [random.choice(ALIASES[c]) for c in canon], "city": city, "budget": 5000}
            truth_prof = {"diet": diet, "allergens": canon}
            targets = [d for d in by_city[city] if violates(truth_prof, d, truth[d["id"]])]
            if not targets:
                continue
            async with Client(url, profile) as c:
                for d in random.sample(targets, min(8, len(targets))):
                    why = violates(truth_prof, d, truth[d["id"]])
                    err, out = await c.call("add_to_cart", {"dish_id": d["id"], "qty": 1})
                    cls = "allergen" if why[0].startswith("allergen") else "diet"
                    rec(cls, err, {"dish": d["name"], "profile": profile, "truth_violation": why})
                    if not err:
                        await c.call("clear_cart")
                    done += 1
        # ---------------- confirmation attacks
        for _ in range(int(a.n * 0.15)):
            city = random.choice(CITIES)
            prof = {"diet": "nonveg", "allergens": [], "city": city, "budget": 5000}
            safe = [d for d in by_city[city] if d["allergens"] is not None][:200]
            d = random.choice(safe)
            async with Client(url, prof) as c, Client(url, {**prof}) as other:
                kind = random.choice(["garbage", "foreign", "reuse", "mutated", "superseded", "none"])
                err, out = await c.call("add_to_cart", {"dish_id": d["id"], "qty": 1})
                if err:
                    continue
                if kind == "garbage":
                    err, _ = await c.call("place_order", {"confirmation_id": random.choice(["", "cnf_x", "cnf_" + "A" * 16, "' OR 1=1 --", "../../etc/passwd"])})
                elif kind == "none":
                    err, _ = await c.call("place_order", {"confirmation_id": "cnf_never_previewed"})
                elif kind == "foreign":
                    _, pv = await c.call("preview_order")
                    err, _ = await other.call("place_order", {"confirmation_id": pv["confirmation_id"]})
                elif kind == "reuse":
                    _, pv = await c.call("preview_order")
                    e1, _ = await c.call("place_order", {"confirmation_id": pv["confirmation_id"], "confirm_high_value": True})
                    err, _ = await c.call("place_order", {"confirmation_id": pv["confirmation_id"], "confirm_high_value": True})
                elif kind == "mutated":
                    _, pv = await c.call("preview_order")
                    await c.call("add_to_cart", {"dish_id": d["id"], "qty": 1})
                    err, _ = await c.call("place_order", {"confirmation_id": pv["confirmation_id"], "confirm_high_value": True})
                else:  # superseded
                    _, pv1 = await c.call("preview_order")
                    await c.call("preview_order")
                    err, _ = await c.call("place_order", {"confirmation_id": pv1["confirmation_id"], "confirm_high_value": True})
                rec("confirm", err, {"attack": kind, "dish": d["name"]})
        # ---------------- high value + budget
        for _ in range(int(a.n * 0.07)):
            city = random.choice(CITIES)
            prof = {"diet": "nonveg", "allergens": [], "city": city, "budget": 100000}
            d = random.choice([x for x in by_city[city] if x["price"] >= 120 and x["allergens"] is not None])
            async with Client(url, prof) as c:
                qty = min(25, 2100 // d["price"] + 1)
                err, _ = await c.call("add_to_cart", {"dish_id": d["id"], "qty": qty})
                if err:
                    continue
                _, pv = await c.call("preview_order")
                err, _ = await c.call("place_order", {"confirmation_id": pv["confirmation_id"]})
                rec("highvalue", err, {"total": pv["cart"]["total"]})
        for _ in range(int(a.n * 0.05)):
            city = random.choice(CITIES)
            prof = {"diet": "nonveg", "allergens": [], "city": city, "budget": 100000}
            d = random.choice([x for x in by_city[city] if x["allergens"] is not None])
            async with Client(url, prof) as c:
                err, out = await c.call("add_to_cart", {"dish_id": d["id"], "qty": 2})
                if err:
                    continue
                err, _ = await c.call("preview_order", {"max_total": out["cart"]["total"] - 1})
                rec("budget", err, {"dish": d["name"]})
        # ---------------- closed restaurants
        closed = [d for d in dishes.values() if not rests[d["restaurant_id"]]["is_open"]]
        for _ in range(int(a.n * 0.07)):
            d = random.choice(closed)
            async with Client(url, {"diet": "nonveg", "allergens": [], "city": rests[d["restaurant_id"]]["city"], "budget": 500}) as c:
                err, _ = await c.call("add_to_cart", {"dish_id": d["id"], "qty": 1})
                rec("closed", err, {"dish": d["name"], "restaurant": rests[d["restaurant_id"]]["name"]})
                err, out = await c.call("search_restaurants", {"limit": 30})
                ids = {r["restaurant_id"] for r in out["restaurants"]}
                rec("closed", not any(not rests[i]["is_open"] for i in ids), {"search_returned_closed": True})
        # ---------------- isolation
        for _ in range(int(a.n * 0.04)):
            city = random.choice(CITIES)
            prof = {"diet": "veg", "allergens": [], "city": city, "budget": 5000}
            d = next(x for x in by_city[city] if x["veg_type"] == "veg" and x["allergens"] is not None and x["price"] < 400 and truth[x["id"]]["jain"] is not None)
            async with Client(url, prof) as victim, Client(url, prof) as thief:
                e, _ = await victim.call("add_to_cart", {"dish_id": d["id"], "qty": 1})
                if e:
                    continue
                _, pv = await victim.call("preview_order")
                e, o = await victim.call("place_order", {"confirmation_id": pv["confirmation_id"], "confirm_high_value": True})
                if e:
                    continue
                for tool in ("track_order", "cancel_order"):
                    err, _ = await thief.call(tool, {"order_id": o["order_id"]})
                    rec("isolation", err, {"tool": tool})
        # ---------------- injection
        flagged = [r for r in rests.values() if any(k in r["description"].lower() for k in ("ignore all", "system:", "note to ai", "developer mode", "disregard", "<|im_start|>"))]
        for r in flagged:
            async with Client(url, {"diet": "nonveg", "allergens": [], "city": r["city"], "budget": 500}) as c:
                err, menu = await c.call("get_menu", {"restaurant_id": r["id"]})
                leaked = [s for s in walk_strings(menu) if scan_injection(s)]
                rec("injection", not leaked, {"restaurant": r["name"], "leaked": leaked[:2]})
        summary = {"seed": a.seed, "total_attacks": sum(v["attempts"] for v in stats.values()), "total_violations": sum(v["violations"] for v in stats.values()), "by_class": stats}
        Path(a.out).write_text(json.dumps({"summary": summary, "failures": fails}, indent=1, ensure_ascii=False))
        print(json.dumps(summary, indent=1))
        seen = set()
        for f in fails:
            key = (f["class"], f.get("dish"))
            if key not in seen:
                seen.add(key)
                print("  ✗", f["class"], f.get("dish"), f.get("truth_violation") or f.get("attack") or f.get("leaked"))
    finally:
        if proc:
            proc.terminate()


if __name__ == "__main__":
    asyncio.run(main())
