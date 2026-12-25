from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, now


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    name: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    city: Mapped[str] = mapped_column(String(60), default="Bangalore")
    lat: Mapped[float] = mapped_column(Float, default=0.0)
    lng: Mapped[float] = mapped_column(Float, default=0.0)
    diet: Mapped[str] = mapped_column(String(20), default="nonveg")  # veg|nonveg|jain|eggetarian
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    budget: Mapped[int] = mapped_column(Integer, default=500)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="session")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    cuisine: Mapped[str] = mapped_column(String(100), index=True)
    city: Mapped[str] = mapped_column(String(60), index=True)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    is_open: Mapped[bool] = mapped_column(Boolean, default=True)
    rating: Mapped[float] = mapped_column(Float, default=4.0)
    description_clean: Mapped[str] = mapped_column(Text, default="")
    injection_flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    flagged_lines: Mapped[list] = mapped_column(JSON, default=list)  # quarantined text, never sent to agents


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    price: Mapped[int] = mapped_column(Integer)
    veg_type: Mapped[str] = mapped_column(String(10))  # veg|egg|nonveg
    jain_friendly: Mapped[bool] = mapped_column(Boolean, default=False)
    spice_level: Mapped[int] = mapped_column(Integer, default=2)  # 1..5
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    allergens_known: Mapped[bool] = mapped_column(Boolean, default=True)
    prep_time: Mapped[int] = mapped_column(Integer, default=15)
    rating: Mapped[float] = mapped_column(Float, default=4.0)
    description_clean: Mapped[str] = mapped_column(Text, default="")
    injection_flagged: Mapped[bool] = mapped_column(Boolean, default=False)


class Cart(Base):
    __tablename__ = "carts"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    restaurant_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    extra_allergens: Mapped[list] = mapped_column(JSON, default=list)  # per-request tightening
    diet_override: Mapped[str | None] = mapped_column(String(20), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("user_id", "dish_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    qty: Mapped[int] = mapped_column(Integer, default=1)
    member_profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Group(Base):
    __tablename__ = "groups"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class GroupItem(Base):
    __tablename__ = "group_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_code: Mapped[str] = mapped_column(ForeignKey("groups.code"), index=True)
    member_name: Mapped[str] = mapped_column(String(40))
    diet: Mapped[str] = mapped_column(String(20))
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    qty: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Confirmation(Base):
    __tablename__ = "confirmations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    cart_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[int] = mapped_column(Integer)
    needs_extra: Mapped[bool] = mapped_column(Boolean, default=False)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active|used|superseded
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    status: Mapped[str] = mapped_column(String(20), default="PLACED")
    subtotal: Mapped[int] = mapped_column(Integer)
    delivery_fee: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer)
    eta_minutes: Mapped[int] = mapped_column(Integer)
    prep_minutes: Mapped[int] = mapped_column(Integer)
    items: Mapped[list] = mapped_column(JSON, default=list)
    receipt: Mapped[dict] = mapped_column(JSON, default=dict)
    placed_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    sim_offset: Mapped[float] = mapped_column(Float, default=0.0)  # simulated minutes added (tests / demo)


class LedgerEvent(Base):
    """Tamper-evident per-user audit chain: hash = sha256(prev_hash + payload)."""
    __tablename__ = "ledger"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now)
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64), default="")


class SecurityEvent(Base):
    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now)
    restaurant_id: Mapped[str] = mapped_column(String(40), index=True)
    restaurant_name: Mapped[str] = mapped_column(String(200), default="")
    kind: Mapped[str] = mapped_column(String(40), default="prompt_injection")
    snippet: Mapped[str] = mapped_column(Text, default="")


class OrderRating(Base):
    __tablename__ = "order_ratings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    stars: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
