from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import router
from .asgi_auth import MCPAuthMiddleware
from .mcp_server import mcp
from .seed import ensure_seeded

WEB = Path(__file__).resolve().parent.parent / "web"
mcp_app = mcp.streamable_http_app()  # must be created before session_manager is used


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_seeded()
    from sqlalchemy import text
    from .db import engine
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_status = "reachable"
    except Exception:
        db_status = "unreachable"
    from .models import Restaurant
    from .db import session_scope
    with session_scope() as db:
        restaurant_count = db.query(Restaurant).count()
    llm_mode = "llm" if __import__("os").getenv("LLM_API_KEY", "") else "rule"
    print(f"[startup] DB {db_status}; restaurants={restaurant_count}; MCP mounted=true; LLM mode={llm_mode}")
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", version="1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"], expose_headers=["mcp-session-id"])
app.include_router(router)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(
        WEB / "index.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"},
    )


@app.get("/g/{code}", include_in_schema=False)
def group_page(code: str):
    return FileResponse(WEB / "group.html")

app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")
app.mount("/", MCPAuthMiddleware(mcp_app))  # POST /mcp  (Streamable HTTP, bearer token required)
