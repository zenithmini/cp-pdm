"""沿用後端測試的設定（SQLite、本機儲存、inline 背景工作）與 fixture。"""

import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("backend_conftest", Path(__file__).resolve().parents[2] / "backend" / "tests" / "conftest.py")
_mod = importlib.util.module_from_spec(_spec)
sys.modules["backend_conftest"] = _mod
_spec.loader.exec_module(_mod)

fresh_db = _mod.fresh_db
client = _mod.client
admin = _mod.admin
login = _mod.login
