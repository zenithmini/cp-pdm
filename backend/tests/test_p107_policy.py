"""P107：資料類別管控。不能送雲端的資料，雲端供應者一個請求都不能收到。"""

import ast
import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AiRequest, DocChunk
from app.services.ai import policy, providers
from app.services.ai import settings as ai_settings
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import upload_file

DRAWING = ["名稱：主殼\n圖號：RSH320AB0000\n材質：FC300"]


def put(client, admin, status=200, **cfg):
    r = client.put("/api/ai/settings", headers=admin, json=cfg)
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture
def wire(monkeypatch):
    """攔下所有對外連線。Ollama 回答一段話，其他一律記下來。"""
    calls = []

    def handler(req):
        calls.append(req)
        if req.url.path == "/api/embed":
            n = len(json.loads(req.content)["input"])
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]] * n})
        if req.url.path.endswith("/embeddings"):
            n = len(json.loads(req.content)["input"])
            return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(n)]})
        if req.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": '{"title": "主殼"}'}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"title": "主殼"}'}}]})

    providers.http_transport = httpx.MockTransport(handler)
    for k in ("openai_api_key", "anthropic_api_key"):
        monkeypatch.setattr(get_settings(), k, "test")
    yield lambda host=None: [c for c in calls if host is None or c.url.host == host]
    providers.http_transport = None


def test_drawing_never_leaves_by_default(client, admin, wire):
    doc = upload_file(client, admin, "RSH320AB0000", "主殼", "drawing_2d", "d.pdf", make_pdf(DRAWING))
    out = put(client, admin, provider="openai")
    assert out["config"]["cloud_data"] == ["standard", "catalog"]
    impact = {x["feature"]: x for x in out["impact"]}
    assert impact["ask"]["state"] == "ok" and impact["extract"]["state"] == "blocked" and impact["extract"]["blocked"] == ["圖面與其他文件"]

    r = client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin)
    assert r.status_code == 403 and "圖面與其他文件" in r.json()["detail"]
    r = client.post(f"/api/documents/{doc['id']}/ai/precheck", headers=admin)
    assert wire() == []  # 一個請求都沒有送出

    # 手動模式會把內容貼到外部，同樣擋下
    put(client, admin, provider="manual")
    assert client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).status_code == 403

    # 設了本機備用就改用本機，雲端仍然收不到
    out = put(client, admin, provider="openai", local_fallback=True)
    assert {x["feature"]: x["state"] for x in out["impact"]}["extract"] == "local"
    assert client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).status_code == 200
    assert len(wire("ollama") + wire("localhost")) == 1 and wire("api.openai.com") == []

    # 管理員開放圖面之後才會送雲端，並留下紀錄
    put(client, admin, provider="openai", cloud_data=["standard", "drawing"])
    assert client.post(f"/api/documents/{doc['id']}/ai/extract", headers=admin).status_code == 200
    assert len(wire("api.openai.com")) == 1
    with SessionLocal() as db:
        rows = db.scalars(select(AiRequest).order_by(AiRequest.id)).all()
        assert [(r.data, r.cloud) for r in rows] == [(["drawing"], False), (["drawing"], True)]


def test_embedding_follows_policy(client, admin, wire):
    upload_file(client, admin, "STD-001", "螺栓規範", "standard", "s.pdf", make_pdf(["M8 螺栓扭矩 30 N·m"]))
    upload_file(client, admin, "CAT-001", "軸承型錄", "catalog", "c.pdf", make_pdf(["軸承 6205-ZZ 內徑 25"]))
    ok = {"enabled": True, "provider": "openai"}
    put(client, admin, provider="off", cloud_data=["standard"], embedding=ok)
    sent = " ".join(c.content.decode("unicode_escape", "ignore") for c in wire("api.openai.com"))
    assert "M8" in sent and "6205-ZZ" not in sent
    with SessionLocal() as db:
        state = {c.document.doc_number: bool(c.embedding) for c in db.scalars(select(DocChunk)).all()}
    assert state == {"STD-001": True, "CAT-001": False}
    # 收回設計規範：已存的雲端向量刪除，關鍵字仍找得到
    put(client, admin, provider="off", cloud_data=[], embedding=ok)
    with SessionLocal() as db:
        assert not any(c.embedding for c in db.scalars(select(DocChunk)).all())


def test_ai_ocr_uses_local_engine_for_blocked_documents(client, admin, monkeypatch):
    from app.services import content

    seen = []
    monkeypatch.setattr(content, "ocr_image", lambda db, png, cfg: seen.append(cfg["ocr"]["engine"]) or "掃描的文字內容，夠長才會採用的一段話")
    monkeypatch.setattr(get_settings(), "openai_api_key", "test")
    put(client, admin, provider="openai", ocr={"engine": "ai"})
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(buf, "PDF")
    upload_file(client, admin, "RSH320AC0000", "掃描圖", "drawing_2d", "a.pdf", buf.getvalue())
    Image.new("RGB", (101, 100), "white").save(buf := io.BytesIO(), "PDF")
    upload_file(client, admin, "STD-009", "掃描規範", "standard", "b.pdf", buf.getvalue())
    assert set(seen[:1]) == {"local"} and set(seen[1:]) == {"ai"}


def test_choose_and_validation(client, admin):
    def cfg(**kw):
        return ai_settings._merge(ai_settings.DEFAULTS, kw)

    assert policy.choose(cfg(provider="openai"), "ask", ["standard"]) == "openai"
    assert policy.choose(cfg(provider="ollama"), "extract", ["drawing"]) == "ollama"
    assert policy.choose(cfg(provider="openai", local_fallback=True), "ask", ["standard"], "local") == "ollama"
    for kw, prefer in (({"provider": "openai"}, "local"), ({"provider": "ollama"}, "cloud"),
                       ({"provider": "openai", "local_fallback": True}, "cloud")):
        with pytest.raises(providers.AiError):
            policy.choose(cfg(**kw), "ask", ["drawing"], prefer)
    with pytest.raises(ValueError):
        policy.choose(cfg(provider="openai"), "ask", ["打錯字"])
    put(client, admin, 422, provider="off", cloud_data=["secret"])
    put(client, admin, 422, provider="off", chat_days=1)
    st = client.get("/api/ai/status", headers=admin).json()
    assert st["features"]["ask"]["mode"] == "off"


def test_tables_cover_everything():
    from app.models import DocType
    from app.services.knowledge import SOURCES

    assert {policy.doc_class(t) for t in DocType} <= set(policy.CLASSES)
    assert {policy.hit_class(k, {"doc_type": "other"}) for k in SOURCES} <= set(policy.CLASSES)
    assert set(SOURCES) - {"document"} == set(policy.KNOWLEDGE)
    assert set(policy.FEATURE_DATA) == set(ai_settings.FEATURES) == set(ai_settings.DEFAULTS["features"])


def test_every_call_declares_data():
    """新增 AI 功能時忘了標資料類別，這裡會失敗。"""
    root = Path(__file__).parent.parent / "app"
    found, direct = 0, []
    for p in root.rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        if "app.services.ai" not in text and "services/ai" not in str(p):
            continue
        tree = ast.parse(text)
        names = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "app.services.ai.run" for a in n.names}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in names & {"run", "embed"}:
                found += 1
                assert any(k.arg == "data" for k in n.keywords), f"{p}:{n.lineno} 沒有標明資料類別"
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("complete", "embed") \
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == "provider":
                direct.append(p.name)
    assert found >= 18 and set(direct) == {"run.py"}  # 只有 run.py 可以直接呼叫供應者
