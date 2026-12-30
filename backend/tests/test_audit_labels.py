"""稽核紀錄頁的中文名稱：後端 audit.log 用到的 action、entity_type 都要在 frontend/src/lib/api.ts 有對應。

新增 audit.log 之後這裡失敗時：
- 「沒有中文名稱」：到 api.ts 的 ACTIONS（動作）或 ENTITY_TYPES（對象）補上。
- 「不是字面值」：盡量直接寫字串；真的要用變數或 f-string 時，在 _dynamic() 登記可能的值。
"""

import ast
import re
from functools import lru_cache
from pathlib import Path
from typing import get_args

import pytest

from app.api.work_calendar import DecideIn
from app.api.work_tasks import ReportIn
from app.models import Decision, ReviewStatus
from app.services import i18n, reuse

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "backend" / "app"
API_TS = REPO / "frontend" / "src" / "lib" / "api.ts"


@pytest.fixture(autouse=True)
def fresh_db():
    """只讀原始碼，不必像其他測試每次重建資料庫（蓋掉 conftest 的同名 fixture）。"""


@lru_cache
def _calls() -> list[tuple[str, str, ast.Call]]:
    """backend/app 的所有函式呼叫：（檔案、呼叫的名稱、節點）。用語法樹，跨行的呼叫也抓得到。"""
    out = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)):
                out.append((rel, ast.unparse(n.func), n))
    return out


def _arg(call: ast.Call, name: str, pos: int | None) -> ast.expr | None:
    kw = next((k.value for k in call.keywords if k.arg == name), None)
    return kw or (call.args[pos] if pos is not None and len(call.args) > pos else None)


def _literals(node: ast.expr | None) -> list[str] | None:
    """字面字串；`"a" if x else "b"` 兩邊都算。其他寫法回傳 None。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        a, b = _literals(node.body), _literals(node.orelse)
        return a + b if a and b else None
    return None


def _passed(func: str, pos: int | None = None, default: str = "", also: dict[str, list[str]] | None = None) -> list[tuple[str, str]]:
    """action 由呼叫端傳進 func 再寫稽核紀錄：收集所有呼叫端傳的值。pos 是 action 的位置，None 代表只用關鍵字傳。

    also 是呼叫端用變數傳時可能的值；沒登記的變數會失敗。
    """
    out = [(default, f"{func} 的預設值")] if default else []
    for file, name, call in _calls():
        node = _arg(call, "action", pos) if name.split(".")[-1] == func else None
        if node is None:
            continue
        where, src = f"{file}:{call.lineno}", ast.unparse(node)
        values = _literals(node) or (also or {}).get(src)
        assert values, f"{where} 傳給 {func} 的動作 {src} 不是字面值，請改用字串，或在 test_audit_labels.py 的 _dynamic() 登記可能的值"
        out += [(v, where) for v in values]
    return out


def _dynamic() -> dict[tuple[str, str], list]:
    """用變數或 f-string 寫的 action、entity_type：（檔案、運算式）→ 可能的值。"""
    kind = {"services/sales_requests.py": ["request"], "services/sales_orders.py": ["order"]}
    sales = [(f"sales_{k}_{a}", at) for a, at in _passed("event", 3, also={"risk": ["risk", "late"]})
             for k in kind.get(at.split(":")[0], ["request", "order"])]
    review = [f"review_{s.value}" for s in (ReviewStatus.rejected, ReviewStatus.cancelled, ReviewStatus.approved)]
    return {
        ("api/documents.py", "mode"): ["preview", "download"],
        ("services/ai/chat.py", "action"): _passed("answer_once", 3, "ai_ask"),
        ("services/ai/chat.py", "action.split('_')[0]"): [(a.split("_")[0], at) for a, at in _passed("answer_once", 3, "ai_ask")],
        ("services/ai/dr_ai.py", "target_type"): ["design_review", "project"],
        ("services/ai/extract.py", "target_type"): ["document", "part"],
        ("services/ai/extract.py", "s.target_type"): ["document", "part"],
        ("services/i18n.py", "ckind"): list(i18n.KINDS),
        ("services/items.py", "action"): _passed("create", default="item_create"),
        ("services/overtime.py", "f'overtime_{action}'"): [f"overtime_{a}" for a in get_args(DecideIn.model_fields["action"].annotation)],
        ("services/part_search.py", "action"): _passed("set_params", default="item_params"),
        ("services/portal.py", "action"): _passed("_audit", 1),
        ("services/reuse.py", "action"): _passed("set_preference", default="reuse_preference"),
        ("services/reuse.py", "kind"): list(reuse.KINDS),
        ("services/reuse.py", "r.a_kind"): list(reuse.KINDS),
        ("services/sales_common.py", "f'sales_{kind}_{action}'"): sales,
        ("services/sales_common.py", "f'sales_{kind}'"): ["sales_request", "sales_order"],
        ("services/submittals.py", "action"): _passed("_vaudit", 1),
        ("services/versioning.py", "action"): _passed("release", default="release"),
        ("services/work_tasks.py", "f'task_{action}'"): [f"task_{a}" for a in get_args(ReportIn.model_fields["action"].annotation)],
        ("services/work_tasks.py", "action"): _passed("_relinked", 3),
        ("services/workflow.py", "decision.value"): [d.value for d in Decision],
        ("services/workflow.py", "f'review_{status.value}'"): review,
    }


@lru_cache
def _used() -> tuple[dict[str, str], dict[str, str]]:
    """audit.log 用到的 action 與 entity_type：代碼 → 第一個出現的位置。"""
    actions: dict[str, str] = {}
    entities: dict[str, str] = {}
    dynamic = _dynamic()
    unknown, seen = [], set()
    for file, name, call in _calls():
        if name != "audit.log":
            continue
        where = f"{file}:{call.lineno}"
        for found, arg, pos in ((actions, "action", 2), (entities, "entity_type", 3)):
            node = _arg(call, arg, pos)
            key = (file, ast.unparse(node) if node else "")
            values = _literals(node)
            if values is None:
                seen.add(key)
                values = dynamic.get(key)
            if not values:
                unknown.append(f"{where} 的 {arg}：{key[1]}")
                continue
            for v in values:
                code, at = v if isinstance(v, tuple) else (v, where)
                found.setdefault(code, at)
    assert not unknown, "audit.log 的參數不是字面值，請改用字串，或在 test_audit_labels.py 的 _dynamic() 登記可能的值：\n" + "\n".join(unknown)
    assert not set(dynamic) - seen, f"_dynamic() 有已經用不到的登記，請刪除：{sorted(set(dynamic) - seen)}"
    return actions, entities


def _labels(const: str) -> dict[str, str]:
    """讀 api.ts 的 `export const <const>: Record<string, string> = { ... };`。"""
    m = re.search(rf"^export const {const}: Record<string, string> = \{{\n(.*?)^\}};", API_TS.read_text(encoding="utf-8"), re.M | re.S)
    assert m, f"api.ts 找不到 {const}"
    return {a or b: label for a, b, label in re.findall(r'^\s*(?:"([^"]+)"|(\w+)): "([^"]*)",', m[1], re.M)}


def _check(used: dict[str, str], const: str) -> None:
    labels = _labels(const)
    missing = [f"{code}（{at}）" for code, at in sorted(used.items()) if labels.get(code, code) in ("", code)]
    assert not missing, f"稽核紀錄有 {len(missing)} 個代碼沒有中文名稱，請補在 frontend/src/lib/api.ts 的 {const}：\n" + "\n".join(missing)


def test_scan_finds_the_calls():
    """掃描或解析壞掉時不能默默通過：抽查字面、二選一、變數與 f-string 的寫法。"""
    actions, entities = _used()
    assert len(actions) > 500 and len(entities) > 80
    assert {"login", "gauge_borrow", "glossary.create", "undo_checkout", "force_unlock", "direct_release", "import_release", "portal_view",
            "submittal_portal_submit", "knowledge_ask", "overtime_approve", "task_done", "task_link", "review_rejected",
            "sales_request_done", "sales_order_file_add", "sales_order_late"} <= set(actions)
    assert {"document", "gauge", "knowledge", "sales_order", "item"} <= set(entities)
    assert len(_labels("ACTIONS")) > 300 and _labels("ACTIONS")["login"] == "登入"


def test_every_action_has_label():
    _check(_used()[0], "ACTIONS")


def test_every_entity_type_has_label():
    _check(_used()[1], "ENTITY_TYPES")


def test_entity_labels_are_distinct():
    """對象的篩選選單只顯示名稱，兩個代碼同名就分不出來。"""
    labels = list(_labels("ENTITY_TYPES").values())
    assert not {x for x in labels if labels.count(x) > 1}
