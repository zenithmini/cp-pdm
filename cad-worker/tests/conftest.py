"""用真的後端（FastAPI TestClient 當 httpx 傳輸層）＋fake 轉接器測 Worker。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "cad-worker")]

from tests_backend_env import *
