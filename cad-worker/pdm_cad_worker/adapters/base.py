"""轉接器介面。"""

from dataclasses import dataclass, field
from pathlib import Path


class PermanentError(Exception):
    """重試也不會成功的錯誤（例如檔案損毀、格式不支援），伺服器直接標成失敗。"""


@dataclass
class Result:
    bom: list[dict] | None = None  # 只有組立：[{find_no, number, name, quantity, unit, note, file}]
    properties: dict[str, str] = field(default_factory=dict)
    files: dict[str, Path] = field(default_factory=dict)  # pdf / step / stl / png
    notes: list[str] = field(default_factory=list)

    def payload(self) -> dict:
        return {"bom": self.bom, "properties": self.properties, "notes": self.notes}


class Adapter:
    name = ""

    def __init__(self, options: dict):
        self.options = options

    def check(self) -> str:
        """確認 CAD 可以啟動，回傳版本資訊。"""
        return "ok"

    def process(self, job: dict, main: Path, outdir: Path) -> Result:
        raise NotImplementedError

    def abort(self) -> None:
        """工作逾時：強制關閉 CAD 程式。"""

    def close(self) -> None:
        """Worker 結束時關閉 CAD。"""
