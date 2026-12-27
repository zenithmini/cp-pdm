"""LINE 訊息的內容與版面（Flex Message）。

Card 只有固定欄位，明細列的名稱也有限定（LABELS）。各模組不能把任意文字放進來：
金額、成本、圖號、規格、備註、原因與對話內容一律不放，要看請開 PDM。
"""

from dataclasses import asdict, dataclass, field

from app.config import get_settings

LABELS = {"負責組員", "希望完成", "預計完成", "原預計完成", "交期", "原交期", "預計出貨", "出貨日", "已出台數", "變更項目", "結論", "類型", "類別",
          "預定日", "處理期限", "完成日", "已完成"}
KIND = {"request": "需求單", "order": "訂單與交期", "inquiry": "客戶詢價", "service": "客訴與維修"}
TONE = {"info": "#4A4D55", "good": "#2F7D4F", "warn": "#C94F05", "bad": "#C62828"}
INK, GREY, LINE, ACCENT = "#161519", "#6B6F76", "#E5E7EA", "#C94F05"
MAX_CARDS = 10  # LINE 一則輪播最多 12 張


def clip(v, n: int = 60) -> str:
    s = " ".join(str(v or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


@dataclass(frozen=True)
class Card:
    kind: str  # KIND
    title: str  # 程式裡寫好的句子
    number: str = ""
    customer: str = ""
    name: str = ""  # 案件名稱：機型、需求類型、詢價主旨或機台
    rows: tuple[tuple[str, str], ...] = ()
    notes: tuple[str, ...] = ()  # 系統判斷的延誤原因（sales_orders.assess），不是人寫的文字
    tone: str = "info"
    path: str = ""
    ref: tuple[str, int] | None = None  # 送出前再確認本人還看得到
    todo: bool = False  # 等本人處理的事；彙整有「等你處理」的段落，不重複列在變動裡

    def __post_init__(self):
        bad = {k for k, _ in self.rows} - LABELS
        if bad or self.kind not in KIND or self.tone not in TONE:
            raise ValueError(f"LINE 訊息不能放這個欄位：{bad or (self.kind, self.tone)}")

    def data(self) -> dict:
        return asdict(self)


def load(d: dict) -> Card:
    return Card(**{**d, "rows": tuple(tuple(x) for x in d.get("rows", ())), "notes": tuple(d.get("notes", ())),
                   "ref": tuple(d["ref"]) if d.get("ref") else None})


# ---------------------------------------------------------------- 版面元件


def text(v: str, size: str = "sm", color: str = INK, **extra) -> dict:
    return {"type": "text", "text": v or "—", "size": size, "color": color, "wrap": True, **extra}


def row(label: str, v: str) -> dict:
    return {"type": "box", "layout": "baseline", "spacing": "sm", "contents": [
        text(label, "sm", GREY, flex=3), text(clip(v), "sm", INK, flex=5)]}


def link_action(path: str, label: str = "開啟 PDM") -> dict | None:
    base = get_settings().app_base_url.rstrip("/")
    if not path or not base.startswith(("https://", "http://")) or "//localhost" in base:
        return None
    return {"type": "uri", "label": label, "uri": base + path}


def message_action(label: str, say: str) -> dict:
    return {"type": "message", "label": label, "text": say}


def postback(label: str, data: str, say: str) -> dict:
    return {"type": "postback", "label": clip(label, 20), "data": data[:300], "displayText": clip(say, 100)}


def bubble(kind: str, tone: str, body: list[dict], buttons: list[dict | None] = ()) -> dict:
    out = {
        "type": "bubble", "size": "mega",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": TONE[tone], "paddingAll": "12px",
                   "contents": [text(kind, "xs", "#FFFFFF")]},
        "body": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": body},
    }
    acts = [b for b in buttons if b]
    if acts:
        out["footer"] = {"type": "box", "layout": "vertical", "spacing": "sm", "contents": [
            {"type": "button", "style": "secondary", "height": "sm", "action": a} for a in acts]}
    return out


def flex(alt: str, contents: dict, quick: list[dict] = ()) -> dict:
    m = {"type": "flex", "altText": clip(alt, 390), "contents": contents}
    if quick:
        m["quickReply"] = {"items": [{"type": "action", "action": a} for a in quick[:13]]}
    return m


MENU = [message_action("待處理", "待處理"), message_action("交期", "交期"), message_action("說明", "說明")]


# ---------------------------------------------------------------- 通知


def _bubble(c: Card, show_link: bool) -> dict:
    body = [text(c.title, "lg", INK, weight="bold")]
    head = "　".join(x for x in (c.number, clip(c.customer)) if x)
    if head:
        body.append(text(head, "md", INK))
    if c.name:
        body.append(text(clip(c.name, 80), "sm", GREY))
    if c.rows:
        body += [{"type": "separator", "color": LINE, "margin": "md"}, *[row(k, v) for k, v in c.rows]]
    body += [text(f"・{clip(n)}", "sm", TONE["bad"] if c.tone == "bad" else ACCENT) for n in c.notes[:4]]
    return bubble(KIND[c.kind], c.tone, body, [link_action(c.path) if show_link else None])


def alt(c: Card) -> str:
    return clip(f"{c.title}：{c.number} {c.customer}", 200)


def notices(cards: list[Card], show_link: bool) -> dict:
    """一則訊息放一件或多件事。"""
    first = alt(cards[0]) + (f"，等 {len(cards)} 件" if len(cards) > 1 else "")
    if len(cards) == 1:
        return flex(first, _bubble(cards[0], show_link), MENU)
    items = [_bubble(c, show_link) for c in cards[:MAX_CARDS]]
    if len(cards) > MAX_CARDS:
        items.append(bubble("還有其他變動", "info", [text(f"還有 {len(cards) - MAX_CARDS} 件，請到 PDM 看通知", "md")],
                            [link_action("/home") if show_link else None]))
    return flex(first, {"type": "carousel", "contents": items}, MENU)


# ---------------------------------------------------------------- 清單與彙整


@dataclass
class Item:
    """清單的一列：上面是編號與客戶，下面是狀態與日期。"""

    head: str
    sub: str = ""
    tone: str = "info"
    action: dict | None = None


@dataclass
class Section:
    title: str
    items: list[Item] = field(default_factory=list)
    more: int = 0  # 沒列出的件數
    tone: str = "info"


def _item(i: Item) -> dict:
    out = {"type": "box", "layout": "vertical", "spacing": "xs", "paddingTop": "6px", "paddingBottom": "6px",
           "contents": [text(clip(i.head), "sm", INK, weight="bold")]}
    if i.sub:
        out["contents"].append(text(clip(i.sub, 90), "xs", TONE[i.tone] if i.tone != "info" else GREY))
    if i.action:
        out["action"] = i.action
    return out


def listing(title: str, tone: str, sections: list[Section], buttons: list[dict | None] = (), quick: list[dict] = (), alt_text: str = "") -> dict:
    body: list[dict] = []
    for n, s in enumerate(sections):
        if s.title:
            body.append(text(s.title, "sm", TONE[s.tone], weight="bold", **({"margin": "lg"} if n else {})))
        for i in s.items:
            body.append(_item(i))
        if s.more:
            body.append(text(f"還有 {s.more} 件", "xs", GREY))
    return flex(alt_text or title, bubble(title, tone, body or [text("目前沒有資料", "sm", GREY)], buttons), list(quick) or MENU)


def say(title: str, lines: list[str], buttons: list[dict | None] = (), quick: list[dict] = (), tone: str = "info") -> dict:
    """純文字說明。"""
    body = [text(title, "lg", INK, weight="bold"), *[text(x) for x in lines]]
    return flex(f"{title}：{lines[0] if lines else ''}", bubble("PDM", tone, body, buttons), list(quick))
