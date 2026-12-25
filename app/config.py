import os
from pathlib import Path

from dotenv import dotenv_values

_local_env = dotenv_values(Path(__file__).resolve().parent.parent / ".env.local")
DATABASE_URL = (
    os.getenv("DATABASE_URL")
    or _local_env.get("DATABASE_URL")
    or "sqlite:///./twiggy.db"
)
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg2://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1)

SIM_SPEED = float(os.getenv("SIM_SPEED", "20"))
CONFIRM_TTL_SECONDS = int(os.getenv("CONFIRM_TTL_SECONDS", "300"))
HIGH_VALUE_LIMIT = int(os.getenv("HIGH_VALUE_LIMIT", "2000"))
DELIVERY_FEE = int(os.getenv("DELIVERY_FEE", "0"))
EVAL_ENABLED = os.getenv("EVAL_ENABLED", "1") == "1"
MAX_QTY_PER_ITEM = 25

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")
LLM_PRICE_IN = float(os.getenv("LLM_PRICE_IN", "0.59"))
LLM_PRICE_OUT = float(os.getenv("LLM_PRICE_OUT", "0.79"))
MCP_URL = os.getenv("MCP_URL", f"http://127.0.0.1:{os.getenv('PORT', '8000')}/mcp")

CITY_CENTROIDS = {
    "bangalore": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}
