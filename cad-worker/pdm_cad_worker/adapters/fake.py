"""測試用轉接器：不需要 CAD。

原檔若是 JSON，依內容決定結果：
  {"bom": [...], "properties": {...}, "notes": [...],
   "fail": "錯誤訊息", "permanent": true, "sleep": 秒數, "outputs": ["pdf", "stl", ...]}
否則依工作種類產生預設輸出（工程圖／DWG：PDF＋PNG；零件／組立：STEP＋STL＋PNG）。
"""

import json
import struct
import threading
import zlib
from pathlib import Path

from .base import Adapter, PermanentError, Result

DEFAULT_OUTPUTS = {"sw_drawing": ["pdf", "png"], "dwg": ["pdf", "png"], "sw_part": ["step", "stl", "png"], "sw_assembly": ["step", "stl", "png"]}


def minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("latin-1", "replace")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def box_stl(sx: float = 40, sy: float = 20, sz: float = 10) -> bytes:
    v = [(x, y, z) for x in (0, sx) for y in (0, sy) for z in (0, sz)]
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    data = bytearray(b"pdm fake cad".ljust(80, b" "))
    data += struct.pack("<I", len(faces))
    for a, b, c in faces:
        data += struct.pack("<3f", 0, 0, 0)
        for i in (a, b, c):
            data += struct.pack("<3f", *v[i])
        data += b"\0\0"
    return bytes(data)


def solid_png(w: int = 64, h: int = 48, rgb=(70, 130, 180)) -> bytes:
    raw = b"".join(b"\0" + bytes(rgb) * w for _ in range(h))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


STEP_TEXT = "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('pdm fake cad'),'2;1');\nFILE_NAME('fake.step','',(''),(''),'','','');\nFILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"


class FakeAdapter(Adapter):
    name = "fake"

    def __init__(self, options: dict | None = None):
        super().__init__(options or {})
        self._abort = threading.Event()

    def check(self) -> str:
        return "fake 轉接器（測試用，不需要 CAD）"

    def abort(self) -> None:
        self._abort.set()

    def process(self, job: dict, main: Path, outdir: Path) -> Result:
        self._abort.clear()
        try:
            spec = json.loads(main.read_text(encoding="utf-8"))
            if not isinstance(spec, dict):
                spec = {}
        except (UnicodeDecodeError, ValueError):
            spec = {}
        if spec.get("sleep") and self._abort.wait(float(spec["sleep"])):
            raise RuntimeError("已中止")
        if spec.get("fail"):
            if spec.get("permanent"):
                raise PermanentError(str(spec["fail"]))
            raise RuntimeError(str(spec["fail"]))
        result = Result(properties={str(k): str(v) for k, v in (spec.get("properties") or {}).items()}, notes=list(spec.get("notes") or []))
        if job["kind"] == "sw_assembly":
            result.bom = spec.get("bom") or []
        refs = [r["filename"] for r in job.get("references", [])]
        if refs:
            result.notes.append("參考檔：" + "、".join(refs))
        stem = Path(job["file"]["filename"]).stem
        writers = {
            "pdf": lambda: minimal_pdf(f"PDM fake {job['kind']} {job['document']['number']}"),
            "step": lambda: STEP_TEXT.encode(),
            "stl": box_stl,
            "png": solid_png,
        }
        for kind in spec.get("outputs") or DEFAULT_OUTPUTS.get(job["kind"], []):
            if kind in writers:
                path = outdir / f"{stem}.{kind}"
                path.write_bytes(writers[kind]())
                result.files[kind] = path
        return result
