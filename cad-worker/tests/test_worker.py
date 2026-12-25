"""Worker 完整流程：領工作 → 下載 → fake 轉接器 → 回寫。"""

import json
import threading
import time

import httpx
import pytest
from app.db import SessionLocal
from app.models import CadJob

from pdm_cad_worker.adapters.fake import FakeAdapter
from pdm_cad_worker.client import ApiError, Client
from pdm_cad_worker.config import Config, load
from pdm_cad_worker.runner import Runner, safe_name


def upload(client, admin, number, title, doc_type, filename, content):
    r = client.post(
        "/api/documents",
        headers=admin,
        data={"title": title, "doc_type": doc_type, "doc_number": number},
        files={"file": (filename, content)},
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def key(client, admin):
    return client.post("/api/api-keys", headers=admin, json={"name": "CAD", "scopes": ["cad_worker"]}).json()["key"]


@pytest.fixture
def make_runner(client, key, tmp_path):
    def _make(kinds=("sw_part", "sw_assembly", "sw_drawing", "dwg"), **cfg):
        config = Config(server_url="http://testserver", api_key=key, worker_name="test-pc", workdir=tmp_path / "work", **cfg)
        fake = FakeAdapter()
        return Runner(config, Client("http://testserver", key, http=client, retries=0), {k: fake for k in kinds})

    return _make


def version_of(client, admin, doc):
    return client.get(f"/api/documents/{doc['id']}/versions", headers=admin).json()[0]


def job_rows():
    with SessionLocal() as db:
        return [(j.kind, j.status.value, j.attempts, j.error) for j in db.query(CadJob).order_by(CadJob.id)]


def test_assembly_full_flow(client, admin, make_runner):
    upload(client, admin, "RSH320AB0000", "主殼", "model_3d", "RSH320AB0000.SLDPRT", b"part")
    spec = {
        "bom": [{"number": "RSH320AB0000", "quantity": 2}, {"number": "M3x8", "name": "螺絲", "quantity": 4}],
        "properties": {"材質": "SUS304", "Description": "外殼組立"},
    }
    asm = upload(client, admin, "RSH320AA0000", "組立", "model_3d", "RSH320AA0000.SLDASM", json.dumps(spec).encode())
    runner = make_runner()
    assert runner.run_once() and runner.run_once()
    assert runner.run_once() is False
    assert [r[1] for r in job_rows()] == ["done", "done"]

    v = version_of(client, admin, asm)
    assert set(v["renditions"]) == {"step", "stl", "png"}
    assert v["cad"]["status"] == "done"
    bom = client.get(f"/api/documents/{asm['id']}/bom", headers=admin).json()
    assert [(ln["raw_number"], ln["quantity"]) for ln in bom["lines"]] == [("RSH320AB0000", 2), ("M3x8", 4)]
    assert bom["lines"][0]["document"]["number"] == "RSH320AB0000" and bom["bom_source"] == "cad"
    doc = client.get(f"/api/documents/{asm['id']}", headers=admin).json()
    assert doc["attributes"]["材質"] == "SUS304"  # 空白欄位自動套用
    sugg = client.get("/api/ai/suggestions", headers=admin, params={"target_type": "document", "target_id": asm["id"]}).json()
    assert any(s["field"] == "title" and s["value"] == "外殼組立" for s in sugg)  # 有值的欄位留給人確認
    # 工作資料夾清乾淨
    assert not list((runner.config.workdir).glob("job-*"))


def test_drawing_downloads_references(client, admin, make_runner, tmp_path):
    upload(client, admin, "RSH320AB0000", "主殼", "model_3d", "RSH320AB0000.SLDPRT", b"part")
    drw = upload(client, admin, "RSH320AB0000", "主殼圖", "drawing_2d", "RSH320AB0000.SLDDRW", b"drawing")
    runner = make_runner(kinds=("sw_drawing",))  # 只處理工程圖
    seen = {}
    original = runner.adapters["sw_drawing"].process

    def spy(job, main, outdir):
        seen["files"] = sorted(p.name for p in main.parent.iterdir() if p.is_file())
        return original(job, main, outdir)

    runner.adapters["sw_drawing"].process = spy
    assert runner.run_once()
    assert runner.run_once() is False  # 零件工作留給有 SolidWorks 零件轉接器的 Worker
    assert seen["files"] == ["RSH320AB0000.SLDDRW", "RSH320AB0000.SLDPRT"]
    v = version_of(client, admin, drw)
    assert set(v["renditions"]) == {"pdf", "png"}
    r = client.get(f"/api/documents/{drw['id']}/versions/{v['id']}/rendition/pdf", headers=admin)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert [r[:2] for r in job_rows()] == [("sw_part", "pending"), ("sw_drawing", "done")]


def test_failures_are_reported(client, admin, make_runner):
    upload(client, admin, "RSH320BA0000", "a", "model_3d", "a.SLDPRT", json.dumps({"fail": "重建錯誤"}).encode())
    upload(client, admin, "RSH320BB0000", "b", "model_3d", "b.SLDPRT", json.dumps({"fail": "檔案損毀", "permanent": True}).encode())
    runner = make_runner()
    assert runner.run_once()
    assert job_rows()[0][1] == "pending" and "重建錯誤" in job_rows()[0][3]  # 可重試：回到佇列
    while runner.run_once():
        pass
    rows = job_rows()
    assert rows[0][1:3] == ("failed", 3)  # 重試 3 次後停止
    assert rows[1][1:3] == ("failed", 1) and "檔案損毀" in rows[1][3]  # 永久錯誤不重試


def test_unconfigured_kind_fails_permanently(client, admin, key, client_kinds=None):
    upload(client, admin, "RSH320BC0000", "d", "drawing_2d", "d.dwg", b"dwg")
    config = Config(server_url="http://testserver", api_key=key, worker_name="x")
    runner = Runner(config, Client("http://testserver", key, http=client, retries=0), {})
    job = runner.client.claim("x", "0", [])
    assert runner.process(job) == "failed"
    assert job_rows()[0][1] == "failed" and "沒有設定 dwg" in job_rows()[0][3]


def test_timeout_aborts_and_reports(client, admin, make_runner):
    upload(client, admin, "RSH320BD0000", "s", "model_3d", "s.SLDPRT", json.dumps({"sleep": 30}).encode())
    runner = make_runner(job_timeout_seconds=0.3)
    start = time.monotonic()
    assert runner.run_once()
    assert time.monotonic() - start < 10
    _, status, _, error = job_rows()[0]
    assert status == "pending" and "超過" in error


def test_heartbeat_extends_lease_and_detects_lost_job(client, admin, make_runner):
    upload(client, admin, "RSH320BE0000", "h", "model_3d", "h.SLDPRT", json.dumps({"sleep": 1}).encode())
    runner = make_runner(heartbeat_seconds=0.1)
    beats = []
    original = runner.client.heartbeat

    def counting(job):
        beats.append(job["id"])
        return original(job)

    runner.client.heartbeat = counting
    assert runner.run_once()
    assert len(beats) >= 3 and job_rows()[0][1] == "done"

    # 管理員在處理中重試 → 舊的嘗試被收回，Worker 不覆寫
    upload(client, admin, "RSH320BF0000", "h2", "model_3d", "h2.SLDPRT", json.dumps({"sleep": 1.5}).encode())
    job = runner.client.claim("test-pc", "0", [])
    t = threading.Thread(target=lambda: runner.process(job) and None)
    with SessionLocal() as db:
        j = db.get(CadJob, job["id"])
        j.attempts += 1  # 模擬租約過期後被另一台 Worker 領走
        db.commit()
    t.start()
    t.join(10)
    assert job_rows()[1][1] == "running"  # 沒被舊 Worker 改成 done


def test_client_retries_transport_errors(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("down")
        return httpx.Response(204)

    monkeypatch.setattr("pdm_cad_worker.client.time.sleep", lambda s: None)
    http = httpx.Client(base_url="http://x", transport=httpx.MockTransport(handler))
    assert Client("http://x", "k", http=http).claim("w", "0", []) is None
    assert len(calls) == 3

    http = httpx.Client(base_url="http://x", transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"detail": "沒有權限"})))
    with pytest.raises(ApiError) as e:
        Client("http://x", "k", http=http).claim("w", "0", [])
    assert e.value.status == 403 and "沒有權限" in str(e.value)


def test_config_and_safe_name(tmp_path):
    p = tmp_path / "worker.toml"
    p.write_text('[server]\nurl = "http://pdm/"\napi_key = "k"\n[worker]\nname = "cad1"\n[adapters]\ndwg = ""\n', encoding="utf-8")
    c = load(p)
    assert c.server_url == "http://pdm" and c.ca_file == "" and c.worker_name == "cad1" and c.adapters["dwg"] == "" and c.adapters["sw_part"] == "solidworks"
    assert safe_name("..\\..\\evil:name?.SLDPRT") == "evil_name_.SLDPRT"
    assert safe_name("a/b/主殼.sldprt") == "主殼.sldprt"


def test_example_config_parses():
    from pathlib import Path

    c = load(Path(__file__).resolve().parents[1] / "worker.example.toml")
    assert c.solidworks["restart_every"] == 50 and "{output}" in c.autocad["plot_script"]


def test_solidworks_bom_reports_file_name():
    """組合件參照的檔名要回傳給 PDM；同一個零件換了檔名就是另一行。"""
    from pdm_cad_worker.adapters.base import Result
    from pdm_cad_worker.adapters.solidworks import SolidWorksAdapter

    class Comp:
        ReferencedConfiguration = "Default"

        def __init__(self, path):
            self.path = path

        def IsSuppressed(self):
            return False

        ExcludeFromBOM = False

        def IsEnvelope(self):
            return False

        def GetPathName(self):
            return self.path

        def GetModelDoc2(self):
            return None  # 沒有載入也要有檔名

    class Doc:
        def GetComponents(self, top):
            old = "D:\\NAS\\轉台\\RSH320AB0003 主殼.sldprt"
            return [Comp(old), Comp(old), Comp("\\\\nas\\cad\\RSH320AC0004 蓋板.SLDPRT")]

    rows = SolidWorksAdapter._bom(object.__new__(SolidWorksAdapter), Doc(), Result())
    assert [(r["number"], r["file"], r["quantity"]) for r in rows] == [
        ("RSH320AB0003 主殼", "RSH320AB0003 主殼.sldprt", 2),
        ("RSH320AC0004 蓋板", "RSH320AC0004 蓋板.SLDPRT", 1),
    ]


def test_assembly_file_names_reach_pdm(client, admin, make_runner):
    upload(client, admin, "RSH320AB0000", "主殼", "model_3d", "RSH320AB0000 主殼.SLDPRT", b"part")
    spec = {"bom": [{"number": "RSH320AB0000 主殼", "file": "RSH320AB0000 主殼.SLDPRT", "quantity": 1}]}
    asm = upload(client, admin, "RSH320AA0000", "組立", "model_3d", "RSH320AA0000.SLDASM", json.dumps(spec).encode())
    runner = make_runner()
    while runner.run_once():
        pass
    from app.models import Document

    with SessionLocal() as db:
        line = db.get(Document, asm["id"]).latest_version.bom_lines[0]
        assert line.file_name == "RSH320AB0000 主殼.SLDPRT"
