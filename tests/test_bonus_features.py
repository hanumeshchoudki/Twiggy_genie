import httpx

from app import services


def test_shared_group_member_profiles_and_peanut_safety(base, make_user):
    owner_token, owner_headers = make_user(diet="veg", allergens=[], budget=500)
    created = httpx.post(base + "/api/groups", headers=owner_headers, json={"restaurant_id": "R001"})
    assert created.status_code == 200
    code = created.json()["code"]

    chicken = httpx.post(base + "/api/groups/" + code + "/items",
                         json={"member_name":"Alex","diet":"nonveg","allergens":[],"dish_id":"D0005","qty":1})
    assert chicken.status_code == 200

    peanut_group = httpx.post(base + "/api/groups", headers=owner_headers, json={"restaurant_id": "R002"})
    peanut_code = peanut_group.json()["code"]
    peanut = httpx.post(base + "/api/groups/" + peanut_code + "/items",
                        json={"member_name":"Priya","diet":"veg","allergens":["peanut"],"dish_id":"D0041","qty":1})
    assert peanut.status_code == 422

    checkout = httpx.post(base + "/api/groups/" + code + "/checkout", headers=owner_headers)
    assert checkout.status_code == 200
    cart = httpx.get(base + "/api/cart", headers=owner_headers).json()
    chicken_item = next(i for i in cart["items"] if i["dish_id"] == "D0005")
    assert chicken_item["safe"] is True


def test_weather_now_and_fallback(base, monkeypatch):
    services._WEATHER_CACHE.clear()

    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {"current": {"temperature_2m": 24, "precipitation": 1.2, "weather_code": 61}}
    monkeypatch.setattr(services.httpx, "get", lambda *a, **k: Response())
    assert services.weather_now("Bangalore") == {"label": "rainy", "temp_c": 24}

    services._WEATHER_CACHE.clear()
    def fail(*a, **k):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(services.httpx, "get", fail)
    assert services.weather_now("Bangalore") is None


def test_explain_endpoint(base, make_user):
    _, headers = make_user(diet="veg", allergens=["peanut"], budget=500)
    r = httpx.get(base + "/api/explain", headers=headers, params={"dish_id":"D0041"})
    assert r.status_code == 200
    body = r.json()
    assert body["safe"] is False
    assert any(p["check"] == "allergen+diet" for p in body["proofs"])


def test_group_input_validation_and_public_privacy(base, make_user):
    _, headers = make_user(diet="veg", allergens=[], budget=500)
    created = httpx.post(base + "/api/groups", headers=headers, json={"restaurant_id":"R001"})
    assert created.status_code == 200
    code = created.json()["code"]

    public = httpx.get(base + "/api/groups/" + code)
    assert public.status_code == 200
    assert "allergens" not in public.text
    assert "owner_id" not in public.text

    bad_qty = httpx.post(base + "/api/groups/" + code + "/items",
                         json={"member_name":"Friend","diet":"veg","allergens":[],"dish_id":"D0001","qty":11})
    assert bad_qty.status_code == 422

    bad_name = httpx.post(base + "/api/groups/" + code + "/items",
                          json={"member_name":" ","diet":"veg","allergens":[],"dish_id":"D0001","qty":1})
    assert bad_name.status_code == 422
