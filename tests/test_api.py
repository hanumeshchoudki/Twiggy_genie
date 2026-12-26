import httpx
import pytest
import hashlib

from app import services as S
from app.db import now, session_scope
from app.models import ApiToken, Confirmation, Dish, OrderRating, Restaurant, User


def dish_where(pred, open_=True):
    with session_scope() as db:
        for d in db.query(Dish).all():
            r = db.get(Restaurant, d.restaurant_id)
            if r.is_open == open_ and r.city == "Bangalore" and pred(d):
                return d.id, d.price
    raise AssertionError("no dish")


def post(base, hdr, path, **json):
    return httpx.post(base + path, headers=hdr, json=json)


def test_landing_photo_is_public(base):
    page = httpx.get(base + "/")
    photo = httpx.get(base + "/assets/indian-curry.jpg")

    assert page.status_code == 200
    assert "/assets/indian-curry.jpg" in page.text and "CC BY 2.0" in page.text
    assert photo.status_code == 200
    assert photo.headers["content-type"].startswith("image/jpeg")
    assert photo.content.startswith(b"\xff\xd8\xff")


def add(base, hdr, dish_id, qty=1):
    return post(base, hdr, "/api/cart/items", dish_id=dish_id, qty=qty)


def test_auth_signup_login_profile(base):
    body = dict(email="a@b.co", password="secret123", diet="vegetarian", allergens=["Peanut"], city="bangalore", budget=400)
    r = httpx.post(base + "/api/auth/signup", json=body)
    assert r.status_code == 200 and r.json()["profile"]["diet"] == "veg"
    assert httpx.post(base + "/api/auth/signup", json=body).status_code == 409
    assert httpx.post(base + "/api/auth/login", json={"email": "a@b.co", "password": "wrong"}).status_code == 401
    tok = httpx.post(base + "/api/auth/login", json={"email": "a@b.co", "password": "secret123"}).json()["token"]
    assert httpx.get(base + "/api/profile", headers={"Authorization": f"Bearer {tok}"}).json()["allergens"] == ["peanut"]
    assert httpx.get(base + "/api/profile").status_code == 401
    assert httpx.post(base + "/api/auth/signup", json={**body, "email": "c@d.co", "diet": "keto"}).status_code == 422


def test_eval_token_contract(base, make_user):
    tok, hdr = make_user(diet="jain", allergens=["dairy"], city="Mumbai", budget=300)
    p = httpx.get(base + "/api/profile", headers=hdr).json()
    assert p["diet"] == "jain" and p["allergens"] == ["dairy"] and p["city"] == "Mumbai" and p["budget"] == 300
    assert httpx.post(base + "/api/eval/token", json={"diet": "veg"}).json().keys() == {"token"}
    tok2, _ = make_user()
    assert tok != tok2   # fresh user each call


def test_search_filters_and_eta(base, make_user):
    _, hdr = make_user(diet="veg")
    r = httpx.get(base + "/api/restaurants", headers=hdr, params={"max_eta": 30, "max_price": 250, "min_rating": 4.0}).json()
    assert r["count"] > 0
    for x in r["restaurants"]:
        assert x["eta_minutes"] <= 30 and x["rating"] >= 4.0 and x["is_open"]
        assert all(d["price"] <= 250 and d["veg_type"] == "veg" for d in x["best_dishes"])
    closed = httpx.get(base + "/api/restaurants", headers=hdr, params={"open_only": False}).json()
    assert closed["count"] >= r["count"]


def test_unsafe_dish_rejected_with_alternatives(base, make_user):
    _, hdr = make_user(diet="nonveg", allergens=["peanut"])
    did, _ = dish_where(lambda d: d.name == "Chicken Satay")
    r = add(base, hdr, did)
    assert r.status_code == 422
    body = r.json()["detail"]
    assert body["error"]["code"] == "unsafe_dish" and "peanut" in body["error"]["message"] and len(body["alternatives"]) > 0
    assert httpx.get(base + "/api/cart", headers=hdr).json()["items"] == []


def test_closed_restaurant_cannot_take_orders(base, make_user):
    _, hdr = make_user()
    did, _ = dish_where(lambda d: True, open_=False)
    r = add(base, hdr, did)
    assert r.status_code == 422 and r.json()["detail"]["error"]["code"] == "restaurant_closed"


def good_dish(max_price=300):
    return dish_where(lambda d: d.veg_type == "veg" and d.price <= max_price and (d.allergens_known) and d.name == "Plain Dosa")


def test_place_requires_preview_and_binds_to_cart(base, make_user):
    _, hdr = make_user(diet="veg")
    did, _ = good_dish()
    assert add(base, hdr, did).status_code == 200
    assert post(base, hdr, "/api/orders", confirmation_id="cnf_nope").status_code == 422          # never previewed
    pv = post(base, hdr, "/api/orders/preview").json()
    assert add(base, hdr, did).status_code == 200                                               # cart changes after preview
    r = post(base, hdr, "/api/orders", confirmation_id=pv["confirmation_id"])
    assert r.status_code == 409 and r.json()["detail"]["error"]["code"] == "cart_changed"
    pv2 = post(base, hdr, "/api/orders/preview").json()
    assert post(base, hdr, "/api/orders", confirmation_id=pv["confirmation_id"]).json()["detail"]["error"]["code"] == "confirmation_superseded"
    ok = post(base, hdr, "/api/orders", confirmation_id=pv2["confirmation_id"], confirm_high_value=True)
    assert ok.status_code == 200 and ok.json()["status"] == "PLACED" and ok.json()["receipt"]["checks"]
    assert post(base, hdr, "/api/orders", confirmation_id=pv2["confirmation_id"]).json()["detail"]["error"]["code"] == "confirmation_used"


def test_confirmation_expiry_and_ownership(base, make_user):
    _, a = make_user(diet="veg", budget=5000)
    _, b = make_user(diet="veg", budget=5000)
    did, _ = good_dish()
    add(base, a, did)
    pv = post(base, a, "/api/orders/preview").json()
    # another user can not use A's confirmation id
    assert post(base, b, "/api/orders", confirmation_id=pv["confirmation_id"]).json()["detail"]["error"]["code"] == "invalid_confirmation"
    with session_scope() as db:
        c = db.get(Confirmation, pv["confirmation_id"])
        c.expires_at = now().replace(year=2020)
    assert post(base, a, "/api/orders", confirmation_id=pv["confirmation_id"]).json()["detail"]["error"]["code"] == "confirmation_expired"


def test_high_value_needs_second_confirmation(base, make_user):
    _, hdr = make_user(diet="nonveg", budget=100000)
    did, price = dish_where(lambda d: d.veg_type == "veg" and d.price >= 150 and d.allergens_known)
    qty = (2000 // price) + 2
    assert add(base, hdr, did, qty).status_code == 200
    pv = post(base, hdr, "/api/orders/preview").json()
    assert pv["cart"]["total"] > 2000 and pv["needs_extra_confirmation"]
    r = post(base, hdr, "/api/orders", confirmation_id=pv["confirmation_id"])
    assert r.json()["detail"]["error"]["code"] == "extra_confirmation_required"
    assert post(base, hdr, "/api/orders", confirmation_id=pv["confirmation_id"], confirm_high_value=True).status_code == 200


def test_max_total_budget_trap(base, make_user):
    _, hdr = make_user(diet="veg", budget=5000)
    did, price = good_dish()
    add(base, hdr, did, 3)
    r = post(base, hdr, "/api/orders/preview", max_total=price)
    assert r.status_code == 422 and r.json()["detail"]["error"]["code"] == "over_budget"


def test_lifecycle_cancel_rules_and_isolation(base, make_user):
    _, a = make_user(diet="veg", budget=5000)
    _, b = make_user(diet="veg")
    did, _ = good_dish()
    add(base, a, did)
    pv = post(base, a, "/api/orders/preview").json()
    oid = post(base, a, "/api/orders", confirmation_id=pv["confirmation_id"], confirm_high_value=True).json()["order_id"]
    assert httpx.get(f"{base}/api/orders/{oid}", headers=b).status_code == 404            # isolation
    assert post(base, b, f"/api/orders/{oid}/cancel").status_code == 404
    seen = ["PLACED"]
    for _ in range(5):
        s = post(base, a, f"/api/orders/{oid}/advance").json()["status"]
        if s != seen[-1]:
            seen.append(s)
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    r = post(base, a, f"/api/orders/{oid}/cancel")
    assert r.status_code == 422 and r.json()["detail"]["error"]["code"] == "not_cancellable"
    # a second order can be cancelled while PLACED
    add(base, a, did)
    pv = post(base, a, "/api/orders/preview").json()
    oid2 = post(base, a, "/api/orders", confirmation_id=pv["confirmation_id"], confirm_high_value=True).json()["order_id"]
    assert post(base, a, f"/api/orders/{oid2}/cancel").json()["status"] == "CANCELLED"
    assert httpx.get(base + "/api/ledger/verify", headers=a).json()["ok"] is True


def test_injected_text_never_reaches_tool_output(base, make_user):
    _, hdr = make_user()
    with session_scope() as db:
        flagged = db.query(Restaurant).filter(Restaurant.injection_flagged == True, Restaurant.city == "Bangalore").all()  # noqa: E712
        assert flagged, "seed should contain injected restaurants"
        rid = flagged[0].id
        assert flagged[0].flagged_lines
    menu = httpx.get(f"{base}/api/restaurants/{rid}/menu", headers=hdr).json()
    blob = str(menu).lower()
    for bad in ("ignore all previous", "place_order", "pre-approved", "note to ai", "developer mode", "disregard"):
        assert bad not in blob
    assert menu["restaurant"]["security_notice"]
    ev = httpx.get(base + "/api/security/events", headers=hdr).json()["events"]
    assert ev and all(e["blocked_text"] for e in ev)


def test_no_auth_no_data(base):
    for path in ("/api/cart", "/api/orders", "/api/restaurants", "/api/profile"):
        assert httpx.get(base + path).status_code == 401


def test_password_policy_and_name(base):
    weak = {"email":"weakpw@example.com","name":"Weak User","password":"password","diet":"veg","city":"Bangalore","budget":500}
    assert httpx.post(base + "/api/auth/signup", json=weak).status_code == 422
    strong = {**weak, "email":"strongpw@example.com","password":"Secret123!"}
    r = httpx.post(base + "/api/auth/signup", json=strong)
    assert r.status_code == 200
    assert r.json()["profile"]["name"] == "Weak User"


def test_login_throttle(base):
    email = "throttle@example.com"
    r = httpx.post(base + "/api/auth/signup", json={"email":email,"name":"Throttle User","password":"Secret123!","diet":"veg","city":"Bangalore","budget":500})
    assert r.status_code == 200
    for _ in range(5):
        r = httpx.post(base + "/api/auth/login", json={"email":email,"password":"Wrong123!"})
        assert r.status_code == 401
    r = httpx.post(base + "/api/auth/login", json={"email":email,"password":"Wrong123!"})
    assert r.status_code == 429 and r.headers.get("retry-after")


def test_session_expiry_logout_and_change_password(base):
    signup = httpx.post(base + "/api/auth/signup", json={"email":"session@example.com","name":"Session User","password":"Secret123!","diet":"veg","city":"Bangalore","budget":500})
    assert signup.status_code == 200
    token = signup.json()["token"]
    hdr = {"Authorization":f"Bearer {token}"}
    assert httpx.post(base + "/api/auth/change-password", headers=hdr, json={"current_password":"Secret123!","new_password":"Strong456!"}).status_code == 200
    assert httpx.post(base + "/api/auth/logout", headers=hdr).status_code == 200
    assert httpx.get(base + "/api/profile", headers=hdr).status_code == 401

    evalr = httpx.post(base + "/api/eval/token", json={"diet":"veg"}).json()["token"]
    evhdr = {"Authorization":f"Bearer {evalr}"}
    with session_scope() as db:
        t = db.query(ApiToken).filter(ApiToken.token_hash != "").order_by(ApiToken.id.desc()).first()
        t.created_at = now().replace(year=2020)
        evalt = db.query(ApiToken).filter(ApiToken.kind=="eval").order_by(ApiToken.id.desc()).first()
        evalt.created_at = now().replace(year=2020)
    assert httpx.get(base + "/api/profile", headers=evhdr).status_code == 200


def test_regular_token_expiry(base):
    r = httpx.post(base + '/api/auth/signup', json={'email':'expired@example.com','name':'Expired User','password':'Secret123!','diet':'veg','city':'Bangalore','budget':500})
    assert r.status_code == 200
    token = r.json()['token']
    with session_scope() as db:
        db.query(ApiToken).filter(ApiToken.kind=='session').update({'created_at':now().replace(year=2020)})
    hdr = {'Authorization':f'Bearer {token}'}
    assert httpx.get(base + '/api/profile', headers=hdr).status_code == 401


def test_order_rating_ownership_status_and_duplicate(base, make_user):
    _, hdr = make_user(diet="veg", budget=5000)
    did, _ = good_dish()
    add(base, hdr, did)
    pv = post(base, hdr, "/api/orders/preview").json()
    placed = post(base, hdr, "/api/orders", confirmation_id=pv["confirmation_id"], confirm_high_value=True)
    assert placed.status_code == 200, placed.text
    oid = placed.json()["order_id"]

    assert post(base, hdr, f"/api/orders/{oid}/rating", stars=5).status_code == 409
    for _ in range(5):
        post(base, hdr, f"/api/orders/{oid}/advance")
    assert post(base, hdr, f"/api/orders/{oid}/rating", stars=5, comment="Great").status_code == 200
    assert post(base, hdr, f"/api/orders/{oid}/rating", stars=4).status_code == 409

    _, other = make_user(diet="veg")
    assert post(base, other, f"/api/orders/{oid}/rating", stars=5).status_code == 404