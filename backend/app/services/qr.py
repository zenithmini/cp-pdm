"""圖面 QR 碼（P25）：已發行圖面的核准章旁印 QR 碼，手機掃描後查詢這張圖是不是最新版。

代碼 = 版本 id + HMAC 簽章，不能猜、也不能改 id 去查別的版本；改 PDM_SECRET_KEY 後舊代碼全部失效。
"""

import base64
import hashlib
import hmac

from app.config import get_settings

SIG_LEN = 12


def _sig(version_id: int) -> str:
    key = get_settings().secret_key.encode()
    digest = hmac.new(key, f"qr:{version_id}".encode(), hashlib.sha256).digest()
    return base64.b32encode(digest).decode().lower()[:SIG_LEN]


def token_for(version_id: int) -> str:
    return f"{version_id}-{_sig(version_id)}"


def parse(token: str) -> int | None:
    """驗證代碼，回傳版本 id；不正確時回傳 None。"""
    vid, sep, sig = (token or "").partition("-")
    if not sep or not vid.isdigit() or len(vid) > 12 or len(sig) != SIG_LEN:
        return None
    if not hmac.compare_digest(sig, _sig(int(vid))):
        return None
    return int(vid)


def base_url() -> str:
    s = get_settings()
    return (s.qr_base_url or s.app_base_url).rstrip("/")


def url_for(version_id: int) -> str:
    return f"{base_url()}/q/{token_for(version_id)}"
