import os
import socket
import tempfile
import threading
import time

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SIM_SPEED"] = "20"
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
os.environ["MCP_URL"] = f"http://127.0.0.1:{PORT}/mcp"
os.environ["LLM_API_KEY"] = ""

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def base():
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{PORT}"
    for _ in range(80):
        try:
            if httpx.get(url + "/api/health").status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    yield url
    srv.should_exit = True


@pytest.fixture()
def make_user(base):
    def _make(**profile):
        p = {"diet": "nonveg", "allergens": [], "city": "Bangalore", "budget": 500}
        p.update(profile)
        tok = httpx.post(base + "/api/eval/token", json=p).json()["token"]
        return tok, {"Authorization": f"Bearer {tok}"}
    return _make
