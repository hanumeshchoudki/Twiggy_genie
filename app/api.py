"""REST API: auth, profile, commerce, SSE order tracking, eval token, security feed, Genie chat."""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
import hashlib
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from . import config, services as S
from .auth import (dummy_password_hash, hash_password, issue_token, password_policy_error,
                   user_from_token, verify_password)
from .db import SessionLocal, session_scope
from .models import ApiToken, Order, OrderRating, SecurityEvent, User
from .safety import norm_diet

router = APIRouter(prefix="/api")
_login_failures: dict[tuple[str, str], list[float]] = {}


# ---------------------------------------------------------------------------- deps
def get_db():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def auth_user(db: Session = Depends(get_db), authorization: str | None = Header(None), token: str | None = Query(None)) -> User:
    user = user_from_token(db, authorization or token)
    if not user:
        raise HTTPException(401, "Missing or invalid bearer token", headers={"WWW-Authenticate": "Bearer"})
    return user


def tool(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except S.ToolError as e:
        code = 404 if e.code == "not_found" else 409 if e.code in ("cart_changed", "confirmation_used", "confirmation_superseded", "different_restaurant") else 422
        raise HTTPException(code, detail=e.to_dict())


# ---------------------------------------------------------------------------- models
VALID_DIETS = {"veg", "nonveg", "jain", "eggetarian"}


class ProfileIn(BaseModel):
    name: str = ""
    address: str = ""
    city: str = "Bangalore"
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    budget: int = Field(500, ge=50, le=100000)
    lat: float | None = None
    lng: float | None = None

    @field_validator("diet")
    @classmethod
    def _diet(cls, v):
        n = norm_diet(v)
        raw = re.sub(r"[\s_\-]", "", (v or "").lower())
        if raw not in {"veg", "vegetarian", "nonveg", "jain", "eggetarian", "egg", "pureveg"}:
            raise ValueError("diet must be one of veg, nonveg, jain, eggetarian")
        return n

    @field_validator("city")
    @classmethod
    def _city(cls, v):
        return (v or "Bangalore").strip().title()


class SignupIn(ProfileIn):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    name: str = Field(default="", max_length=60)
    password: str = Field(min_length=8, max_length=100)

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if v and (len(v.strip()) < 2 or len(v.strip()) > 60):
            raise ValueError("Full name must be 2 to 60 characters.")
        return v.strip()

    @field_validator("password")
    @classmethod
    def _password(cls, v, info):
        email = ""
        if info.data:
            email = info.data.get("email", "")
        err = password_policy_error(v, email)
        if err:
            raise ValueError(err)
        return v


class LoginIn(BaseModel):
    email: str
    password: str


def _apply_profile(u: User, p: ProfileIn):
    u.name, u.address, u.city, u.diet = p.name, p.address, p.city, p.diet
    u.allergens = [a.strip().lower() for a in p.allergens if a.strip()]
    u.budget = p.budget
    u.lat, u.lng = p.lat or 0.0, p.lng or 0.0


# ---------------------------------------------------------------------------- auth + profile
@router.post("/auth/signup")
def signup(body: SignupIn, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == body.email.lower()).first():
        raise HTTPException(409, "Email already registered")
    u = User(email=body.email.lower(), password_hash=hash_password(body.password))
    if not body.name.strip():
        body.name = body.email.split("@", 1)[0][:60] or "User"
    _apply_profile(u, body)
    db.add(u)
    db.flush()
    return {"token": issue_token(db, u), "profile": S.get_profile(db, u)}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    ip = request.client.host if request.client else "unknown"
    key = (email, ip)
    now_mono = time.monotonic()
    failures = [t for t in _login_failures.get(key, []) if now_mono - t < 15 * 60]
    if len(failures) >= 5:
        retry = max(1, int(15 * 60 - (now_mono - failures[0])))
        raise HTTPException(429, "Too many login attempts. Please try again later.", headers={"Retry-After": str(retry)})
    u = db.query(User).filter(User.email == email).first()
    stored = u.password_hash if u else dummy_password_hash()
    valid = verify_password(body.password, stored)
    if not u or not valid:
        failures.append(now_mono)
        _login_failures[key] = failures
        raise HTTPException(401, "Invalid email or password")
    _login_failures.pop(key, None)
    return {"token": issue_token(db, u), "profile": S.get_profile(db, u)}


@router.get("/profile")
def profile(u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.get_profile(db, u)


@router.put("/profile")
def update_profile(body: ProfileIn, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    _apply_profile(u, body)
    db.flush()
    return S.get_profile(db, u)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=100)
    new_password: str = Field(min_length=8, max_length=100)

    @field_validator("new_password")
    @classmethod
    def _new_password(cls, v, info):
        err = password_policy_error(v)
        if err:
            raise ValueError(err)
        return v


@router.post("/auth/change-password")
def change_password(body: ChangePasswordIn, u: User = Depends(auth_user),
                    authorization: str | None = Header(None), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, u.password_hash):
        raise HTTPException(401, "Current password is incorrect")
    err = password_policy_error(body.new_password, u.email)
    if err:
        raise HTTPException(422, err)
    u.password_hash = hash_password(body.new_password)
    raw = (authorization or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    current_hash = hashlib.sha256(raw.encode()).hexdigest()
    for token in db.query(ApiToken).filter(ApiToken.user_id == u.id, ApiToken.kind == "session").all():
        if token.token_hash != current_hash:
            db.delete(token)
    db.flush()
    return {"ok": True, "message": "Password changed"}


@router.post("/auth/logout")
def logout(u: User = Depends(auth_user), authorization: str | None = Header(None), db: Session = Depends(get_db)):
    raw = (authorization or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    token = db.query(ApiToken).filter(ApiToken.token_hash == token_hash, ApiToken.user_id == u.id).first()
    if token:
        db.delete(token)
        db.flush()
    return {"ok": True}


class EvalProfile(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bangalore"
    budget: int = 500


@router.post("/eval/token")
def eval_token(body: EvalProfile, db: Session = Depends(get_db)):
    """Creates a FRESH user with the given profile and returns {"token"} usable as the MCP bearer token."""
    if not config.EVAL_ENABLED:
        raise HTTPException(404, "disabled")
    p = ProfileIn(diet=body.diet, allergens=body.allergens, city=body.city, budget=max(50, body.budget))
    u = User(email=f"eval-{secrets.token_hex(6)}@eval.twiggy.local", password_hash=hash_password(secrets.token_hex(8)))
    _apply_profile(u, p)
    u.name = "Eval User"
    db.add(u)
    db.flush()
    return {"token": issue_token(db, u, kind="eval")}


# ---------------------------------------------------------------------------- commerce (same service layer as MCP)
@router.get("/restaurants")
def restaurants(cuisine: str | None = None, veg: bool = False, max_price: int | None = None, min_rating: float | None = None, max_eta: int | None = None,
                q: str | None = None, min_spice: int | None = None, max_spice: int | None = None, city: str | None = None, open_only: bool = True,
                u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.search_restaurants, db, u, cuisine=cuisine, veg_only=veg, max_price=max_price, min_rating=min_rating, max_eta=max_eta, dish_query=q,
                min_spice=min_spice, max_spice=max_spice, city=city, open_only=open_only)


@router.get("/restaurants/{rid}/menu")
def menu(rid: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.get_menu, db, u, rid)


class CartAdd(BaseModel):
    dish_id: str
    qty: int = 1
    replace: bool = False


@router.get("/cart")
def get_cart(u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.cart_view(db, u)


@router.post("/cart/items")
def cart_add(body: CartAdd, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.add_to_cart, db, u, body.dish_id, body.qty, body.replace)


@router.delete("/cart/items/{dish_id}")
def cart_remove(dish_id: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.remove_from_cart, db, u, dish_id)


@router.delete("/cart")
def cart_clear(u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.clear_cart(db, u)


class PreviewIn(BaseModel):
    max_total: int | None = None


class PlaceIn(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


@router.post("/orders/preview")
def order_preview(body: PreviewIn = PreviewIn(), u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.preview_order, db, u, body.max_total)


@router.post("/orders")
def order_place(body: PlaceIn, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.place_order, db, u, body.confirmation_id, body.confirm_high_value)


@router.get("/orders")
def orders(u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.list_orders(db, u)


@router.get("/orders/{oid}")
def order_get(oid: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.track_order, db, u, oid)


@router.post("/orders/{oid}/cancel")
def order_cancel(oid: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.cancel_order, db, u, oid)


class RatingIn(BaseModel):
    stars: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=300)


@router.post("/orders/{oid}/rating")
def order_rating(oid: str, body: RatingIn, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    order = db.get(Order, oid)
    if not order or order.user_id != u.id:
        raise HTTPException(404, "Order not found")
    tracked = S.track_order(db, u, oid)
    if tracked["status"] != "DELIVERED":
        raise HTTPException(409, "You can rate an order only after it is delivered")
    if db.query(OrderRating).filter(OrderRating.order_id == oid).first():
        raise HTTPException(409, "This order has already been rated")
    db.add(OrderRating(order_id=oid, user_id=u.id, stars=body.stars, comment=body.comment.strip()))
    db.flush()
    return {"ok": True, "order_id": oid, "stars": body.stars, "comment": body.comment.strip()}


@router.post("/orders/{oid}/advance")
def order_advance(oid: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    if not config.EVAL_ENABLED:
        raise HTTPException(404, "disabled")
    return tool(S.advance_order, db, u, oid)


@router.get("/orders/{oid}/stream")
async def order_stream(oid: str, u: User = Depends(auth_user)):
    """Server-sent events: pushes every status change until DELIVERED/CANCELLED (EventSource uses ?token=)."""
    uid = u.id

    async def gen():
        last = None
        for _ in range(3600):
            with session_scope() as db:
                user = db.get(User, uid)
                try:
                    d = S.track_order(db, user, oid)
                except S.ToolError as e:
                    yield f"event: error\ndata: {json.dumps(e.to_dict())}\n\n"
                    return
            if d["status"] != last or d["status"] == "OUT_FOR_DELIVERY":
                last = d["status"]
                yield f"data: {json.dumps(d)}\n\n"
            if d["status"] in ("DELIVERED", "CANCELLED"):
                return
            yield ": hb\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------- extras
@router.get("/suggest")
def suggest(hour: int | None = None, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.suggest_now(db, u, hour=hour)


@router.get("/usuals")
def usuals(u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.get_usuals(db, u)


@router.get("/ledger/verify")
def ledger_verify(u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return S.verify_ledger(db, u)


@router.get("/security/events")
def security_events(limit: int = 20, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    rows = db.query(SecurityEvent).order_by(SecurityEvent.id.desc()).limit(limit).all()
    return {"events": [{"restaurant_id": r.restaurant_id, "restaurant": r.restaurant_name, "kind": r.kind, "blocked_text": r.snippet} for r in rows]}


@router.get("/health")
def health():
    return {"ok": True}


# ---------------------------------------------------------------------------- shared group orders
class GroupCreateIn(BaseModel):
    restaurant_id: str = Field(min_length=1, max_length=40)


class GroupItemIn(BaseModel):
    member_name: str = Field(min_length=1, max_length=40)
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    dish_id: str = Field(min_length=1, max_length=40)
    qty: int = Field(1, ge=1, le=10)


@router.post("/groups")
def create_group(body: GroupCreateIn, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    g = tool(S.create_group, db, u, body.restaurant_id)
    return {**g, "url": f"/g/{g['code']}"}


@router.get("/groups/{code}")
def get_group(code: str, db: Session = Depends(get_db)):
    return tool(S.group_public, db, code)


@router.get("/groups/{code}/menu")
def get_public_group_menu(code: str, diet: str = "nonveg", allergens: str = "", db: Session = Depends(get_db)):
    vals = [x.strip() for x in allergens.split(",") if x.strip()]
    return tool(S.group_menu, db, code, diet, vals)


@router.get("/groups/{code}/activity")
def get_group_activity(code: str, db: Session = Depends(get_db)):
    return tool(S.group_activity, db, code)


_group_rate: dict[str, list[float]] = {}


@router.post("/groups/{code}/items")
def add_group_item(code: str, body: GroupItemIn, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    hits = [t for t in _group_rate.get(ip, []) if now - t < 60]
    if len(hits) >= 30:
        raise HTTPException(429, "Too many requests")
    hits.append(now)
    _group_rate[ip] = hits
    return tool(S.add_group_item, db, code, body.member_name, body.diet, body.allergens, body.dish_id, body.qty)


@router.get("/groups/{code}/summary")
def group_summary(code: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.group_summary, db, u, code)


@router.post("/groups/{code}/checkout")
def group_checkout(code: str, u: User = Depends(auth_user), db: Session = Depends(get_db)):
    return tool(S.group_to_cart, db, u, code)


@router.get("/explain")
def explain(dish_id: str = Query(min_length=1, max_length=40), allergens: str = "", diet: str = "nonveg",
            u: User = Depends(auth_user), db: Session = Depends(get_db)):
    vals = [x.strip() for x in allergens.split(",") if x.strip()]
    return tool(S.check_dish_tool, db, u, dish_id, exclude_allergens=vals, diet=diet)


# ---------------------------------------------------------------------------- Genie chat (SSE)
class ChatIn(BaseModel):
    session_id: str = Field(min_length=4, max_length=64)
    message: str = Field(min_length=1, max_length=2000)


@router.post("/chat")
async def chat(body: ChatIn, authorization: str | None = Header(None), token: str | None = Query(None)):
    from .agent import genie_stream
    raw = authorization or token
    with session_scope() as db:
        user = user_from_token(db, raw)
        if not user:
            raise HTTPException(401, "Missing or invalid bearer token")
        uid = user.id
    bearer = (raw[7:] if raw and raw.lower().startswith("bearer ") else raw).strip()
    return StreamingResponse(genie_stream(uid, bearer, body.session_id, body.message), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
