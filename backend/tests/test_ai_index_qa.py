"""P5：全文索引、關鍵字／向量搜尋、規範問答與各家供應者的請求格式。"""

import base64
import io
import json
from types import SimpleNamespace

import httpx
import pytest

from app.config import get_settings
from app.services.ai import providers
from app.services.ai.policy import CLASSES as ALL_DATA
from app.services.ai.text import bm25_rank, chunk_pages, extract_pages, tokenize
from tests.pdf_helpers import make_pdf

SPEC_PAGES = [
    "設計規範 螺栓鎖附\nM8 螺栓鎖附扭力為 25 N·m，需使用彈簧墊圈。",
    "表面處理\n不鏽鋼零件一律鈍化處理，鋁件採陽極處理。",
]


def set_ai(client, admin, **cfg):
    cfg.setdefault("cloud_data", list(ALL_DATA))  # 資料類別管控另在 test_p107_policy.py 測
    r = client.put("/api/ai/settings", headers=admin, json=cfg)
    assert r.status_code == 200, r.text
    return r.json()


def upload_file(client, headers, number, title, doc_type, filename, content):
    r = client.post(
        "/api/documents",
        headers=headers,
        data={"title": title, "doc_type": doc_type, "doc_number": number},
        files={"file": (filename, content)},
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def spec_doc(client, admin):
    return upload_file(client, admin, "STD-001", "螺栓鎖附規範", "standard", "std.pdf", make_pdf(SPEC_PAGES))


# ---------------------------------------------------------------- 文字抽取與排序


def test_extract_txt_docx_xlsx():
    assert extract_pages("第一行\n第二行".encode(), "a.txt") == [(0, "第一行\n第二行")]
    import docx
    import openpyxl

    d = docx.Document()
    d.add_paragraph("軸承選用規範")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text = "6204ZZ"
    t.rows[0].cells[1].text = "內徑 20"
    buf = io.BytesIO()
    d.save(buf)
    text = extract_pages(buf.getvalue(), "a.docx")[0][1]
    assert "軸承選用規範" in text and "6204ZZ" in text and "內徑 20" in text

    wb = openpyxl.Workbook()
    wb.active.append(["型號", "負荷"])
    wb.active.append(["6204ZZ", 12.8])
    buf = io.BytesIO()
    wb.save(buf)
    assert "6204ZZ" in extract_pages(buf.getvalue(), "a.xlsx")[0][1]
    assert extract_pages(b"\x00\x01", "a.dwg") == []


def test_pdf_pages_and_chunks():
    pages = extract_pages(make_pdf(SPEC_PAGES), "a.pdf")
    assert [p for p, _ in pages] == [1, 2]
    chunks = chunk_pages([(1, "甲" * 2000)])
    assert len(chunks) >= 3 and all(c[0] == 1 for c in chunks)
    assert all(len(c[2]) <= 800 for c in chunks)


def test_tokenize_and_bm25():
    assert tokenize("M8 螺栓扭力") == ["m8", "螺栓", "栓扭", "扭力"]
    docs = ["鋁件陽極處理", "M8 螺栓扭力 25 N·m", "螺栓材質 SCM435"]
    scores = bm25_rank("M8 螺栓扭力", docs)
    assert scores.index(max(scores)) == 1 and scores[0] == 0


# ---------------------------------------------------------------- 設定與權限


def test_settings_admin_only_and_status(client, admin, make_user):
    eng = make_user("eng")
    assert client.get("/api/ai/settings", headers=eng).status_code == 403
    assert client.put("/api/ai/settings", headers=eng, json={"provider": "fake"}).status_code == 403
    assert client.get("/api/ai/status", headers=eng).json()["features"]["ask"]["mode"] == "off"

    out = client.get("/api/ai/settings", headers=admin).json()
    claude = next(p for p in out["providers"] if p["name"] == "claude")
    assert claude["available"] is False and "PDM_ANTHROPIC_API_KEY" in claude["reason"]
    # 沒有金鑰的供應者不能選
    r = client.put("/api/ai/settings", headers=admin, json={"provider": "openai"})
    assert r.status_code == 422 and "PDM_OPENAI_API_KEY" in r.json()["detail"]

    set_ai(client, admin, provider="manual", features={"extract": "fake"})
    st = client.get("/api/ai/status", headers=eng).json()["features"]
    assert st["ask"]["mode"] == "manual" and st["extract"]["mode"] == "api"
    logs = client.get("/api/audit", headers=admin, params={"action": "ai_settings"}).json()
    assert logs


def test_ask_off_returns_409(client, admin, spec_doc):
    r = client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓扭力"})
    assert r.status_code == 409


# ---------------------------------------------------------------- 索引與問答


def test_index_and_ask_with_citation(client, admin, spec_doc):
    set_ai(client, admin, provider="fake")
    st = client.get("/api/ai/index", headers=admin).json()
    assert st["versions"].get("done") == 1 and st["chunks"] >= 2

    r = client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓的鎖附扭力是多少？", "scope": "standard"})
    assert r.status_code == 200, r.text
    out = r.json()
    top = out["sources"][0]
    assert top["document_id"] == spec_doc["id"] and top["page"] == 1 and "25 N·m" in top["text"]
    assert out["cited"] == [1] and "[1]" in out["answer"]

    # 型錄範圍找不到
    r = client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓扭力", "scope": "catalog"})
    assert r.json()["sources"] == []

    usage = client.get("/api/ai/usage", headers=admin).json()
    assert usage["rows"][0]["provider"] == "fake" and usage["rows"][0]["requests"] == 1


def test_reindex_after_checkin_and_skip_drawings(client, admin, spec_doc):
    set_ai(client, admin, provider="fake")
    upload_file(client, admin, "RSH320AB0000", "主殼", "drawing_2d", "d.pdf", make_pdf(["M8 螺栓 主殼圖面"]))
    assert client.post(f"/api/documents/{spec_doc['id']}/checkout", headers=admin).status_code == 200
    new = make_pdf(["設計規範 螺栓鎖附（修訂）\nM8 螺栓鎖附扭力改為 28 N·m。"])
    r = client.post(f"/api/documents/{spec_doc['id']}/checkin", headers=admin, files={"file": ("std.pdf", new)})
    assert r.status_code == 201, r.text

    out = client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓扭力"}).json()
    texts = " ".join(s["text"] for s in out["sources"])
    assert "28 N·m" in texts and "25 N·m" not in texts  # 舊版段落已刪除
    assert all(s["document_id"] == spec_doc["id"] for s in out["sources"])  # 圖面不索引


def test_scanned_pdf_marked_no_text(client, admin):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(buf, "PDF")
    upload_file(client, admin, "STD-002", "掃描規範", "standard", "scan.pdf", buf.getvalue())
    st = client.get("/api/ai/index", headers=admin).json()
    assert st["versions"].get("no_text") == 1 and st["problems"][0]["status"] == "no_text"


def test_vector_search_mode(client, admin, spec_doc):
    providers.override("ollama", providers.FakeProvider("fake"))
    try:
        out = set_ai(client, admin, provider="fake", embedding={"enabled": True, "provider": "ollama"})
        assert out["reindexing"] == 1
        st = client.get("/api/ai/index", headers=admin).json()
        assert st["embedded"] == st["chunks"] > 0
        r = client.post("/api/ai/ask", headers=admin, json={"question": "不鏽鋼 鈍化"}).json()
        assert r["sources"][0]["page"] == 2
    finally:
        providers.override("ollama", None)


def test_manual_mode_returns_prompt(client, admin, spec_doc):
    set_ai(client, admin, provider="manual")
    out = client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓扭力"}).json()
    m = out["manual"]
    assert m["task"] == "ask" and "25 N·m" in m["prompt"] and "[1]" in m["prompt"] and not m["expects_json"]
    assert out["sources"]


def test_monthly_limit(client, admin, spec_doc):
    set_ai(client, admin, provider="fake", monthly_token_limit=1)
    assert client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓扭力"}).status_code == 200
    r = client.post("/api/ai/ask", headers=admin, json={"question": "M8 螺栓扭力"})
    assert r.status_code == 429


def test_engineer_can_ask_viewer_cannot_extract(client, admin, make_user, spec_doc):
    set_ai(client, admin, provider="fake")
    viewer = make_user("viewer", role="viewer")
    assert client.post("/api/ai/ask", headers=viewer, json={"question": "M8"}).status_code == 200
    assert client.post(f"/api/documents/{spec_doc['id']}/ai/extract", headers=viewer).status_code == 403


# ---------------------------------------------------------------- 各家供應者（模擬 HTTP）


SOURCES = [{"kind": "source", "title": "STD-001 規範（00 版，第 1 頁）", "text": "M8 扭力 25 N·m"}, {"kind": "text", "text": "問題：M8 扭力？"}]
PDF_PART = {"kind": "pdf", "name": "d.pdf", "data": make_pdf(["名稱：主殼"])}
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"], "additionalProperties": False}


@pytest.fixture
def http():
    calls = []

    def use(handler):
        def wrapped(request):
            calls.append(request)
            return handler(request)

        providers.http_transport = httpx.MockTransport(wrapped)
        return calls

    yield use
    providers.http_transport = None


@pytest.fixture
def keys(monkeypatch):
    s = get_settings()
    for k in ("anthropic_api_key", "openai_api_key", "gemini_api_key", "xai_api_key"):
        monkeypatch.setattr(s, k, f"test-{k}")


def _cfg(**kw):
    from app.services.ai.settings import DEFAULTS, _merge

    return _merge(DEFAULTS, kw)


def test_openai_request_and_citations(http, keys):
    calls = http(
        lambda r: httpx.Response(
            200, json={"model": "gpt-x", "choices": [{"message": {"content": "扭力 25 N·m [1]"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        )
    )
    p = providers.get_provider(_cfg(), "openai")
    res = p.complete("系統", SOURCES, cite=True)
    assert res.cited == [1] and res.input_tokens == 10
    req = calls[0]
    assert str(req.url) == "https://api.openai.com/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer test-openai_api_key"
    body = json.loads(req.content)
    assert body["model"] == "gpt-5.6-sol" and "[編號]" in body["messages"][0]["content"]
    assert "M8 扭力 25 N·m" in body["messages"][1]["content"][0]["text"]

    calls.clear()
    http(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": '{"title": "主殼"}'}}]}))
    res = p.complete("系統", [PDF_PART], schema=SCHEMA)
    assert res.data == {"title": "主殼"}


def test_openai_pdf_as_file_and_json_schema(http, keys):
    calls = http(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": '{"title": "主殼"}'}}]}))
    providers.get_provider(_cfg(), "openai").complete("系統", [PDF_PART], schema=SCHEMA)
    body = json.loads(calls[0].content)
    f = body["messages"][1]["content"][0]
    assert f["type"] == "file" and f["file"]["file_data"].startswith("data:application/pdf;base64,")
    assert body["response_format"]["json_schema"]["strict"] is True


def test_grok_sends_text_and_images(http, keys):
    calls = http(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": '{"title": "主殼"}'}}]}))
    res = providers.get_provider(_cfg(), "grok").complete("系統", [PDF_PART], schema=SCHEMA)
    assert res.data["title"] == "主殼"
    req = calls[0]
    assert str(req.url) == "https://api.x.ai/v1/chat/completions" and req.headers["authorization"] == "Bearer test-xai_api_key"
    content = json.loads(req.content)["messages"][1]["content"]
    assert "名稱：主殼" in content[0]["text"] and content[1]["type"] == "image_url"


def test_gemini_request(http, keys):
    calls = http(
        lambda r: httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"title": "主殼"}'}]}}],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
                "modelVersion": "gemini-x",
            },
        )
    )
    res = providers.get_provider(_cfg(), "gemini").complete("系統", [PDF_PART], schema=SCHEMA)
    assert res.data == {"title": "主殼"} and res.input_tokens == 7 and res.model == "gemini-x"
    req = calls[0]
    assert req.url.path.endswith("/models/gemini-3.5-flash:generateContent")
    assert req.headers["x-goog-api-key"] == "test-gemini_api_key"
    body = json.loads(req.content)
    assert body["contents"][0]["parts"][0]["inline_data"]["mime_type"] == "application/pdf"
    assert "additionalProperties" not in body["generationConfig"]["responseSchema"]

    http(lambda r: httpx.Response(400, json={"error": {"message": "API key not valid"}}))
    with pytest.raises(providers.AiError) as e:
        providers.get_provider(_cfg(), "gemini").complete("系統", SOURCES)
    assert "API key not valid" in e.value.message


def test_ollama_chat_and_embed(http):
    def handler(r):
        if r.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})
        return httpx.Response(200, json={"message": {"content": "答案 [1]"}, "prompt_eval_count": 4, "eval_count": 2})

    calls = http(handler)
    p = providers.get_provider(_cfg(ollama_url="http://gpu-box:11434"), "ollama")
    res = p.complete("系統", SOURCES + [PDF_PART], cite=True)
    assert res.cited == [1]
    body = json.loads(calls[0].content)
    assert str(calls[0].url) == "http://gpu-box:11434/api/chat" and body["model"] == "qwen3"
    assert "名稱：主殼" in body["messages"][1]["content"]  # PDF 只送文字層
    assert p.embed(["x"], "bge-m3") == [[0.1, 0.2]]


def test_claude_citations(monkeypatch, keys):
    import anthropic

    seen = {}

    class FakeMessages:
        def create(self, **kw):
            seen.update(kw)
            cite = SimpleNamespace(document_index=0)
            return SimpleNamespace(
                stop_reason="end_turn",
                model="claude-opus-5-5",
                usage=SimpleNamespace(input_tokens=11, output_tokens=6),
                content=[
                    SimpleNamespace(type="text", text="扭力為 25 N·m", citations=[cite]),
                    SimpleNamespace(type="text", text="。", citations=None),
                ],
            )

    class FakeClient:
        def __init__(self, **kw):
            self.messages = FakeMessages()
            self.beta = SimpleNamespace(messages=FakeMessages())

    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    res = providers.get_provider(_cfg(), "claude").complete("系統", SOURCES, cite=True)
    assert res.text == "扭力為 25 N·m[1]。" and res.cited == [1] and res.input_tokens == 11
    doc = seen["messages"][0]["content"][0]
    assert doc["type"] == "document" and doc["citations"] == {"enabled": True}
    assert seen["model"] == "claude-opus-5-5" and seen["fallbacks"] == "default"

    seen.clear()
    FakeMessages.create = lambda self, **kw: (
        seen.update(kw),
        SimpleNamespace(
            stop_reason="end_turn",
            model="m",
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
            content=[SimpleNamespace(type="text", text='{"title": "主殼"}', citations=None)],
        ),
    )[1]
    res = providers.get_provider(_cfg(), "claude").complete("系統", [PDF_PART], schema=SCHEMA)
    assert res.data == {"title": "主殼"}
    assert seen["output_config"]["format"]["schema"] == SCHEMA
    pdf = seen["messages"][0]["content"][0]
    assert pdf["source"]["media_type"] == "application/pdf" and base64.b64decode(pdf["source"]["data"]).startswith(b"%PDF")


def test_parse_json_tolerates_fences():
    assert providers.parse_json('好的：\n```json\n{"a": "1"}\n```') == {"a": "1"}
    with pytest.raises(providers.AiError):
        providers.parse_json("不是 JSON")

