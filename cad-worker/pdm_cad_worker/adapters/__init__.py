"""CAD 轉接器：每種 CAD 一個，實作 adapters.base.Adapter。"""

from .base import Adapter, PermanentError, Result


def create(name: str, options: dict) -> Adapter:
    if name == "solidworks":
        from .solidworks import SolidWorksAdapter

        return SolidWorksAdapter(options)
    if name == "autocad":
        from .autocad import AutoCadAdapter

        return AutoCadAdapter(options)
    if name == "fake":
        from .fake import FakeAdapter

        return FakeAdapter(options)
    raise SystemExit(f"不支援的轉接器：{name}")


__all__ = ["Adapter", "PermanentError", "Result", "create"]
