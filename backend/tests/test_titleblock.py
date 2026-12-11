"""P23：圖面標題欄自動檢查。"""

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import AiRequest
from tests.p3_helpers import decide
from tests.pdf_helpers import make_pdf
from tests.test_ai_index_qa import set_ai, upload_file


def dwg(client, headers, number, title, text, doc_type="drawing_2d"):
    return upload_file(client, headers, number, title, doc_type, f"{number}.pdf", make_pdf(text if isinstance(text, list) else [text]))


def tb(client, headers, doc):
    r = client.get(f"/api/documents/{doc['id']}/titleblock", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def codes(check):
    return [f["code"] for f in check["findings"]]


def ai_calls():
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(AiRequest))


def settings(client, admin, **kw):
    r = client.put("/api/titleblock/settings", headers=admin, json=kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_text_checks(client, admin):
    ok = tb(client, admin, dwg(client, admin, "RSH320AB0100", "蓋板", "圖號 RSH320-AB01-00\n品名 蓋 板"))["check"]
    assert ok["status"] == "ok" and ok["method"] == "text" and ok["findings"] == []

    old = tb(client, admin, dwg(client, admin, "RSH320AC0101", "主殼", ["封面", "圖號 RSH320AC0100 主殼"]))["check"]
    assert old["status"] == "mismatch" and codes(old) == ["revision_mismatch"]
    f = old["findings"][0]
    assert f["expected"] == "01" and f["found"] == "00" and f["page"] == 2

    other = dwg(client, admin, "RSH320AE0000", "底板", "RSH320AE0000 底板")
    wrong_doc = dwg(client, admin, "RSH320AF0000", "支架", "RSH320AE0000 底板")
    wrong = tb(client, admin, wrong_doc)["check"]
    assert codes(wrong) == ["number_mismatch", "title_missing"]
    assert "RSH320AE0000" in wrong["findings"][0]["message"] and "底板" in wrong["findings"][0]["message"]
    assert other["id"]

    missing = tb(client, admin, dwg(client, admin, "RSH320AG0000", "支架", "品名 支架"))["check"]
    assert missing["status"] == "warning" and codes(missing) == ["number_missing"]

    rev_label = tb(client, admin, dwg(client, admin, "RSH320AH0000", "軸", "軸 DWG NO. RSH320AH00\nREV: 02\n"))["check"]
    assert codes(rev_label) == ["revision_mismatch"] and rev_label["findings"][0]["found"] == "02"
    rev_ok = tb(client, admin, dwg(client, admin, "RSH320AJ0000", "軸套", "軸套 DWG NO. RSH320AJ00\n版次：00\n"))["check"]
    assert rev_ok["status"] == "ok"
    no_rev = tb(client, admin, dwg(client, admin, "RSH320AK0000", "墊片", "DWG NO. RSH320AK00 墊片"))["check"]
    assert no_rev["status"] == "ok" and codes(no_rev) == ["revision_missing"]

    empty = tb(client, admin, dwg(client, admin, "RSH320AL0000", "空白", [""]))["check"]
    assert empty["status"] == "no_text"

    model = tb(client, admin, dwg(client, admin, "RSH320AM0000", "零件", "RSH320AM0000", doc_type="model_3d"))
    assert model["applicable"] is False and model["check"] is None

    # 不檢查品名
    settings(client, admin, check_title=False)
    r = client.post(f"/api/documents/{wrong_doc['id']}/titleblock/check", headers=admin, json={})
    assert codes(r.json()["check"]) == ["number_mismatch"]
    # 關閉後上傳不檢查
    settings(client, admin, enabled=False)
    assert tb(client, admin, dwg(client, admin, "RSH320AN0000", "x", "x"))["check"] is None


def test_block_submit_ignore_and_recheck(client, admin, make_user):
    eng = make_user("eng")
    a = dwg(client, eng, "RSH320AB0101", "蓋板", "RSH320AB0100 蓋板")
    b = dwg(client, eng, "RSH320AC0101", "主殼", "RSH320AC0100 主殼")

    # 預設只提醒：送審不擋，審核單看得到
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [b["id"]]})
    assert r.status_code == 201, r.text
    item = client.get(f"/api/reviews/{r.json()['id']}", headers=admin).json()["items"][0]
    assert item["titleblock"]["status"] == "mismatch" and item["titleblock"]["errors"] == 1

    s = settings(client, admin, block_submit=True)
    assert s["block_submit"] and client.get("/api/titleblock/settings", headers=eng).status_code == 200
    assert client.put("/api/titleblock/settings", headers=eng, json={"block_submit": False}).status_code == 403
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [a["id"]]})
    assert r.status_code == 409 and "RSH320AB0101" in r.json()["detail"] and "00 版" in r.json()["detail"]

    assert client.post(f"/api/documents/{a['id']}/titleblock/ignore", headers=eng, json={"reason": "x"}).status_code == 403
    assert client.post(f"/api/documents/{a['id']}/titleblock/ignore", headers=admin, json={"reason": " "}).status_code == 422
    r = client.post(f"/api/documents/{a['id']}/titleblock/ignore", headers=admin, json={"reason": "客戶要求沿用舊標題欄"})
    assert r.status_code == 200 and r.json()["check"]["ignored"] and r.json()["check"]["ignored_by"]
    assert any("忽略" in n["title"] for n in client.get("/api/notifications", headers=eng).json()["items"])
    assert client.get("/api/documents", headers=eng, params={"titleblock": "mismatch"}).json()["total"] == 1  # 只剩 b
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [a["id"]]})
    assert r.status_code == 201, r.text
    item = client.get(f"/api/reviews/{r.json()['id']}", headers=eng).json()["items"][0]
    assert item["titleblock"]["ignored"] and item["titleblock"]["ignore_reason"] == "客戶要求沿用舊標題欄"

    # 簽入正確的檔案後自動重新檢查
    c = dwg(client, eng, "RSH320AD0101", "支架", "RSH320AD0100 支架")
    assert tb(client, eng, c)["check"]["status"] == "mismatch"
    client.post(f"/api/documents/{c['id']}/checkout", headers=eng)
    r = client.post(f"/api/documents/{c['id']}/checkin", headers=eng, files={"file": ("c.pdf", make_pdf(["RSH320AD0101 支架"]))})
    assert r.status_code == 201, r.text
    assert tb(client, eng, c)["check"]["status"] == "ok"

    # 改品名 → 結果過時；送審時自動重跑
    assert client.patch(f"/api/documents/{c['id']}", headers=eng, json={"title": "支架座"}).status_code == 200
    chk = tb(client, eng, c)["check"]
    assert chk["stale"] is True
    doc = client.get(f"/api/documents/{c['id']}", headers=eng).json()
    assert doc["latest_version"]["titleblock"]["stale"] is True
    r = client.post("/api/reviews", headers=eng, json={"document_ids": [c["id"]]})
    assert r.status_code == 201, r.text  # 品名不符只是提醒
    chk = tb(client, eng, c)["check"]
    assert chk["stale"] is False and codes(chk) == ["title_missing"]

    # 退回後重新送出也會檢查
    rv = r.json()
    decide(client, admin, rv["id"], "return_submitter", "請修改")
    client.post(f"/api/documents/{c['id']}/checkout", headers=eng)
    client.post(f"/api/documents/{c['id']}/checkin", headers=eng, files={"file": ("c.pdf", make_pdf(["RSH320AD0100 支架座"]))})
    r = client.post(f"/api/reviews/{rv['id']}/resubmit", headers=eng, json={"comment": ""})
    assert r.status_code == 409 and "不能送審" in r.json()["detail"]


def test_ai_fallback(client, admin):
    set_ai(client, admin, provider="fake")
    before = ai_calls()
    ok = tb(client, admin, dwg(client, admin, "RSH320AB0100", "蓋板", "RSH320AB0100 蓋板"))["check"]
    assert ok["status"] == "ok" and ok["method"] == "text" and ai_calls() == before  # 文字已能判斷，不呼叫 AI

    # 圖號主體與版次分開寫：文字比對找不到版次，AI 讀「圖號：」補判斷
    fixed = tb(client, admin, dwg(client, admin, "RSH320AC0100", "主殼", "圖號：RSH320AC01 00\n名稱：主殼"))["check"]
    assert fixed["method"] == "text+ai" and fixed["status"] == "ok" and fixed["ai_data"]["doc_number"]
    assert ai_calls() == before + 1

    nothing_doc = dwg(client, admin, "RSH320AD0000", "支架", "名稱：支架")
    nothing = tb(client, admin, nothing_doc)["check"]
    assert nothing["method"] == "text+ai" and nothing["status"] == "warning" and "AI" in nothing["findings"][0]["message"]

    # 手動重新檢查可以不用 AI
    r = client.post(f"/api/documents/{nothing_doc['id']}/titleblock/check", headers=admin, json={"use_ai": False})
    assert r.json()["check"]["method"] == "text"

    settings(client, admin, use_ai=False)
    n = ai_calls()
    tb(client, admin, dwg(client, admin, "RSH320AE0000", "底板", "名稱：底板"))
    assert ai_calls() == n


def test_precheck_filter_and_check_all(client, admin):
    a = dwg(client, admin, "RSH320AB0101", "蓋板", "RSH320AB0100 蓋板")
    b = dwg(client, admin, "RSH320AC0100", "主殼", "名稱 主殼")
    good = dwg(client, admin, "RSH320AD0100", "支架", "RSH320AD0100 支架")
    out = client.post("/api/ai/precheck", headers=admin, json={"document_ids": [a["id"], b["id"], good["id"]]}).json()
    found = {(f["number"], f["code"]) for f in out["findings"]}
    assert ("RSH320AB0101", "titleblock_revision_mismatch") in found
    assert ("RSH320AC0100", "titleblock_number_missing") in found
    assert not any(n == "RSH320AD0100" for n, _ in found)

    page = client.get("/api/documents", headers=admin, params={"titleblock": "mismatch"}).json()
    assert [d["id"] for d in page["items"]] == [a["id"]]
    assert page["items"][0]["latest_version"]["titleblock"]["status"] == "mismatch"
    page = client.get("/api/documents", headers=admin, params={"titleblock": "issues"}).json()
    assert {d["id"] for d in page["items"]} == {a["id"], b["id"]}

    s = client.get("/api/titleblock/summary", headers=admin).json()
    assert s["drawings"] == 3 and s["mismatch"] == 1 and s["warning"] == 1 and s["ok"] == 1 and s["unchecked"] == 0
    assert client.post("/api/titleblock/check-all", headers=admin).json()["scheduled"] == 0
    client.patch(f"/api/documents/{good['id']}", headers=admin, json={"title": "支架二"})
    assert client.post("/api/titleblock/check-all", headers=admin).json()["scheduled"] == 1
    assert client.get("/api/titleblock/summary", headers=admin).json()["warning"] == 2


def test_migration_downgrade():
    from alembic.config import Config
    from sqlalchemy import inspect

    from alembic import command
    from app.db import engine
    from app.main import ALEMBIC_INI

    cfg = Config(str(ALEMBIC_INI))
    command.downgrade(cfg, "0017")
    assert "titleblock_checks" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "titleblock_checks" in inspect(engine).get_table_names()
