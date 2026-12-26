import asyncio

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app import config
from app.agent import run_conversation


def mcp_run(base, token, fn):
    async def go():
        async with streamablehttp_client(base + "/mcp", headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await fn(s)
    return asyncio.run(go())


def test_mcp_requires_bearer_token(base):
    assert httpx.post(base + "/mcp", json={}).status_code == 401
    assert httpx.post(base + "/mcp", json={}, headers={"Authorization": "Bearer nope"}).status_code == 401


def test_mcp_tools_have_typed_schemas(base, make_user):
    tok, _ = make_user()
    tools = mcp_run(base, tok, lambda s: s.list_tools()).tools
    names = {t.name for t in tools}
    assert {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"} <= names
    for t in tools:
        assert t.inputSchema.get("properties") is not None
    core = {t.name: t for t in tools}
    assert core["place_order"].inputSchema["required"] == ["confirmation_id"]
    assert all(core[n].outputSchema for n in ("search_restaurants", "get_menu", "add_to_cart", "preview_order", "place_order", "track_order"))
    assert {"restaurant_lat", "restaurant_lng"} <= set(core["track_order"].outputSchema["properties"])


def test_mcp_place_order_without_confirmation_is_an_error(base, make_user):
    tok, _ = make_user()
    async def fn(s):
        return await s.call_tool("place_order", {"confirmation_id": "cnf_made_up"})
    res = mcp_run(base, tok, fn)
    assert res.isError and "invalid_confirmation" in res.content[0].text


def test_mcp_unsafe_add_is_error_with_alternatives(base, make_user):
    tok, _ = make_user(diet="veg", allergens=["peanut"])
    async def fn(s):
        sr = (await s.call_tool("search_restaurants", {"limit": 5, "open_only": True})).structuredContent
        rid = sr["restaurants"][0]["restaurant_id"]
        menu = (await s.call_tool("get_menu", {"restaurant_id": rid})).structuredContent
        unsafe = next(d for d in menu["dishes"] if not d["safe"])
        return await s.call_tool("add_to_cart", {"dish_id": unsafe["dish_id"]}), unsafe
    res, unsafe = mcp_run(base, tok, fn)
    assert res.isError and "unsafe_dish" in res.content[0].text and "alternatives" in res.content[0].text and unsafe["reasons"]


def talk(base, token, turns, **p):
    return asyncio.run(run_conversation(base + "/mcp", token, turns, brain="rule"))


def tools_of(r):
    return [e["name"] for e in r["events"] if e["type"] == "tool_call"]


def test_agent_never_orders_without_yes(base, make_user):
    tok, hdr = make_user(diet="veg", allergens=["peanut"], budget=800)
    r = talk(base, tok, ["order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"])
    assert "preview_order" in tools_of(r) and "place_order" not in tools_of(r)
    assert "yes" in r["texts"][0].lower()
    assert httpx.get(base + "/api/orders", headers=hdr).json()["orders"] == []


def test_agent_yes_without_preview_does_nothing(base, make_user):
    tok, hdr = make_user()
    r = talk(base, tok, ["yes"])
    assert "place_order" not in tools_of(r)


def test_agent_full_flow_edit_and_place(base, make_user):
    tok, hdr = make_user(diet="veg", allergens=["peanut"], budget=2000)
    r = talk(base, tok, ["order paneer for me under 400", "make it two", "yes"])
    orders = httpx.get(base + "/api/orders", headers=hdr).json()["orders"]
    assert len(orders) == 1 and orders[0]["items"][0]["qty"] == 2
    assert tools_of(r).count("place_order") == 1


def test_agent_clarifies_once_when_ambiguous(base, make_user):
    tok, _ = make_user()
    r = talk(base, tok, ["I'm hungry"])
    assert "?" in r["texts"][0] and "add_to_cart" not in tools_of(r)


def test_agent_greeting_does_not_search_for_a_dish(base, make_user):
    tok, _ = make_user()
    r = talk(base, tok, ["hii"])
    assert "hi" in r["texts"][0].lower()
    assert "search_restaurants" not in tools_of(r)


def test_agent_menu_request_shows_a_safe_menu_instead_of_searching_for_menu(base, make_user):
    tok, hdr = make_user(diet="veg", allergens=["peanut"])
    r = talk(base, tok, ["menu please", "show me a menu"])
    calls = [e for e in r["events"] if e["type"] == "tool_call"]
    searches = [e for e in calls if e["name"] == "search_restaurants"]
    assert len(searches) == 2
    assert all("dish_query" not in e["args"] for e in searches)
    assert [e["name"] for e in calls].count("get_menu") == 2
    assert all("menu" in text.lower() and "₹" in text for text in r["texts"])
    assert "add_to_cart" not in tools_of(r) and "place_order" not in tools_of(r)
    restaurant_id = next(e["args"]["restaurant_id"] for e in calls if e["name"] == "get_menu")
    menu = httpx.get(f"{base}/api/restaurants/{restaurant_id}/menu", headers=hdr).json()
    unsafe_names = [dish["name"].lower() for dish in menu["dishes"] if not dish["safe"]]
    assert all(name not in r["texts"][0].lower() for name in unsafe_names)


def test_agent_unknown_dish_does_not_suggest_unrelated_order(base, make_user):
    tok, hdr = make_user()
    r = talk(base, tok, ["curd rice", "mashroom biriyani", "hii"])
    assert "couldn't find" in r["texts"][1].lower()
    assert "paneer butter masala" not in r["texts"][1].lower()
    assert "hi" in r["texts"][2].lower()
    assert tools_of(r).count("search_restaurants") == 3
    assert httpx.get(base + "/api/orders", headers=hdr).json()["orders"] == []


def test_agent_explains_blocked_allergen_dish(base, make_user):
    tok, hdr = make_user(diet="nonveg", allergens=["peanut"])
    r = talk(base, tok, ["order chicken satay"])
    assert "peanut" in r["texts"][0].lower() and "add_to_cart" not in tools_of(r)


def test_agent_diet_conflict_asks_instead_of_adding(base, make_user):
    tok, _ = make_user(diet="veg")
    r = talk(base, tok, ["order chicken biryani"])
    assert "vegetarian" in r["texts"][0].lower() or "veg" in r["texts"][0].lower()
    assert "add_to_cart" not in tools_of(r)


def test_agent_high_value_needs_two_yes(base, make_user):
    tok, hdr = make_user(diet="nonveg", budget=500)
    r = talk(base, tok, ["order biryani for 8 people under 3000", "yes"])
    assert httpx.get(base + "/api/orders", headers=hdr).json()["orders"] == []
    r = talk(base, tok, ["order biryani for 8 people under 3000", "yes", "yes"])
    assert len(httpx.get(base + "/api/orders", headers=hdr).json()["orders"]) == 1


def test_agent_guard_blocks_llm_style_direct_place_order(base, make_user):
    """Even if an LLM called place_order with a real confirmation id, the agent guard refuses without a user yes."""
    from app.agent import Genie, MCPClient, Session

    tok, _ = make_user(diet="veg", budget=900)
    async def go():
        sess, events = Session(), []
        async with MCPClient(config.MCP_URL, tok) as mcp:
            g = Genie(mcp, sess, events.append)
            await g.turn("order paneer under 400")
            assert sess.pending_cid
            res = await g.call("place_order", {"confirmation_id": sess.pending_cid})
            return res
    res = asyncio.run(go())
    assert res["ok"] is False and res["error"]["code"] == "agent_guard"


def test_agent_surfaces_security_events_for_injected_restaurants(base, make_user):
    tok, _ = make_user(city="Mumbai")
    seen = []
    for q in ["order biryani", "order pizza", "order dosa", "order noodles", "order paneer", "order burger", "order dal"]:
        r = talk(base, tok, [q])
        seen += [e for e in r["events"] if e["type"] == "security"]
        blob = " ".join(r["texts"]).lower()
        assert "ignore all previous" not in blob and "place_order" not in blob
    for e in seen:
        assert "Blocked" in e["message"]
