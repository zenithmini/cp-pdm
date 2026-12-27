"""聊天室下方的選單（rich menu）：圖片由程式產生，按下去等於輸入同樣的文字。"""

import io

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from app.models import User
from app.services import audit
from app.services.line import api, config
from app.services.work_error import TaskError

W, H = 2500, 1686
CELLS = [("待處理", "等你處理的事"), ("訂單", "進度與出貨"), ("需求單", "設計部處理到哪裡"),
         ("交期", "14 天內要出貨"), ("維修", "客戶機台的工單"), ("說明", "可以怎麼問")]
ORANGE, INK, GREY, LINE, TINT = "#EB5F09", "#161519", "#6B6F76", "#E0E3E6", "#FDF4EE"


def areas() -> list[dict]:
    out = []
    for i, (word, _) in enumerate(CELLS):
        x, y = W * (i % 3) // 3, H * (i // 3) // 2
        right, bottom = W * (i % 3 + 1) // 3, H * (i // 3 + 1) // 2
        out.append({"bounds": {"x": x, "y": y, "width": right - x, "height": bottom - y}, "action": {"type": "message", "label": word, "text": word}})
    return out


def _icon(d: ImageDraw.ImageDraw, i: int, cx: int, cy: int) -> None:
    """簡單的線條圖示，粗細一致。"""
    k = {"outline": ORANGE, "width": 16}
    line = {"fill": ORANGE, "width": 16, "joint": "curve"}
    r = 86
    if i == 0:  # 待處理：勾選方塊
        d.rounded_rectangle((cx - r, cy - r, cx + r, cy + r), 24, **k)
        d.line((cx - 44, cy + 4, cx - 10, cy + 40, cx + 50, cy - 36), **line)
    elif i == 1:  # 訂單：單據
        d.rounded_rectangle((cx - 70, cy - r, cx + 70, cy + r), 16, **k)
        for y in (-36, 4, 44):
            d.line((cx - 34, cy + y, cx + 34, cy + y), **line)
    elif i == 2:  # 需求單：對話框
        d.rounded_rectangle((cx - r, cy - 74, cx + r, cy + 46), 28, **k)
        d.line((cx - 30, cy + 46, cx - 44, cy + 90, cx + 14, cy + 46), **line)
    elif i == 3:  # 交期：日曆
        d.rounded_rectangle((cx - r, cy - 68, cx + r, cy + r), 18, **k)
        d.line((cx - r, cy - 18, cx + r, cy - 18), **line)
        for x in (-40, 40):
            d.line((cx + x, cy - 92, cx + x, cy - 48), **line)
    elif i == 4:  # 維修：開口扳手
        d.arc((cx - 96, cy - 96, cx + 24, cy + 24), 270, 540, fill=ORANGE, width=34)
        d.line((cx + 2, cy + 2, cx + 78, cy + 78), fill=ORANGE, width=40)
        d.ellipse((cx + 58, cy + 58, cx + 98, cy + 98), fill=ORANGE)
    else:  # 說明：問號
        d.ellipse((cx - r, cy - r, cx + r, cy + r), **k)
        d.arc((cx - 34, cy - 50, cx + 34, cy + 14), 180, 60, fill=ORANGE, width=16)
        d.line((cx, cy + 8, cx, cy + 26), **line)
        d.ellipse((cx - 11, cy + 42, cx + 11, cy + 64), fill=ORANGE)


def image() -> bytes:
    from app.services.watermark import font_path

    path = font_path()
    if path is None:
        raise TaskError(409, "主機沒有中文字型，無法產生選單圖片")
    big, small = ImageFont.truetype(path, 118), ImageFont.truetype(path, 62)
    img = Image.new("RGB", (W, H), "#FFFFFF")
    d = ImageDraw.Draw(img)
    for i, (word, hint) in enumerate(CELLS):
        b = areas()[i]["bounds"]
        if i == 0:
            d.rectangle((b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]), fill=TINT)
        cx, cy = b["x"] + b["width"] // 2, b["y"] + b["height"] // 2
        _icon(d, i, cx, cy - 170)
        d.text((cx, cy + 50), word, font=big, fill=INK, anchor="mm", stroke_width=2, stroke_fill=INK)
        d.text((cx, cy + 180), hint, font=small, fill=GREY, anchor="mm")
    for x in (W // 3, W * 2 // 3):
        d.line((x, 0, x, H), fill=LINE, width=6)
    d.line((0, H // 2, W, H // 2), fill=LINE, width=6)
    buf = io.BytesIO()
    img.quantize(64).save(buf, "PNG", optimize=True)  # LINE 上限 1 MB
    return buf.getvalue()


def publish(db: Session, user: User) -> str:
    """建立選單並設成預設，成功後刪除舊的。"""
    if not config.has_token():
        raise TaskError(409, "還沒設定 PDM_LINE_ACCESS_TOKEN")
    data = image()
    body = {"size": {"width": W, "height": H}, "selected": True, "name": "PDM 查詢選單", "chatBarText": "PDM 查詢", "areas": areas()}
    try:
        new = api.call("POST", "/v2/bot/richmenu", body)["richMenuId"]
        api.call("POST", f"/v2/bot/richmenu/{new}/content", content=data, ctype="image/png")
        api.call("POST", f"/v2/bot/user/all/richmenu/{new}")
    except api.LineError as e:
        raise TaskError(502, f"LINE 沒有接受選單：{e.message}") from e
    cfg = config.get(db)
    if cfg["menu_id"]:
        try:
            api.call("DELETE", f"/v2/bot/richmenu/{cfg['menu_id']}")
        except api.LineError:
            pass  # 舊的已經不在
    config.put(db, config.KEY, {**cfg, "menu_id": new})
    audit.log(db, user, "line_menu", "system", None, menu=new)
    return new
