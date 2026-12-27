"""P107：AI 助理對話——找資料、追問、權限、停止、中斷、重送、回饋與各家串流格式。"""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AiConversation, AiTurn, Document, User, utcnow
from app.services.ai import chat, providers
from app.services.ai.policy import CLASSES as ALL_DATA
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import SCHEMA, SOURCES, _cfg, http, keys, upload_file  # noqa: F401

A = "/api/ai/chat"
n = iter(range(10**6))


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(get_settings(), "openai_api_key", "test")


def set_ai(client, admin, **cfg):
    cfg.setdefault("cloud_data", list(ALL_DATA))
    return ok(client.put("/api/ai/settings", headers=admin, json=cfg))


def ask(client, h, question, status=202, **kw):
    kw.setdefault("request_id", f"request-{next(n)}")
    return ok(client.post(A, headers=h, json={"question": question, **kw}), status)


class Script(providers.FakeProvider):
    """記下每次收到的內容；answer 可以是文字或函式。"""

    def __init__(self, answer="扭力是 25 N·m [1]"):
        super().__init__("script")
        self.answer, self.calls = answer, []

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        self.calls.append({"system": system, "parts": parts, "history": history or []})
        text = self.answer(on_text) if callable(self.answer) else self.answer
        return providers.AiResult(text=text, provider=self.name, model="m", cited=providers.cited_numbers(text, 10))


@pytest.fixture
def bot():
    b = Script()
    yield b
    for k in ("openai", "ollama"):
        providers.override(k, None)


@pytest.fixture
def lib(client, admin):
    std = upload_file(client, admin, "STD-001", "螺栓鎖附規範", "standard", "s.pdf",
                      make_pdf(["M8 螺栓鎖附扭力為 25 N·m。", "滾子從動件預壓量 0.010 mm。"]))
    dwg = upload_file(client, admin, "RSH320AB0000", "主殼", "drawing_2d", "d.pdf", make_pdf(["主殼 材質 FC300 螺栓孔 M8"]))
    return {"std": std, "dwg": dwg}


def test_ask_followup_and_numbers(client, admin, lib, bot):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    t = ask(client, admin, "M8 螺栓鎖附扭力是多少？")
    assert t["status"] == "done" and t["answer"].startswith("扭力") and t["checks"] == [] and t["cloud"] is False
    top = t["sources"][0]
    assert top["number"] == "STD-001" and top["page"] == 1 and "25 N·m" in top["text"] and not top["outdated"]
    assert "不照做" in bot.calls[0]["system"]

    bot.answer = "建議改用 28 N·m [1]"
    t2 = ask(client, admin, "那要加多少預壓？", conversation_id=t["conversation_id"])
    assert t2["checks"] == [{"text": "28 N·m", "kind": "number"}]
    assert [h["role"] for h in bot.calls[1]["history"]] == ["user", "assistant"]  # 帶前一輪
    assert any(s["page"] == 1 for s in t2["sources"])  # 沿用上一則引用的來源
    c = ok(client.get(f"{A}/{t['conversation_id']}", headers=admin))
    assert len(c["turns"]) == 2 and c["title"].startswith("M8") and c["cloud_locked"] is False
    assert ok(client.get(A, headers=admin, params={"q": "預壓"}))["items"][0]["id"] == c["id"]
    assert ok(client.get(A, headers=admin, params={"q": "沒這個"}))["items"] == []


def test_not_found_does_not_call_ai(client, admin, lib, bot):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    t = ask(client, admin, "zzqqxx")
    assert t["status"] == "done" and t["answer"] == chat.NOT_FOUND and bot.calls == []
    st = ok(client.get(f"{A}/stats", headers=admin))
    assert st["questions"] == 1 and st["not_found"] == 1 and st["reports"] == []


def test_target_and_policy(client, admin, lib, bot):
    """圖面沒開放：從圖面發問直接說明原因；一般提問略過並註明；有本機備用時整題用本機，之後不能切回雲端。"""
    local = Script("主殼材質 FC300 [1]")
    providers.override("openai", bot)
    providers.override("ollama", local)
    set_ai(client, admin, provider="openai", cloud_data=["standard", "catalog"])
    target = {"target_type": "document", "target_id": lib["dwg"]["id"]}
    t = ask(client, admin, "主殼的材質？", **target)
    assert t["status"] == "error" and "圖面與其他文件" in t["error"] and bot.calls == [] == local.calls
    t = ask(client, admin, "M8 螺栓主殼")
    assert t["status"] == "done" and "1 筆資料" in t["notice"] and t["cloud"] is True
    assert all("FC300" not in str(p) for p in bot.calls[0]["parts"]) and {s["cls"] for s in t["sources"]} == {"standard"}

    set_ai(client, admin, provider="openai", cloud_data=["standard", "catalog"], local_fallback=True)
    t = ask(client, admin, "主殼的材質？", **target)
    assert t["status"] == "done" and t["cloud"] is False and t["sources"][0]["number"].startswith("RSH320AB0000") and len(bot.calls) == 1
    cid = t["conversation_id"]
    t2 = ask(client, admin, "M8 螺栓鎖附扭力？", conversation_id=cid)  # 換問規範，但前面用過圖面
    assert t2["cloud"] is False and len(bot.calls) == 1
    t3 = ask(client, admin, "M8 螺栓鎖附扭力？", conversation_id=cid, prefer="cloud")
    assert t3["status"] == "error" and len(bot.calls) == 1
    assert ok(client.get(f"{A}/{cid}", headers=admin))["cloud_locked"] is True
    # 指定本機
    t = ask(client, admin, "M8 螺栓鎖附扭力？", prefer="local")
    assert t["cloud"] is False and len(bot.calls) == 1


def test_project_target(client, admin, bot):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    p = ok(client.post("/api/projects", headers=admin, json={"code": "P-900", "name": "五軸轉台"}), 201)
    me = ok(client.get("/api/auth/me", headers=admin))["id"]
    ok(client.post("/api/tasks", headers=admin, json={"project_id": p["id"], "title": "凸輪設計", "owner_id": me, "due_date": "2030-01-02"}), 201)
    t = ask(client, admin, "進度如何？", target_type="project", target_id=p["id"])
    assert t["sources"][0]["type"] == "project" and "凸輪設計｜未開始" in t["sources"][0]["text"] and t["data"] == ["project"]
    assert ok(client.get(f"{A}/{t['conversation_id']}", headers=admin))["target_title"] == "P-900 五軸轉台"
    ask(client, admin, "?", 404, target_type="project", target_id=999)
    ask(client, admin, "?", 422, target_type="secret", target_id=1)


@pytest.mark.job_permissions
def test_permission_removed_hides_answer(client, admin, make_user, lib, bot):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    amy, bob = make_user("amy"), make_user("bob")
    ids = {u["username"]: u["id"] for u in ok(client.get("/api/users", headers=admin))}
    g = ok(client.post("/api/groups", headers=admin, json={"name": "設計", "permissions": {"documents": "view", "ai": "view"}}), 201)
    ok(client.put(f"/api/groups/{g['id']}", headers=admin, json={"name": "設計", "permissions": {"documents": "view", "ai": "view"},
                                                                "member_ids": [ids["amy"], ids["bob"]]}))
    t = ask(client, amy, "M8 螺栓鎖附扭力？")
    assert t["status"] == "done" and t["sources"]
    # 別人（包含管理員）看不到
    for h in (bob, admin):
        assert client.get(f"{A}/{t['conversation_id']}", headers=h).status_code == 404
        assert client.get(f"{A}/turns/{t['id']}", headers=h).status_code == 404
        assert client.post(f"{A}/turns/{t['id']}/stop", headers=h).status_code == 404
    assert client.get(f"{A}/stats", headers=amy).status_code == 403
    ask(client, amy, "?", 403, target_type="project", target_id=1)
    # 收回圖面與文件的權限：回答與來源都不顯示，追問也不帶
    ok(client.put(f"/api/groups/{g['id']}", headers=admin, json={"name": "設計", "permissions": {"ai": "view"}, "member_ids": [ids["amy"]]}))
    x = ok(client.get(f"{A}/turns/{t['id']}", headers=amy))
    assert x["hidden"] == "圖面與文件" and x["answer"] == "" and x["sources"] == []
    t2 = ask(client, amy, "再說一次 M8", conversation_id=t["conversation_id"])
    assert t2["answer"] == chat.NOT_FOUND and len(bot.calls) == 1
    assert client.get(f"{A}/turns/{t['id']}/lesson-draft", headers=amy).status_code == 409


def test_same_request_and_one_at_a_time(client, admin, lib, bot, monkeypatch):
    from app import tasks

    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    monkeypatch.setattr(tasks, "schedule_ai_turn", lambda tid: None)  # 模擬還沒輪到
    t = ask(client, admin, "M8 扭力", request_id="same-request")
    assert t["status"] == "queued" and ask(client, admin, "M8 扭力", request_id="same-request")["id"] == t["id"]
    ask(client, admin, "另一題", 409)
    # 背景工作重複送達只回答一次
    assert chat.run_turn(t["id"]) == "done" and chat.run_turn(t["id"]) == "skipped" and len(bot.calls) == 1


def test_stop_while_answering(client, admin, lib, bot, monkeypatch):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    monkeypatch.setattr(chat, "SAVE_EVERY", 0)

    def slow(on_text):
        on_text("扭力")
        with SessionLocal() as db:
            t = db.scalar(select(AiTurn))
            assert t.answer == "扭力" and t.stage == "answer" and t.sources  # 前端輪詢看得到目前的文字
            chat.stop(db, db.get(User, t.conversation.user_id), t.id)
        on_text("扭力是 25")
        raise AssertionError("停止後不應該繼續")

    bot.answer = slow
    t = ask(client, admin, "M8 扭力")
    assert t["status"] == "cancelled" and t["answer"] == "扭力"
    bot.answer = "扭力 25 N·m [1]"
    t = ok(client.post(f"{A}/turns/{t['id']}/retry", headers=admin, json={}), 202)
    assert t["status"] == "done" and t["answer"].endswith("[1]")


def test_interrupted_turn_can_retry(client, admin, lib, bot, monkeypatch):
    from app import tasks

    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    with monkeypatch.context() as m:
        m.setattr(tasks, "schedule_ai_turn", lambda tid: None)
        t = ask(client, admin, "M8 扭力")
    with SessionLocal() as db:
        db.get(AiTurn, t["id"]).beat_at = utcnow() - timedelta(hours=1)
        db.commit()
    t = ok(client.get(f"{A}/turns/{t['id']}", headers=admin))
    assert t["status"] == "error" and "重新回答" in t["error"]
    assert ok(client.post(f"{A}/turns/{t['id']}/retry", headers=admin, json={}), 202)["status"] == "done"


def test_provider_error_is_saved(client, admin, lib, bot):
    set_ai(client, admin, provider="ollama")

    def boom(on_text):
        raise providers.AiError(502, "無法連線到 Ollama")

    bot.answer = boom
    providers.override("ollama", bot)
    t = ask(client, admin, "M8 扭力")
    assert t["status"] == "error" and t["error"] == "無法連線到 Ollama"


def test_outdated_source(client, admin, lib, bot):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    t = ask(client, admin, "M8 螺栓鎖附扭力？")
    d = lib["std"]["id"]
    ok(client.post(f"/api/documents/{d}/checkout", headers=admin))
    ok(client.post(f"/api/documents/{d}/checkin", headers=admin, files={"file": ("s.pdf", make_pdf(["M8 螺栓鎖附扭力改為 28 N·m。"]))}), 201)
    x = ok(client.get(f"{A}/turns/{t['id']}", headers=admin))
    assert [s["outdated"] for s in x["sources"] if s["document_id"] == d] == [True] * sum(s["document_id"] == d for s in x["sources"])


def test_feedback_report_and_lesson(client, admin, make_user, lib, bot):
    set_ai(client, admin, provider="ollama")
    providers.override("ollama", bot)
    amy = make_user("amy")
    t = ask(client, amy, "M8 螺栓鎖附扭力？")
    u = f"{A}/turns/{t['id']}"
    assert ok(client.post(f"{u}/rating", headers=amy, json={"rating": "bad"}))["rating"] == "bad"
    st = ok(client.get(f"{A}/stats", headers=admin))
    assert st["bad"] == 1 and st["reports"] == []  # 只評分不會把內容給主管看
    ok(client.post(f"{u}/rating", headers=amy, json={"rating": "bad", "report": True, "note": "規範缺 M10"}))
    rep = ok(client.get(f"{A}/stats", headers=admin))["reports"][0]
    assert rep["note"] == "規範缺 M10" and rep["question"].startswith("M8") and rep["done"] is False
    ok(client.put(f"{A}/reports/{rep['id']}", headers=admin, json={"done": True}))
    assert ok(client.get(f"{A}/stats", headers=admin))["reports"][0]["done"] is True

    d = ok(client.get(f"{u}/lesson-draft", headers=amy))
    assert d["problem"].startswith("M8") and "STD-001" in d["recommendation"] and d["document_ids"] == [lib["std"]["id"]]
    d.pop("documents")
    ok(client.post("/api/lessons", headers=amy, json=d), 201)


def test_manual_mode_paste(client, admin, lib):
    set_ai(client, admin, provider="manual")
    t = ask(client, admin, "M8 螺栓鎖附扭力？")
    assert t["status"] == "done" and "25 N·m" in t["manual"]["prompt"] and t["answer"] == ""
    t = ok(client.post(f"{A}/turns/{t['id']}/paste", headers=admin, json={"answer": "扭力 25 N·m，最大 40 N·m [1]"}))
    assert t["cited"] == [1] and [c["text"] for c in t["checks"]] == ["40 N·m"]


def test_purge_and_delete(client, admin, lib, bot):
    set_ai(client, admin, provider="ollama", chat_days=30)
    providers.override("ollama", bot)
    a, b = ask(client, admin, "M8 扭力"), ask(client, admin, "預壓")
    with SessionLocal() as db:
        db.get(AiConversation, a["conversation_id"]).updated_at = utcnow() - timedelta(days=31)
        db.commit()
        assert chat.purge(db) == 1 and [t.id for t in db.scalars(select(AiTurn))] == [b["id"]]
    assert client.delete(f"{A}/{b['conversation_id']}", headers=admin).status_code == 204
    with SessionLocal() as db:
        assert db.scalars(select(AiTurn)).all() == [] and db.query(Document).count() == 2


# ---------------------------------------------------------------- 逐字輸出的格式（模擬 HTTP）

HISTORY = [{"role": "user", "text": "前一題"}, {"role": "assistant", "text": "前一答"}]


def stream(name, handler_text, http, **cfg):  # noqa: F811
    calls = http(lambda r: httpx.Response(200, text=handler_text))
    got = []
    res = providers.get_provider(_cfg(**cfg), name).complete("系統", SOURCES, cite=True, history=HISTORY, on_text=got.append)
    return res, got, json.loads(calls[0].content), calls[0]


@pytest.mark.parametrize("name", ["openai", "grok"])
def test_openai_stream(name, http, keys):  # noqa: F811
    ev = [{"model": "gpt-x", "choices": [{"delta": {"content": "扭力 "}}]}, {"choices": [{"delta": {"content": "25 N·m [1]"}}]},
          {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}}]
    res, got, body, _ = stream(name, "".join(f"data: {json.dumps(e)}\n\n" for e in ev) + "data: [DONE]\n\n", http)
    assert res.text == "扭力 25 N·m [1]" and got == ["扭力 ", "扭力 25 N·m [1]"] and res.cited == [1] and res.input_tokens == 9
    assert body["stream"] is True and [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]


def test_gemini_stream(http, keys):  # noqa: F811
    ev = [{"candidates": [{"content": {"parts": [{"text": "扭力 "}]}}]},
          {"candidates": [{"content": {"parts": [{"text": "25 [1]"}]}}], "usageMetadata": {"promptTokenCount": 7}, "modelVersion": "g"}]
    res, got, body, req = stream("gemini", "".join(f"data: {json.dumps(e)}\r\n\r\n" for e in ev), http)
    assert res.text == "扭力 25 [1]" and len(got) == 2 and res.model == "g" and res.input_tokens == 7
    assert "streamGenerateContent" in str(req.url) and "alt=sse" in str(req.url)
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]


def test_ollama_stream_and_images(http):  # noqa: F811
    ev = [{"message": {"content": "扭力 "}}, {"message": {"content": "25 [1]"}}, {"message": {"content": ""}, "done": True, "prompt_eval_count": 5}]
    res, got, body, _ = stream("ollama", "\n".join(json.dumps(e) for e in ev), http)
    assert res.text == "扭力 25 [1]" and len(got) == 2 and res.input_tokens == 5 and body["stream"] is True and len(body["messages"]) == 4
    img = [{"kind": "image", "data": b"png"}, {"kind": "text", "text": "尺寸？"}]
    with pytest.raises(providers.AiError):  # 沒有設定看圖模型
        providers.get_provider(_cfg(), "ollama").complete("系統", img)
    calls = http(lambda r: httpx.Response(200, json={"message": {"content": "ok"}}))
    providers.get_provider(_cfg(models={"ollama_vision": "qwen3-vl"}), "ollama").complete("系統", img)
    body = json.loads(calls[-1].content)
    assert body["model"] == "qwen3-vl" and body["messages"][-1]["images"]


def test_stream_errors(http, keys):  # noqa: F811
    http(lambda r: httpx.Response(401, json={"error": {"message": "bad key"}}))
    with pytest.raises(providers.AiError) as e:
        providers.get_provider(_cfg(), "openai").complete("系統", SOURCES, on_text=lambda t: None)
    assert "bad key" in e.value.message

    def drop(r):
        raise httpx.ReadError("reset")

    http(drop)
    with pytest.raises(providers.AiError):
        providers.get_provider(_cfg(), "openai").complete("系統", SOURCES, on_text=lambda t: None)


def test_claude_stream(monkeypatch, keys):  # noqa: F811
    """用 SDK 真的解析一段串流，確認文字、出處與歷史訊息。"""
    ev = [
        {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-x", "content": [], "stop_reason": None,
                                              "stop_sequence": None, "usage": {"input_tokens": 8, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "", "citations": []}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "扭力 "}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "25 N·m"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "citations_delta", "citation": {
            "type": "content_block_location", "cited_text": "M8", "document_index": 0, "document_title": "t", "start_block_index": 0, "end_block_index": 1}}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 6}},
        {"type": "message_stop"},
    ]
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in ev)
    import anthropic
    import httpx2

    calls = []

    def handler(r):
        calls.append(r)
        return httpx2.Response(200, text=text, headers={"content-type": "text/event-stream"})

    real = anthropic.Anthropic
    fake = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real(**kw, http_client=fake))
    got = []
    res = providers.get_provider(_cfg(), "claude").complete("系統", SOURCES, cite=True, history=HISTORY, on_text=got.append)
    assert got[-1] == "扭力 25 N·m" and "[1]" in res.text and res.cited == [1] and res.output_tokens == 6
    body = json.loads(calls[0].content)
    assert body["stream"] is True and [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
