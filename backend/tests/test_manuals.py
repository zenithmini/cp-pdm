"""P89：使用說明書與安裝步驟說明書（Markdown／PDF／Word、權限、選單一致、repo 內檔案）。"""

import io
import re
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app import help_defaults
from app.manuals import menu, roles
from app.services import manuals
from app.version import VERSION

REPO = Path(__file__).resolve().parents[2]


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r


def test_menu_matches_frontend_nav():
    src = (REPO / "frontend/src/lib/nav.tsx").read_text(encoding="utf-8")
    groups = re.findall(r'key: "(g-[\w-]+)",\s*label: "([^"]+)"', src)
    nav = [(g, lbl, [(k, h, label, ", admin: true" in rest)
                    for k, h, label, rest in re.findall(r'\{ key: "([\w-]+)", href: "([^"]+)", label: "([^"]+)"(.*?)\}', body)])
           for (g, lbl), body in zip(groups, re.split(r'key: "g-[\w-]+",', src)[1:])]
    ours = [(g, lbl, [(k, h, label, admin) for k, h, label, admin, _ in its]) for g, lbl, its in menu.GROUPS]
    assert ours == nav
    assert all(len(i["desc"]) >= 10 for i in menu.items())
    slugs = {a["slug"] for a in help_defaults.ARTICLES}
    for r in roles.ROLES:
        for _, steps, refs in r["tasks"]:
            assert steps and set(refs) <= slugs, refs


def test_user_manual_content_and_formats():
    md = manuals.user_manual_md()
    for h in ("# PDM 使用說明書", "## 第一部分：依角色入門", "## 第二部分：依選單說明", "### 系統管理員", "#### 系統更新",
              "##### 系統更新：上傳更新包或 GitHub 新版本", "## 附錄：入門與常見問題", f"版本 {VERSION}"):
        assert h in md, h
    # 每篇內建文章都放進說明書，而且只出現一次
    for a in help_defaults.ARTICLES:
        n = md.count(f"\n##### {a['title']}\n") + md.count(f"\n### {a['title']}\n\n{manuals._demote(a['body'], 2)[:20]}")
        assert n == 1, a["slug"]
    sample = "# 標題\n\n段落**粗體**與 `程式碼`\n第二行\n\n- 一\n- 二\n\n1. 甲\n2. 乙\n\n"
    blocks = manuals.parse(sample + "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n```\ncd deploy\n```\n")
    assert blocks == [("h", 1, "標題"), ("p", "段落**粗體**與 `程式碼` 第二行"), ("ul", ["一", "二"]), ("ol", ["甲", "乙"], 1),
                      ("table", [["A", "B"], ["1", "2"]]), ("code", "cd deploy")]
    pdf = manuals.to_pdf(md, manuals.MANUAL_TITLE)
    r = PdfReader(io.BytesIO(pdf))
    text = "".join(p.extract_text() or "" for p in r.pages[:3])
    assert len(r.pages) > 20 and "目錄" in text and "第一部分" in text and r.metadata.title == manuals.MANUAL_TITLE
    d = Document(io.BytesIO(manuals.to_docx(md, manuals.MANUAL_TITLE)))
    heads = [p.text for p in d.paragraphs if p.style.name.startswith("Heading")]
    assert "第一部分：依角色入門" in heads and "系統更新" in heads and d.core_properties.title == manuals.MANUAL_TITLE
    assert any(len(t.rows) > 3 for t in d.tables)


def test_numbered_lists_restart():
    """每個清單從自己的編號開始：中間隔著指令時接續，換一段就重新編號（Word 預設會接續整份文件）。"""
    md = "# T\n\n1. 甲\n2. 乙\n\n```\na\nb\n```\n\n3. 丙\n\n段落\n\n1. 丁\n"
    d = Document(io.BytesIO(manuals.to_docx(md, "T")))
    nums = {n.numId: n.lvlOverride_lst[0].startOverride.val for n in d.part.numbering_part.element.num_lst if n.lvlOverride_lst}
    ids = [p._p.pPr.numPr.numId.val for p in d.paragraphs if p.style.name == "List Number"]
    assert ids[0] == ids[1] and [nums[i] for i in ids] == [1, 1, 3, 1] and len(set(ids)) == 3
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(manuals.to_pdf(md, "T"))).pages)
    assert "3. 丙" in text and "1. 丁" in text


def test_install_guide():
    md = manuals.install_md()
    assert md.startswith("# PDM 安裝步驟說明書\n\n版本 ") and "install.sh" in md and "PDM_REPO_DIR" in md and "update.sh" in md
    r = PdfReader(io.BytesIO(manuals.to_pdf(md, manuals.INSTALL_TITLE)))
    assert "安裝步驟" in "".join(p.extract_text() or "" for p in r.pages[:2])
    # repo 內的腳本與說明書提到的參數一致
    for opt in ("--site", "--backup-dir", "--yes", "--env-only"):
        assert opt in (REPO / "deploy/install.sh").read_text()
    for opt in ("--ref", "--with-images"):
        assert opt in (REPO / "deploy/make-update-package.sh").read_text()


def test_docs_in_repo_are_current():
    """改了說明文章、選單、角色章節或版號後，要執行 python -m app.tools.manuals 重新產生 docs/。"""
    assert (REPO / "docs/使用說明書.md").read_text(encoding="utf-8") == manuals.user_manual_md(), "請執行 python -m app.tools.manuals"
    assert (REPO / "docs/安裝步驟說明書.md").read_text(encoding="utf-8") == manuals.install_md(), "請執行 python -m app.tools.manuals"
    for f in ("使用說明書.docx", "安裝步驟說明書.docx"):
        assert Document(str(REPO / "docs" / f)).paragraphs


def test_download_api_and_permissions(client, admin, make_user):
    eng = make_user("eng")
    ok(client.post("/api/help/defaults", headers=admin))
    r = ok(client.get("/api/help/manual.md", headers=eng))
    assert "filename*=UTF-8''" in r.headers["content-disposition"] and r.headers["content-type"].startswith("text/markdown")
    md = r.text
    assert "一般同仁版" in md and "### 系統管理員" not in md and "#### 系統更新" not in md and "#### 使用者管理" not in md
    assert "#### 機構計算" in md
    full = ok(client.get("/api/help/manual.md", headers=admin)).text
    assert "### 系統管理員" in full and "#### 系統更新" in full
    # 管理員修改的文章內容會反映在說明書
    arts = ok(client.get("/api/help", headers=admin, params={"scope": "all"})).json()
    aid = next(a["id"] for a in arts["items"] if a["slug"] == "calc-tools")
    ok(client.put(f"/api/help/articles/{aid}", headers=admin, json={"body": "## 自訂段落\n公司內部的計算規定。"}))
    assert "公司內部的計算規定" in ok(client.get("/api/help/manual.md", headers=eng)).text
    r = ok(client.get("/api/help/manual.pdf", headers=eng))
    assert r.content.startswith(b"%PDF") and r.headers["content-type"] == "application/pdf"
    r = ok(client.get("/api/help/manual.docx", headers=eng))
    assert r.content[:2] == b"PK"
    assert client.get("/api/help/manual.exe", headers=eng).status_code == 404
    assert client.get("/api/help/install-guide.pdf", headers=eng).status_code == 403
    r = ok(client.get("/api/help/install-guide.docx", headers=admin))
    assert r.content[:2] == b"PK"
    assert "安裝步驟說明書" in ok(client.get("/api/help/install-guide.md", headers=admin)).text
    assert client.get("/api/help/manual.pdf").status_code == 401
