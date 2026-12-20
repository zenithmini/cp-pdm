"""部署後自動檢查（P66）：在後端容器內執行，走 PDM 的 API 實際操作一次，結果寫入「上線驗收」頁。

一般由 deploy/verify.sh 呼叫：
    docker compose exec backend python -m app.tools.go_live_check
選項：
    --base-url URL       預設 http://127.0.0.1:8000（容器內直接連後端；HTTPS 由 verify.sh 在主機檢查）
    --user／--password   管理員帳密；預設用 PDM_ADMIN_USERNAME／PDM_ADMIN_PASSWORD，登入失敗且有終端機時會詢問
    --email              寄測試信給登入的管理員（需先在「我的帳號」填 Email）
    --ldap-user 帳號      用這位同仁測試 AD 查詢與群組
    --doc-number 圖號     測試文件的圖號（公司編碼規則不允許自動編號時指定）
    --host-results JSON  verify.sh 在主機檢查的結果 [{code, status, note}]
    --no-write           只顯示結果，不寫入上線驗收頁
結束代碼：全部通過或不適用為 0，有不通過為 1，無法登入等無法檢查為 2。
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import socket
import sys
import time
from dataclasses import dataclass, field

import httpx

TEST_TITLE = "上線驗證測試文件（自動檢查用，請勿刪除）"
TEST_PROJECT = ("GO-LIVE", "上線驗證")
ICON = {"pass": "✔ 通過", "fail": "✘ 不通過", "na": "－ 不適用"}


@dataclass
class Report:
    rows: list[dict] = field(default_factory=list)

    def add(self, code: str, label: str, status: str, note: str = "") -> None:
        self.rows.append({"code": code, "label": label, "status": status, "note": note})

    def print(self) -> None:
        width = max(len(r["label"]) for r in self.rows) if self.rows else 10
        print()
        print("PDM 部署檢查結果")
        print("=" * 60)
        for r in self.rows:
            print(f"{ICON[r['status']]:<6} {r['label']:<{width}}  {r['note']}")
        failed = sum(1 for r in self.rows if r["status"] == "fail")
        print("=" * 60)
        print("全部通過" if not failed else f"{failed} 項不通過，請依說明處理後再執行一次")


def _pdf(stamp: str) -> bytes:
    """一頁 PDF（reportlab），內容含時間戳，每次檢查都不同。"""
    import io

    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 760, f"PDM go-live check {stamp}")
    c.drawString(72, 740, "GOLIVECHECK")
    c.save()
    return buf.getvalue()


class Checker:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.http = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=60, verify=args.ca_file or True)
        self.report = Report()
        self.status_items: dict[str, dict] = {}

    # ------------------------------------------------------------ 共用
    def api(self, method: str, path: str, **kw) -> httpx.Response:
        return self.http.request(method, path, **kw)

    def login(self) -> bool:
        user = self.args.user or os.environ.get("PDM_ADMIN_USERNAME", "admin")
        password = self.args.password or os.environ.get("PDM_ADMIN_PASSWORD", "")
        for attempt in range(2):
            r = self.api("POST", "/api/auth/login", data={"username": user, "password": password})
            if r.status_code == 200:
                tok = r.json()["access_token"]
                self.http.headers["Authorization"] = f"Bearer {tok}"
                me = self.api("GET", "/api/auth/me").json()
                if me.get("role") != "admin":
                    print(f"帳號 {user} 不是管理員，無法執行檢查", file=sys.stderr)
                    return False
                self.me = me
                return True
            if attempt == 0 and sys.stdin.isatty():
                print(f"用 {user} 登入失敗（{r.status_code}）。管理員密碼改過的話請輸入目前的密碼。")
                user = input(f"管理員帳號 [{user}]：").strip() or user
                password = getpass.getpass("密碼：")
                continue
            print(f"無法登入（{r.status_code}）：請用 --user／--password 指定管理員帳密", file=sys.stderr)
            return False
        return False

    def from_status(self, key: str, code: str, label: str, warn_is: str = "pass") -> None:
        it = self.status_items.get(key)
        if not it:
            self.report.add(code, label, "fail", "系統狀態沒有這一項")
            return
        st = {"ok": "pass", "warn": warn_is, "error": "fail"}[it["status"]]
        note = it["message"] + (f"；{it['hint']}" if st == "fail" and it.get("hint") else "")
        self.report.add(code, label, st, note)

    # ------------------------------------------------------------ 檢查項目
    def check_status(self) -> None:
        r = self.api("GET", "/api/system/status")
        r.raise_for_status()
        data = r.json()
        items = data["items"] if isinstance(data, dict) else data
        self.status_items = {i["key"]: i for i in items}
        self.from_status("database", "auto.database", "資料庫")
        st = dict(self.status_items.get("storage", {}))
        disk = self.status_items.get("disk")
        if st and disk:
            if disk["status"] != "ok":
                st["status"], st["hint"] = disk["status"] if disk["status"] == "error" else st["status"], disk.get("hint", "")
            st["message"] = f"{st.get('message', '')}；{disk['message']}"
            self.status_items["storage"] = st
        self.from_status("storage", "auto.storage", "檔案儲存", warn_is="fail")
        self.from_status("queue", "auto.queue", "背景工作")
        self.from_status("backup", "auto.backup_recent", "最近一次備份", warn_is="fail")
        cad = self.status_items.get("cad")
        if not cad or "未使用" in cad["message"]:
            self.report.add("auto.cad", "CAD Worker", "na", "沒有註冊的 CAD Worker（不使用時可忽略）")
        else:
            self.from_status("cad", "auto.cad", "CAD Worker", warn_is="fail")

    def _project_id(self) -> int | None:
        r = self.api("GET", "/api/projects")
        if r.status_code == 200:
            rows = r.json()
            rows = rows["items"] if isinstance(rows, dict) else rows
            for p in rows:
                if p.get("code") == TEST_PROJECT[0]:
                    return p["id"]
        r = self.api("POST", "/api/projects", json={"code": TEST_PROJECT[0], "name": TEST_PROJECT[1]})
        return r.json().get("id") if r.status_code in (200, 201) else None

    def check_documents(self) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        pdf = _pdf(stamp)
        digest = hashlib.sha256(pdf).hexdigest()
        files = {"file": ("golive-check.pdf", pdf, "application/pdf")}
        found = self.api("GET", "/api/documents", params={"q": TEST_TITLE[:8], "limit": 50}).json()
        doc = next((d for d in found.get("items", []) if d.get("title") == TEST_TITLE), None)
        if doc is None:
            data = {"title": TEST_TITLE, "doc_type": "other", "comment": "上線驗證自動檢查"}
            pid = self._project_id()
            if pid:
                data["project_id"] = str(pid)
            if self.args.doc_number:
                data["doc_number"] = self.args.doc_number
            r = self.api("POST", "/api/documents", data=data, files=files)
            if r.status_code != 201:
                hint = "公司編碼規則不允許自動編號時，請加 --doc-number 指定測試圖號" if r.status_code == 422 else ""
                self.report.add("auto.upload", "上傳、下載與預覽", "fail", f"建立測試文件失敗：{r.status_code} {r.text[:200]} {hint}")
                self.report.add("auto.search", "文件搜尋", "fail", "沒有測試文件可以搜尋")
                return
            doc = r.json()
            action = "建立"
        else:
            did = doc["id"]
            if not doc.get("checkout"):
                self.api("POST", f"/api/documents/{did}/checkout").raise_for_status()
            r = self.api("POST", f"/api/documents/{did}/checkin", files=files, data={"comment": f"自動檢查 {stamp}"})
            if r.status_code != 201:
                self.report.add("auto.upload", "上傳、下載與預覽", "fail", f"簽入測試文件失敗：{r.status_code} {r.text[:200]}")
                self.report.add("auto.search", "文件搜尋", "fail", "")
                return
            action = "簽入新版本"
        did = doc["id"]
        vid = self.api("GET", f"/api/documents/{did}/versions").json()[0]["id"]
        dl = self.api("GET", f"/api/documents/{did}/versions/{vid}/download", params={"original": True})
        same = dl.status_code == 200 and hashlib.sha256(dl.content).hexdigest() == digest
        thumb = False
        for _ in range(self.args.wait):
            if self.api("GET", f"/api/documents/{did}/versions/{vid}/thumbnail").status_code == 200:
                thumb = True
                break
            time.sleep(1)
        number = doc.get("doc_number", "")
        if not same:
            self.report.add("auto.upload", "上傳、下載與預覽", "fail", f"{action} {number} 後下載內容不一致（{dl.status_code}）")
        elif not thumb:
            note = f"{action} {number}，下載一致，但 {self.args.wait} 秒內沒有產生縮圖：確認 worker 容器與背景工作"
            self.report.add("auto.upload", "上傳、下載與預覽", "fail", note)
        else:
            self.report.add("auto.upload", "上傳、下載與預覽", "pass", f"{action} {number}；下載內容一致（SHA-256）；縮圖已產生")
        hits = self.api("GET", "/api/documents", params={"q": number}).json().get("items", [])
        ok = any(h["id"] == did for h in hits)
        self.report.add("auto.search", "文件搜尋", "pass" if ok else "fail", f"以圖號 {number} 搜尋" + ("找到" if ok else "找不到"))

    def check_email(self) -> None:
        if "未設定" in self.status_items.get("email", {}).get("message", "未設定"):
            self.report.add("auto.email", "Email 測試信", "na", "未設定 SMTP（PDM_SMTP_HOST）")
            return
        if not self.args.email:
            self.report.add("auto.email", "Email 測試信", "fail", "已設定 SMTP；請加 --email 寄一封測試信確認")
            return
        r = self.api("POST", "/api/system/test-email")
        if r.status_code == 200:
            self.report.add("auto.email", "Email 測試信", "pass", f"已寄到 {r.json()['sent_to']}，請確認收到且不在垃圾信")
        else:
            self.report.add("auto.email", "Email 測試信", "fail", r.json().get("detail", r.text)[:200])

    def check_ldap(self) -> None:
        it = self.status_items.get("ldap", {})
        if not it or "未啟用" in it.get("message", ""):
            self.report.add("auto.ldap", "AD 登入", "na", "未啟用 AD 登入")
            return
        if not self.args.ldap_user:
            self.from_status("ldap", "auto.ldap", "AD 登入", warn_is="fail")
            return
        r = self.api("POST", "/api/system/test-ldap", json={"username": self.args.ldap_user})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        who = self.args.ldap_user
        if r.status_code != 200 or body.get("error"):
            self.report.add("auto.ldap", "AD 登入", "fail", str(body.get("detail") or body.get("error") or r.text)[:200])
        elif not body.get("found"):
            self.report.add("auto.ldap", "AD 登入", "fail", f"服務帳號可登入，但找不到 {who}：確認 PDM_LDAP_BASE_DN 與 USER_FILTER")
        elif not body.get("role"):
            self.report.add("auto.ldap", "AD 登入", "fail", f"找到 {who}，但不在 PDM 的三個角色群組，不能登入")
        else:
            self.report.add("auto.ldap", "AD 登入", "pass", f"找到 {who}（{body.get('display_name', '')}），角色 {body['role']}")

    def check_erp(self) -> None:
        from app.config import get_settings
        from app.services.erp import post_json

        url = get_settings().webhook_url or get_settings().item_webhook_url
        if not url:
            self.report.add("auto.erp", "ERP webhook", "na", "未設定 PDM_WEBHOOK_URL")
            return
        err = post_json(url, {"event": "pdm.test", "message": "PDM 上線驗證測試事件，可忽略", "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        self.report.add("auto.erp", "ERP webhook", "fail" if err else "pass", err or "ERP 端回應 2xx（測試事件 event=pdm.test）")

    # ------------------------------------------------------------ 主流程
    def run(self) -> int:
        try:
            if not self.login():
                return 2
        except httpx.HTTPError as e:
            print(f"連不到 PDM 後端（{self.args.base_url}）：{e}", file=sys.stderr)
            return 2
        for row in self.args.host_rows:
            self.report.add(row["code"], row.get("label") or row["code"], row["status"], row.get("note", ""))
        for step in (self.check_status, self.check_documents, self.check_email, self.check_ldap, self.check_erp):
            try:
                step()
            except Exception as e:  # noqa: BLE001
                self.report.add(f"auto.{step.__name__}", step.__name__, "fail", f"檢查時發生錯誤：{type(e).__name__}: {e}"[:300])
        self.report.print()
        if not self.args.no_write:
            self.write_back()
        return 1 if any(r["status"] == "fail" for r in self.report.rows) else 0

    def write_back(self) -> None:
        cur = self.api("GET", "/api/go-live")
        if cur.status_code == 200 and not cur.json()["items"]:
            self.api("POST", "/api/go-live/defaults")
        rows = [{"code": r["code"], "status": r["status"], "note": r["note"]} for r in self.report.rows]
        r = self.api("POST", "/api/go-live/auto-results", json={"results": rows, "host": self.args.host})
        if r.status_code == 200:
            d = r.json()
            print(f"已寫入「上線驗收」頁：{d['written']} 項更新、{d['unchanged']} 項沒有變化")
        else:
            print(f"寫入上線驗收頁失敗：{r.status_code} {r.text[:200]}", file=sys.stderr)


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="go_live_check", description="PDM 部署後自動檢查")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--user", default="")
    ap.add_argument("--password", default="")
    ap.add_argument("--email", action="store_true")
    ap.add_argument("--ldap-user", default="")
    ap.add_argument("--doc-number", default="")
    ap.add_argument("--host-results", default="")
    ap.add_argument("--host", default=os.environ.get("PDM_SITE_ADDRESS") or socket.gethostname())
    ap.add_argument("--ca-file", default="")
    ap.add_argument("--wait", type=int, default=60, help="等縮圖產生的秒數")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    a.host_rows = []
    if a.host_results:
        try:
            a.host_rows = [r for r in json.loads(a.host_results) if r.get("status") in ICON]
        except ValueError:
            ap.error("--host-results 不是正確的 JSON")
    return a


def main(argv: list[str] | None = None) -> int:
    return Checker(parse(argv)).run()


if __name__ == "__main__":
    sys.exit(main())
