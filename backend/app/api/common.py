"""API 共用小工具。"""

from urllib.parse import quote


def disposition(filename: str, inline: bool = False) -> str:
    """Content-Disposition：中文檔名用 RFC 5987（filename*），另附 ASCII 備援。"""
    ascii_name = filename.encode("ascii", "ignore").decode() or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
