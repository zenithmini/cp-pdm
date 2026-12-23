"""機構計算工具箱（P54）。

七個工具：螺栓（JIS B 1083，可選 VDI 2230 詳細）、軸承壽命（ISO 281）、軸強度與撓度、平行鍵（JIS B 1301）、壓縮彈簧、
O 型環溝（JIS B 2401）、油封（JIS B 2402）。每個工具是純函式：輸入 → 中間值（附公式）與判定項目。
計算紀錄存在 calc_runs；判定項目可寫入 P34 計算書的關鍵結果。
單位：N、mm、N·m、MPa、rpm、h；材料楊氏、剛性係數用 GPa。
"""

from __future__ import annotations

import io
import math
import re
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import CalcRun, DocState, DocType, Document, Item, Material, PurchasedPart, Role, SystemSetting, User, utcnow
from app.services import audit, cam_tools, drive_tools, fits, fluid_tools, spindle_tools, stiffness_tools, thermal_tools
from app.services import mech_tables as T
from app.services.versioning import VersioningError

KEY = "mech_calc"
BEARING_FIT_KEY = "mech_calc_bearing_fit"
DEFAULTS = {
    "fit": {},
    "press_fit": {"sf": 1.5, "max_temp": 250.0},
    "bearing_fit": {},
    "roller_cam": {"static_sf": 2.0, "sigma_allow": 1500.0},
    "axis_motor": {"inertia_max": 10.0, "torque_margin": 0.8},
    "main_bearing": {"static_sf": 2.0},
    "clamp": {"sf": 1.5},
    "bolt": {"yield_sf": 1.0, "slip_sf": 1.2},
    "bearing": {},
    "shaft": {"static_sf": 2.0, "fatigue_sf": 1.5, "deflection_ratio": 3000.0},
    "key": {"p_steel": 100.0, "p_cast": 50.0, "shear_sf": 2.0},
    "spring": {"tau_ratio": 0.45, "deflection_use": 0.8, "slenderness": 4.0},
    "oring": {"dyn_min": 8.0, "dyn_max": 25.0, "static_min": 8.0, "static_max": 30.0, "face_min": 15.0, "face_max": 30.0,
              "fill_max": 85.0, "stretch_max": 8.0, "bu_dynamic": 10.0, "bu_static": 12.0},
    "oil_seal": {"v_NBR": 12.0, "v_ACM": 18.0, "v_VMQ": 25.0, "v_FKM": 30.0, "ra_min": 0.2, "ra_max": 0.63, "plain_pressure": 0.03},
    **cam_tools.CAM_DEFAULTS,
    **stiffness_tools.STIFF_DEFAULTS,
    **spindle_tools.SPINDLE_DEFAULTS,
    **thermal_tools.THERMAL_DEFAULTS,
    **fluid_tools.FLUID_DEFAULTS,
    **drive_tools.DRIVE_DEFAULTS,
}
SETTING_LABELS = {
    "fit": {},
    "press_fit": {"sf": "干涉配合安全係數下限", "max_temp": "熱裝加熱溫度上限 °C"},
    "bearing_fit": {},
    "roller_cam": {"static_sf": "滾子靜安全係數下限", "sigma_allow": "容許接觸應力 MPa"},
    "axis_motor": {"inertia_max": "慣量比上限", "torque_margin": "扭矩使用率上限（峰值、實效）"},
    "main_bearing": {"static_sf": "靜安全係數下限"},
    "clamp": {"sf": "夾緊安全係數下限"},
    "bolt": {"yield_sf": "降伏安全係數下限", "slip_sf": "防滑安全係數下限"},
    "bearing": {},
    "shaft": {"static_sf": "靜強度安全係數下限", "fatigue_sf": "疲勞安全係數下限", "deflection_ratio": "跨距 ÷ 撓度下限"},
    "key": {"p_steel": "容許面壓（鋼轂）MPa", "p_cast": "容許面壓（鑄鐵轂）MPa", "shear_sf": "剪應力安全係數"},
    "spring": {"tau_ratio": "容許剪應力 ÷ 抗拉強度", "deflection_use": "最大撓度 ÷ 可用撓度上限", "slenderness": "自由長 ÷ 平均徑上限"},
    "oring": {"dyn_min": "運動用壓縮率下限 %", "dyn_max": "運動用壓縮率上限 %", "static_min": "圓筒固定壓縮率下限 %",
              "static_max": "圓筒固定壓縮率上限 %", "face_min": "平面固定壓縮率下限 %", "face_max": "平面固定壓縮率上限 %",
              "fill_max": "充填率上限 %", "stretch_max": "伸長率上限 %", "bu_dynamic": "運動用需背環壓力 MPa", "bu_static": "固定用需背環壓力 MPa"},
    "oil_seal": {"v_NBR": "NBR 容許周速 m/s", "v_ACM": "ACM 容許周速 m/s", "v_VMQ": "VMQ 容許周速 m/s", "v_FKM": "FKM 容許周速 m/s",
                 "ra_min": "軸粗糙度下限 Ra μm", "ra_max": "軸粗糙度上限 Ra μm", "plain_pressure": "一般型容許壓力 MPa"},
    **cam_tools.CAM_LABELS,
    **stiffness_tools.STIFF_LABELS,
    **spindle_tools.SPINDLE_LABELS,
    **thermal_tools.THERMAL_LABELS,
    **fluid_tools.FLUID_LABELS,
    **drive_tools.DRIVE_LABELS,
}
CALC_KIND = {"bolt": "bolt", "bearing": "bearing", "shaft": "strength", "key": "strength", "spring": "spring", "oring": "seal",
             "oil_seal": "seal", "roller_cam": "strength", "axis_motor": "motor", "main_bearing": "bearing", "clamp": "strength",
             "fit": "fit", "press_fit": "fit", "bearing_fit": "fit",
             "cam_index": "strength", "cam_lead": "strength", "cam_barrel": "strength",
             "torsion_stiffness": "strength", "tilt_stiffness": "strength", "index_budget": "strength", "iso230": "strength",
             "cutting_power": "motor", "spindle_bearing": "bearing", "spindle_stiffness": "strength", "swivel_balance": "motor",
             "bearing_heat": "bearing", "thermal_growth": "strength", "lubrication": "bearing", "cooling": "strength",
             "clamp_cylinder": "strength", "hyd_cylinder": "strength", "pipe_loss": "strength", "accumulator": "strength",
             "air_consumption": "strength", "tailstock": "strength", "worm_gear": "strength", "backlash_gear": "strength",
             "drive_compare": "strength"}


def fail(status: int, msg: str):
    raise VersioningError(status, msg)


def _editor(user: User) -> None:
    if user.role not in (Role.admin, Role.engineer):
        fail(403, "只有工程師與管理員可以儲存計算紀錄")


# ---------------------------------------------------------------- 工具與欄位定義


def _f(key, label, unit="", default=None, required=True, kind="number", options=None, help="", show=None):
    """show={"欄位": [值…]}：只有該欄位是這些值時才顯示（前端用）。"""
    return {"key": key, "label": label, "unit": unit, "default": default, "required": required, "type": kind,
            "options": options or [], "help": help, "show": show or {}}


def _opts(d: dict) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


MATERIAL_FIELD = _f("material", "材料", kind="material", required=False, help="選材料主檔帶入強度；也可以直接填")

TOOLS = {
    "bolt": {
        "label": "螺栓鎖緊與強度", "group": "結合與傳動", "standard": "JIS B 1083／ISO 898-1（可選 VDI 2230 詳細）",
        "fields": [
            _f("method", "計算方法", kind="select", default="jis",
               options=_opts({"jis": "JIS B 1083（標準，扭力係數 K）", "vdi": "VDI 2230（詳細，螺紋與承面摩擦係數）"})),
            _f("size", "螺紋", kind="select", default="M10", options=[{"value": k, "label": k} for k in T.ALL_THREADS],
               help="細牙依 JIS B 0205"),
            _f("grade", "強度等級", kind="select", default="8.8", options=[{"value": k, "label": k} for k in T.GRADES],
               help="鋼 ISO 898-1／JIS B 1051；不鏽鋼 ISO 3506／JIS B 1054（M24 以下）"),
            _f("count", "支數", "支", 4),
            _f("k", "扭力係數 K", "", 0.17, help="黑皮或鍍鋅塗油約 0.17，無潤滑約 0.2", show={"method": ["jis"]}),
            _f("ratio", "鎖緊力比例", "", 0.7, help="JIS B 1083 標準鎖緊力為降伏的 70%", show={"method": ["jis"]}),
            _f("mu_g", "螺紋摩擦係數 μG", "", 0.12, show={"method": ["vdi"]}),
            _f("mu_k", "承面摩擦係數 μK", "", 0.12, show={"method": ["vdi"]}),
            _f("nu", "鎖緊利用率 ν", "", 0.9, help="鎖緊時等效應力達降伏強度的比例", show={"method": ["vdi"]}),
            _f("fa", "軸向外力（合計）", "N", 0), _f("fq", "剪力（合計）", "N", 0),
            _f("mu_t", "接合面摩擦係數 μT", "", 0.15), _f("phi", "負荷係數 Φ", "", 0.2, help="外力傳到螺栓的比例，一般 0.1～0.3"),
        ],
    },
    "bearing": {
        "label": "軸承壽命", "group": "結合與傳動", "standard": "ISO 281",
        "fields": [
            _f("type", "型式", kind="select", default="ball", options=_opts({"ball": "滾珠軸承", "roller": "滾子軸承"})),
            _f("c", "動額定負荷 C", "kN", 13.5),
            _f("fr", "徑向負荷 Fr", "N", 1000), _f("fa", "軸向負荷 Fa", "N", 0),
            _f("x", "徑向係數 X", "", 1.0), _f("y", "軸向係數 Y", "", 0.0),
            _f("p", "等價負荷 P（直接填）", "N", None, required=False, help="有填時不用 X、Y 計算"),
            _f("rpm", "轉速", "rpm", 1500),
            _f("reliability", "可靠度", kind="select", default="90", options=[{"value": k, "label": f"{k}%"} for k in T.RELIABILITY]),
            _f("hours", "需求壽命", "h", 20000),
        ],
    },
    "shaft": {
        "label": "軸強度與撓度", "group": "結合與傳動", "standard": "實心圓軸、von Mises、Goodman",
        "fields": [
            _f("d", "軸徑 d", "mm", 30), _f("span", "支點跨距 L", "mm", 200),
            _f("load", "中央集中負荷 F", "N", 2000, required=False, help="簡支樑；有填時自動算彎矩與撓度"),
            _f("moment", "彎矩 M（直接填）", "N·m", None, required=False),
            _f("torque", "扭矩 T", "N·m", None, required=False),
            _f("power", "傳動功率", "kW", None, required=False, help="沒填扭矩時用功率與轉速換算"),
            _f("rpm", "轉速", "rpm", None, required=False),
            _f("kt", "應力集中係數 Kt", "", 2.0, help="鍵槽約 2.0；光軸 1.0"),
            MATERIAL_FIELD,
            _f("yield_strength", "降伏強度", "MPa", 345), _f("tensile_strength", "抗拉強度", "MPa", 570),
            _f("elastic_modulus", "楊氏係數", "GPa", 205),
        ],
    },
    "key": {
        "label": "平行鍵", "group": "結合與傳動", "standard": "JIS B 1301",
        "fields": [
            _f("d", "軸徑 d", "mm", 30), _f("length", "鍵長 l", "mm", 40), _f("torque", "扭矩 T", "N·m", 100),
            _f("end", "鍵端形狀", kind="select", default="flat", options=_opts({"flat": "平頭（全長有效）", "round": "圓頭（有效長 l − b）"})),
            _f("hub", "轂材質", kind="select", default="steel", options=_opts({"steel": "鋼", "cast": "鑄鐵"})),
            _f("key_yield", "鍵材降伏強度", "MPa", 345, help="S45C 約 345 MPa"),
        ],
    },
    "spring": {
        "label": "壓縮彈簧", "group": "結合與傳動", "standard": "兩端磨平密著，Wahl 修正",
        "fields": [
            _f("wire", "線徑 d", "mm", 2.0), _f("mean_d", "平均徑 D", "mm", 16.0), _f("turns", "有效圈數 n", "圈", 8),
            _f("free_length", "自由長 L0", "mm", 50.0), _f("f1", "負荷 F1（安裝）", "N", 20, required=False),
            _f("f2", "負荷 F2（最大）", "N", 50),
            MATERIAL_FIELD,
            _f("tensile_strength", "抗拉強度", "MPa", 1720), _f("shear_modulus", "剛性係數 G", "GPa", 78.5),
        ],
    },
    "oring": {
        "label": "O 型環溝", "group": "密封", "standard": "JIS B 2401（溝尺寸為常用值，請對照規範或型錄）",
        "fields": [
            _f("size", "O 型環", kind="select", default="P20",
               options=[{"value": "custom", "label": "自訂尺寸"}] + [{"value": k, "label": f"{k}（{d1}×{d2}）"} for k, (d1, d2) in T.ORINGS.items()]),
            _f("d1", "內徑 d1", "mm", 19.8, required=False), _f("d2", "線徑 d2", "mm", 2.4, required=False),
            _f("usage", "用途", kind="select", default="piston",
               options=_opts({"piston": "往復運動（活塞）", "rod": "往復運動（桿）", "static_piston": "圓筒固定（活塞側）",
                              "static_rod": "圓筒固定（桿側）", "face": "平面固定"})),
            _f("hardness", "硬度", kind="select", default="70", options=_opts({"70": "Hs70", "90": "Hs90"})),
            _f("mate_dia", "配合面直徑", "mm", 24, required=False, help="活塞型填缸徑，桿型填軸徑；平面固定不用填"),
            _f("groove_dia", "溝底徑", "mm", 20, required=False, help="平面固定不用填"),
            _f("depth", "溝深（平面固定）", "mm", None, required=False),
            _f("width", "溝寬 b", "mm", 3.2),
            _f("pressure", "使用壓力", "MPa", 5), _f("backups", "背環數量", kind="select", default="0",
                                                  options=_opts({"0": "不加", "1": "1 個", "2": "2 個"})),
            _f("gap", "直徑間隙", "mm", None, required=False, help="缸徑 − 活塞外徑（或桿孔徑 − 桿徑）"),
        ],
    },
    "oil_seal": {
        "label": "油封", "group": "密封", "standard": "JIS B 2402（常用尺寸與限值為參考值）",
        "fields": [
            _f("d", "軸徑 d", "mm", 40), _f("bore", "殼孔徑 D", "mm", 62, required=False), _f("width", "寬 b", "mm", 8, required=False),
            _f("rpm", "轉速", "rpm", 3000),
            _f("type", "型式", kind="select", default="TC", options=_opts(T.SEAL_TYPES)),
            _f("lip", "唇材質", kind="select", default="NBR", options=[{"value": k, "label": k} for k in T.SEAL_MATERIALS]),
            _f("temp", "使用溫度", "°C", 80), _f("pressure", "內壓", "MPa", 0),
            _f("ra", "軸表面粗糙度 Ra", "μm", None, required=False), _f("hrc", "軸硬度", "HRC", None, required=False),
            _f("runout", "軸偏擺（TIR）", "mm", None, required=False), _f("offset", "殼孔偏心", "mm", None, required=False),
        ],
    },
}


# ---------------------------------------------------------------- 轉台與搖擺頭（P55）

GROUP_ROTARY = "轉台與搖擺頭"
AXIS_TYPES = {"c": "C 軸（垂直旋轉軸）", "tilt": "A／B 傾斜軸（五軸搖籃）", "head": "搖擺頭（水平擺動軸）"}

ROTARY_TOOLS = {
    "roller_cam": {
        "label": "滾齒凸輪傳動", "group": GROUP_ROTARY, "standard": "凸輪從動件壽命、Hertz 線接觸（以型錄為準）",
        "fields": [
            _f("z", "轉塔滾子數 Z", "顆", 24), _f("starts", "凸輪頭數 n", "頭", 1),
            _f("turret_r", "滾子節圓半徑 R", "mm", 80), _f("cam_d", "凸輪節圓直徑", "mm", 70),
            _f("engaged", "同時受力滾子數", "顆", 2, help="有預壓的滾齒凸輪一般為 2"),
            _f("pressure_angle", "壓力角", "°", 0, help="滾子受力方向與轉塔切線的夾角"),
            _f("preload", "每顆滾子預壓力", "N", 0, required=False),
            _f("roller_d", "滾子外徑", "mm", 30), _f("roller_w", "滾子有效寬度", "mm", 14),
            _f("roller_c", "滾子動額定負荷 C", "kN", 12.5), _f("roller_c0", "滾子靜額定負荷 C0", "kN", 15.0),
            _f("cam_r", "凸輪面曲率半徑", "mm", None, required=False, help="空白視為平面；凸面填正值、凹面填負值"),
            _f("torque", "常用輸出扭矩（轉盤）", "N·m", 250), _f("torque_max", "最大輸出扭矩（轉盤）", "N·m", 600,
                                                                 help="加減速或切削時的最大值；可從馬達選型紀錄帶入"),
            _f("cam_rpm", "凸輪軸平均轉速", "rpm", 300), _f("hours", "需求壽命", "h", 20000),
        ],
    },
    "axis_motor": {
        "label": "轉台／傾斜軸馬達選型", "group": GROUP_ROTARY, "standard": "慣量比、加減速與實效扭矩",
        "fields": [
            _f("axis", "軸型式", kind="select", default="c", options=_opts(AXIS_TYPES)),
            _f("body_mass", "轉盤（搖籃、擺頭）質量", "kg", 60, help="可從料號重量或組立 BOM 總重帶入"),
            _f("body_d", "轉盤直徑（圓盤近似）", "mm", 320, required=False, help="沒填直接慣量時用圓盤估算"),
            _f("body_j", "轉盤慣量（直接填）", "kg·m²", None, required=False, help="有 3D 模型的慣量時直接填，優先使用"),
            _f("body_e", "轉盤重心偏離軸心", "mm", 0, required=False, show={"axis": ["tilt", "head"]}),
            _f("work_shape", "工件與治具形狀", kind="select", default="disc",
               options=_opts({"disc": "圓盤（繞中心軸）", "block": "方塊", "direct": "直接填慣量"})),
            _f("work_mass", "工件與治具質量", "kg", 100),
            _f("work_d", "工件直徑", "mm", 300, required=False, show={"work_shape": ["disc"]}),
            _f("work_a", "工件邊長 a", "mm", None, required=False, show={"work_shape": ["block"]}),
            _f("work_b", "工件邊長 b", "mm", None, required=False, show={"work_shape": ["block"]}),
            _f("work_j", "工件慣量（直接填）", "kg·m²", None, required=False, show={"work_shape": ["direct"]}),
            _f("work_e", "工件重心偏離軸心", "mm", 0, required=False, help="平行軸定理加 m·e²；傾斜軸、搖擺頭另算重力扭矩"),
            _f("ratio", "凸輪減速比", "", 72, help="可從滾齒凸輪紀錄帶入"), _f("ratio2", "前段減速比（皮帶、齒輪）", "", 1),
            _f("eff", "傳動效率", "", 0.85), _f("friction_t", "摩擦扭矩（轉盤側）", "N·m", 0, required=False),
            _f("angle", "分度角", "°", 90), _f("move_time", "分度時間", "s", 0.8), _f("acc_time", "加減速時間", "s", 0.2),
            _f("dwell", "停止（加工）時間", "s", 2.0), _f("cut_t", "加工時切削扭矩（轉盤側）", "N·m", 0, required=False),
            _f("clamped", "加工時夾緊", kind="select", default="yes", options=_opts({"yes": "夾緊（馬達不需保持）", "no": "不夾緊（馬達保持）"})),
            _f("rated_t", "馬達額定扭矩", "N·m", 1.3), _f("max_t", "馬達最大扭矩", "N·m", 3.8),
            _f("motor_j", "馬達轉子慣量", "kg·cm²", 0.67), _f("rated_rpm", "馬達額定轉速", "rpm", 3000),
            _f("max_rpm", "馬達最高轉速", "rpm", 5000),
        ],
    },
    "main_bearing": {
        "label": "主軸承（交叉滾子）", "group": GROUP_ROTARY, "standard": "交叉滾子軸承型錄寫法（以型錄為準）",
        "fields": [
            _f("axis", "軸型式", kind="select", default="c", options=_opts({"c": "C 軸（軸承水平放置）", "tilt": "傾斜軸／搖擺頭（軸承垂直放置）"})),
            _f("mode", "負荷輸入", kind="select", default="mass", options=_opts({"mass": "由質量與切削力計算", "direct": "直接填 Fa、Fr、M"})),
            _f("work_mass", "工件與治具質量", "kg", 100, show={"mode": ["mass"]}),
            _f("table_mass", "軸承上方轉動件質量", "kg", 40, show={"mode": ["mass"]}, help="可從料號重量或組立 BOM 總重帶入"),
            _f("work_e", "工件重心偏心", "mm", 50, required=False, show={"mode": ["mass"]}, help="C 軸：重心離旋轉軸的距離"),
            _f("work_h", "工件重心離軸承中心面距離", "mm", 150, required=False, show={"mode": ["mass"]},
               help="傾斜軸：重心沿軸向離軸承的懸臂距離"),
            _f("cut_axial", "軸向切削力", "N", 2000, required=False, show={"mode": ["mass"]}),
            _f("cut_radial", "徑向切削力", "N", 3000, required=False, show={"mode": ["mass"]}),
            _f("cut_h", "徑向切削力作用高度", "mm", 200, required=False, show={"mode": ["mass"]}),
            _f("fa", "軸向負荷 Fa", "N", None, required=False, show={"mode": ["direct"]}),
            _f("fr", "徑向負荷 Fr", "N", None, required=False, show={"mode": ["direct"]}),
            _f("moment", "傾覆力矩 M", "N·m", None, required=False, show={"mode": ["direct"]}),
            _f("dp", "滾子節圓直徑 dp", "mm", 148), _f("c", "動額定負荷 C", "kN", 41.7), _f("c0", "靜額定負荷 C0", "kN", 77.2),
            _f("rpm", "平均轉速", "rpm", 10), _f("fw", "負荷係數 fw", "", 1.2, help="平穩 1.0～1.2、一般 1.2～1.5、衝擊 1.5～3"),
            _f("hours", "需求壽命", "h", 20000),
        ],
    },
    "clamp": {
        "label": "夾緊扭矩", "group": GROUP_ROTARY, "standard": "摩擦夾緊 T = μ·F·R·z",
        "fields": [
            _f("type", "夾緊方式", kind="select", default="hydraulic",
               options=_opts({"hydraulic": "油壓夾緊", "pneumatic": "氣壓夾緊", "spring": "彈簧夾緊（油壓釋放）"})),
            _f("pressure", "使用壓力", "MPa", 3.5, show={"type": ["hydraulic", "pneumatic"]}),
            _f("piston_od", "活塞外徑", "mm", 260, required=False, show={"type": ["hydraulic", "pneumatic"]}),
            _f("piston_id", "活塞內徑", "mm", 200, required=False, show={"type": ["hydraulic", "pneumatic"]}),
            _f("area", "受壓面積（直接填）", "mm²", None, required=False, show={"type": ["hydraulic", "pneumatic"]}),
            _f("spring_force", "彈簧夾緊力", "N", None, required=False, show={"type": ["spring"]}),
            _f("faces", "摩擦面數", "面", 2), _f("mu", "摩擦係數", "", 0.15),
            _f("ring_od", "摩擦環外徑", "mm", 300), _f("ring_id", "摩擦環內徑", "mm", 220),
            _f("required", "需求扭矩（轉盤側）", "N·m", 500, help="切削扭矩加傾斜軸重力扭矩；可從馬達選型紀錄帶入"),
            _f("rated", "型錄額定夾緊扭矩", "N·m", None, required=False),
        ],
    },
}

GROUP_FIT = "配合與公差"


def _codes(letters, grades) -> list[dict]:
    out = []
    for g in grades:
        for le in letters:
            if le in ("j", "J") and g not in ((5, 6, 7) if le == "j" else (6, 7, 8)):
                continue
            out.append({"value": f"{le}{g}", "label": f"{le}{g}"})
    return out


HOLE_OPTS = _codes(fits.HOLE_LETTERS, range(5, 13))
SHAFT_OPTS = _codes(fits.SHAFT_LETTERS, range(4, 13))
BEARING_TYPES = {"deep_groove": "深溝滾珠軸承", "angular": "角接觸滾珠軸承", "tapered": "圓錐滾子軸承", "cylindrical": "圓柱滾子軸承",
                 "crossed": "交叉滾子軸承"}
BEARING_GROUP = {"deep_groove": "ball", "angular": "ball", "tapered": "roller", "cylindrical": "roller", "crossed": "crossed"}
LOADS = {"auto": "依 P／Cr 判斷", "light": "輕負荷（P ≤ 0.06 Cr）", "normal": "一般負荷（0.06～0.12 Cr）", "heavy": "重負荷（P > 0.12 Cr）"}

FIT_TOOLS = {
    "fit": {
        "label": "配合查表", "group": GROUP_FIT, "standard": "ISO 286／JIS B 0401",
        "fields": [
            _f("size", "公稱尺寸", "mm", 50, help="1～500 mm"),
            _f("hole", "孔公差", kind="select", default="H7", options=HOLE_OPTS),
            _f("shaft", "軸公差", kind="select", default="k6", options=SHAFT_OPTS),
            _f("req_min", "要求最小間隙", "μm", None, required=False, help="選填；負值代表干涉，例如滑動配合要 10 μm 以上"),
            _f("req_max", "要求最大間隙", "μm", None, required=False, help="選填；負值代表干涉"),
        ],
    },
    "press_fit": {
        "label": "干涉配合強度", "group": GROUP_FIT, "standard": "Lamé 厚壁圓筒（配合依 JIS B 0401／ISO 286）",
        "fields": [
            _f("assembly", "組裝方式", kind="select", default="shrink", options=_opts({"shrink": "熱裝", "press": "壓入"})),
            _f("mode", "干涉量", kind="select", default="grade", options=_opts({"grade": "依孔軸公差", "direct": "直接填干涉量"})),
            _f("d", "配合直徑", "mm", 100),
            _f("hole", "孔公差", kind="select", default="H7", options=HOLE_OPTS, show={"mode": ["grade"]}),
            _f("shaft", "軸公差", kind="select", default="r6", options=SHAFT_OPTS, show={"mode": ["grade"]}),
            _f("i_min", "最小干涉量", "μm", 20, show={"mode": ["direct"]}),
            _f("i_max", "最大干涉量", "μm", 60, show={"mode": ["direct"]}),
            _f("shaft_id", "軸內徑（實心填 0）", "mm", 0, required=False),
            _f("hub_od", "輪轂外徑", "mm", 160), _f("length", "配合長度", "mm", 50),
            _f("shaft_material", "軸材料", kind="material", required=False, help="選材料主檔帶入楊氏係數與降伏強度"),
            _f("shaft_elastic_modulus", "軸楊氏係數", "GPa", 206), _f("shaft_yield_strength", "軸降伏強度", "MPa", 345),
            _f("hub_material", "輪轂材料", kind="material", required=False),
            _f("hub_elastic_modulus", "輪轂楊氏係數", "GPa", 206), _f("hub_yield_strength", "輪轂降伏強度", "MPa", 345),
            _f("nu", "蒲松比", "", 0.3),
            _f("mu", "摩擦係數", "", 0.14, help="鋼對鋼：壓入約 0.1、熱裝約 0.14（乾燥脫脂）"),
            _f("rz_shaft", "軸面粗糙度 Rz", "μm", 3.2), _f("rz_hub", "孔面粗糙度 Rz", "μm", 6.3),
            _f("torque", "需傳遞扭矩", "N·m", 800), _f("axial", "需傳遞軸向力", "N", 0, required=False),
            _f("alpha", "輪轂線膨脹係數", "×10⁻⁶/°C", 11.5, show={"assembly": ["shrink"]}),
            _f("assy_clear", "熱裝組裝間隙", "mm", None, required=False, show={"assembly": ["shrink"]}, help="空白時取 0.001 × 直徑"),
            _f("room", "室溫", "°C", 20, show={"assembly": ["shrink"]}),
        ],
    },
    "bearing_fit": {
        "label": "軸承配合建議", "group": GROUP_FIT, "standard": "JIS B 1566、軸承 0 級公差 JIS B 1514（以型錄為準）",
        "fields": [
            _f("type", "軸承種類", kind="select", default="deep_groove", options=_opts(BEARING_TYPES)),
            _f("bore_d", "軸承內徑 d", "mm", 50), _f("outer_d", "軸承外徑 D", "mm", 90),
            _f("rotate", "旋轉的圈", kind="select", default="inner",
               options=_opts({"inner": "內圈旋轉（負荷方向固定）", "outer": "外圈旋轉（或負荷隨軸旋轉）"})),
            _f("load", "負荷大小", kind="select", default="normal", options=_opts(LOADS)),
            _f("p", "等價負荷 P", "N", None, required=False, show={"load": ["auto"]}),
            _f("cr", "動額定負荷 Cr", "kN", None, required=False, show={"load": ["auto"]}),
            _f("hollow", "空心軸", kind="select", default="no", options=_opts({"no": "實心軸", "yes": "空心軸（薄壁）"})),
            _f("housing", "殼體材質", kind="select", default="steel", options=_opts({"steel": "鋼、鑄鐵", "light": "鋁合金等輕合金"})),
            _f("shaft_code", "自訂軸公差", kind="select", default=None, required=False, options=SHAFT_OPTS, help="空白用建議值"),
            _f("housing_code", "自訂殼孔公差", kind="select", default=None, required=False, options=HOLE_OPTS, help="空白用建議值"),
        ],
    },
}

TOOLS = {**ROTARY_TOOLS, **cam_tools.CAM_TOOLS, **stiffness_tools.STIFF_TOOLS, **spindle_tools.SPINDLE_TOOLS,
         **thermal_tools.THERMAL_TOOLS, **fluid_tools.FLUID_TOOLS, **drive_tools.DRIVE_TOOLS, **FIT_TOOLS, **TOOLS}


def tools_out(db: Session) -> dict:
    cfg = get_config(db)
    return {
        "tools": [{"key": k, **v} for k, v in TOOLS.items()],
        "settings": cfg, "setting_labels": SETTING_LABELS,
        "keys": [{"lo": lo, "hi": hi, "b": b, "h": h, "t1": t1} for lo, hi, b, h, t1 in T.KEYS],
        "seal_sizes": T.SEAL_SIZES,
    }


# ---------------------------------------------------------------- 設定


def get_config(db: Session) -> dict:
    row = db.get(SystemSetting, KEY)
    saved = dict(row.value) if row else {}
    return {tool: {k: float((saved.get(tool) or {}).get(k, v)) for k, v in vals.items()} for tool, vals in DEFAULTS.items()}


def save_config(db: Session, user: User, value: dict) -> dict:
    if user.role != Role.admin:
        fail(403, "只有管理員可以修改機構計算設定")
    cur = get_config(db)
    for tool, vals in (value or {}).items():
        if tool not in DEFAULTS:
            fail(422, f"不認得的工具 {tool}")
        for k, v in (vals or {}).items():
            if k not in DEFAULTS[tool]:
                fail(422, f"不認得的設定 {k}")
            try:
                x = float(v)
            except (TypeError, ValueError):
                fail(422, f"{SETTING_LABELS[tool][k]}要填數字")
            if not math.isfinite(x) or x <= 0:
                fail(422, f"{SETTING_LABELS[tool][k]}要大於 0")
            cur[tool][k] = x
    o = cur["oring"]
    for a, b in (("dyn_min", "dyn_max"), ("static_min", "static_max"), ("face_min", "face_max")):
        if o[a] >= o[b]:
            fail(422, f"{SETTING_LABELS['oring'][a]}要小於上限")
    row = db.get(SystemSetting, KEY)
    if row is None:
        row = SystemSetting(key=KEY, value={})
        db.add(row)
    row.value = cur
    row.updated_by_id = user.id
    db.flush()
    audit.log(db, user, "mech_calc_settings", "system_setting", None)
    return get_config(db)


# ---------------------------------------------------------------- 計算


class _Ctx:
    """收集中間值與判定項目。"""

    def __init__(self):
        self.outputs: list[dict] = []
        self.checks: list[dict] = []
        self.notes: list[str] = []
        self.extra: dict = {}

    def out(self, key, label, value, unit="", formula="", digits=3):
        v = None if value is None else round(float(value), digits)
        self.outputs.append({"key": key, "label": label, "value": v, "unit": unit, "formula": formula})
        return value

    def check(self, name, value, criterion, limit, unit="", note=""):
        v = round(float(value), 4)
        lim = round(float(limit), 4)
        ok = v >= lim if criterion == ">=" else v <= lim
        self.checks.append({"name": name, "value": v, "unit": unit, "criterion": criterion, "limit": lim, "ok": ok, "note": note})
        return ok


def _num(inputs: dict, key: str, label: str, *, required=True, positive=True, allow_zero=False) -> float | None:
    v = inputs.get(key)
    if v is None or v == "":
        if required:
            fail(422, f"請填{label}")
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        fail(422, f"{label}要填數字")
    if not math.isfinite(x):
        fail(422, f"{label}要填數字")
    if positive and (x < 0 or (x == 0 and not allow_zero)):
        fail(422, f"{label}要大於 0" if not allow_zero else f"{label}不能是負數")
    return x


def _choice(inputs: dict, key: str, label: str, options) -> str:
    v = str(inputs.get(key) if inputs.get(key) is not None else "")
    if v not in options:
        fail(422, f"{label}不正確")
    return v


def _bolt(x: dict, cfg: dict, c: _Ctx) -> dict:
    method = x.get("method") or "vdi"  # 沒有 method 的舊紀錄維持 VDI 2230 算法
    if method not in ("jis", "vdi"):
        fail(422, "計算方法要是 JIS B 1083 或 VDI 2230")
    size = T.norm_size(str(x.get("size") or ""))
    if size not in T.ALL_THREADS:
        fail(422, "螺紋不正確")
    grade = _choice(x, "grade", "強度等級", T.GRADES)
    n = _num(x, "count", "支數")
    if not float(n).is_integer():
        fail(422, "支數要是整數")
    if method == "jis":
        kk, ratio = _num(x, "k", "扭力係數 K"), _num(x, "ratio", "鎖緊力比例")
        if not 0.08 <= kk <= 0.4:
            fail(422, "扭力係數 K 要在 0.08～0.4 之間")
        if ratio >= 1:
            fail(422, "鎖緊力比例要在 0～1 之間")
    else:
        mu_g, mu_k = _num(x, "mu_g", "螺紋摩擦係數"), _num(x, "mu_k", "承面摩擦係數")
        nu = _num(x, "nu", "鎖緊利用率")
        if nu > 1:
            fail(422, "鎖緊利用率要在 0～1 之間")
    fa = _num(x, "fa", "軸向外力", allow_zero=True)
    fq = _num(x, "fq", "剪力", allow_zero=True)
    mu_t = _num(x, "mu_t", "接合面摩擦係數")
    phi = _num(x, "phi", "負荷係數")
    if phi >= 1:
        fail(422, "負荷係數要小於 1")
    p, d2, d3, a_s, s, dh = T.ALL_THREADS[size]
    rp = T.grade_yield(grade, size)
    if rp is None:
        fail(422, f"{grade} 只規定到 M{T.STAINLESS_MAX_D}，{size} 請依廠商資料")
    d0 = math.sqrt(4 * a_s / math.pi)
    dkm = (s + dh) / 2
    if method == "jis":
        d = T.nominal_d(size)
        fm = c.out("fm", "標準鎖緊力 F_f", ratio * rp * a_s, "N", f"JIS B 1083：{ratio:g}·σy·As", 0)
        c.out("rp", "降伏強度 σy", rp, "MPa", f"強度等級 {grade}")
        c.out("ma", "鎖緊扭矩 T_f", kk * d * fm / 1000, "N·m", f"K·d·F_f，K = {kk:g}", 2)
        # 由 K 反推等效摩擦係數（螺紋與承面相同），用來估算鎖緊時的扭轉應力
        mu_g = mu_k = max((kk * d - 0.16 * p) / (0.58 * d2 + dkm / 2), 0.0)
        c.out("mu_eq", "等效摩擦係數 μ", mu_g, "", "(K·d − 0.16·P) ÷ (0.58·d2 + Dkm/2)", 3)
    else:
        k = 1.5 * d2 / d0 * (p / (math.pi * d2) + 1.155 * mu_g)
        fm = c.out("fm", "鎖緊力 F_M", nu * rp * a_s / math.sqrt(1 + 3 * k * k), "N",
                   "ν·Rp0.2·As ÷ √(1 + 3[1.5·d2/d0·(P/(π·d2) + 1.155·μG)]²)", 0)
        c.out("rp", "降伏強度 Rp0.2", rp, "MPa", f"強度等級 {grade}")
        c.out("ma", "鎖緊扭矩 M_A", fm * (0.16 * p + 0.58 * mu_g * d2 + mu_k * dkm / 2) / 1000, "N·m",
              f"F_M·(0.16·P + 0.58·μG·d2 + μK·Dkm/2)，Dkm = ({s} + {dh})/2", 2)
    fa1 = fa / n
    fs = c.out("fs_max", "工作時最大螺栓力", fm + phi * fa1, "N", "F_M + Φ·FA/n", 0)
    tau = fm * d2 / 2 * (p / (math.pi * d2) + 1.155 * mu_g) / (math.pi * d0**3 / 16)
    sigma = c.out("sigma_red", "工作時等效應力", math.sqrt((fs / a_s) ** 2 + 3 * (0.5 * tau) ** 2), "MPa",
                  "√((F_S/As)² + 3(0.5·τ)²)，鎖緊扭轉應力保留 50%", 1)
    c.check("降伏安全係數", rp / sigma, ">=", cfg["yield_sf"])
    fkr = c.out("fkr", "殘留夾緊力（每支）", fm - (1 - phi) * fa1, "N", "F_M − (1 − Φ)·FA/n", 0)
    if fa > 0:
        c.check("殘留夾緊力（每支）", fkr, ">=", 0, "N", "小於 0 表示接合面分離")
    if fq > 0:
        c.check("防滑安全係數", max(fkr, 0) * mu_t * n / fq, ">=", cfg["slip_sf"], "", "殘留夾緊力 × μT × 支數 ÷ 剪力")
    c.extra["thread"] = {"pitch": p, "d2": d2, "As": a_s, "dkm": dkm}
    base = {"size": size, "grade": grade, "count": n, "fa": fa, "fq": fq, "mu_t": mu_t, "phi": phi}
    if method == "jis":
        return {"method": "jis", **base, "k": kk, "ratio": ratio}
    return {**({"method": "vdi"} if x.get("method") else {}), **base, "mu_g": mu_g, "mu_k": mu_k, "nu": nu}


def _bearing(x: dict, cfg: dict, c: _Ctx) -> dict:
    typ = _choice(x, "type", "型式", ("ball", "roller"))
    cap = _num(x, "c", "動額定負荷")
    rpm = _num(x, "rpm", "轉速")
    rel = _choice(x, "reliability", "可靠度", T.RELIABILITY)
    hours = _num(x, "hours", "需求壽命")
    pd = _num(x, "p", "等價負荷", required=False)
    fr = _num(x, "fr", "徑向負荷", required=pd is None, allow_zero=True) or 0.0
    fa = _num(x, "fa", "軸向負荷", required=False, allow_zero=True) or 0.0
    xx = _num(x, "x", "徑向係數", required=pd is None, allow_zero=True) or 0.0
    yy = _num(x, "y", "軸向係數", required=False, allow_zero=True) or 0.0
    if pd is not None:
        p = c.out("p", "等價負荷 P", pd, "N", "直接填寫", 1)
    else:
        p = c.out("p", "等價負荷 P", xx * fr + yy * fa, "N", "X·Fr + Y·Fa", 1)
    if p <= 0:
        fail(422, "等價負荷要大於 0")
    exp = 3 if typ == "ball" else 10 / 3
    c.out("cp", "C ÷ P", cap * 1000 / p, "", "", 2)
    l10 = c.out("l10", "基本額定壽命 L10", (cap * 1000 / p) ** exp, "百萬轉", f"(C/P)^{'3' if typ == 'ball' else '10/3'}", 2)
    l10h = c.out("l10h", "L10h", l10 * 1e6 / (60 * rpm), "h", "10⁶·L10 ÷ (60·n)", 0)
    a1 = T.RELIABILITY[rel]
    lnm = c.out("lnm", f"修正壽命 L{100 - int(rel)}h" if rel != "90" else "修正壽命 L10h", a1 * l10h, "h", f"a1 = {a1}", 0)
    c.check("額定壽命", lnm, ">=", hours, "h")
    return {"type": typ, "c": cap, "fr": fr, "fa": fa, "x": xx, "y": yy, "p": pd, "rpm": rpm, "reliability": rel, "hours": hours}


def _strength(x: dict, keys) -> dict:
    out = {}
    labels = {"yield_strength": "降伏強度", "tensile_strength": "抗拉強度", "elastic_modulus": "楊氏係數", "shear_modulus": "剛性係數"}
    for k in keys:
        out[k] = _num(x, k, labels[k])
    return out


def _shaft(x: dict, cfg: dict, c: _Ctx) -> dict:
    d = _num(x, "d", "軸徑")
    span = _num(x, "span", "支點跨距")
    load = _num(x, "load", "中央集中負荷", required=False, allow_zero=True)
    moment = _num(x, "moment", "彎矩", required=False, allow_zero=True)
    torque = _num(x, "torque", "扭矩", required=False, allow_zero=True)
    power = _num(x, "power", "功率", required=False, allow_zero=True)
    rpm = _num(x, "rpm", "轉速", required=False)
    kt = _num(x, "kt", "應力集中係數")
    st = _strength(x, ("yield_strength", "tensile_strength", "elastic_modulus"))
    if load is None and moment is None:
        fail(422, "請填中央集中負荷或彎矩")
    if torque is None and power is not None:
        if not rpm:
            fail(422, "用功率換算扭矩時請填轉速")
        torque = c.out("torque", "扭矩 T", 9549 * power / rpm, "N·m", "9549·P ÷ n", 2)
    torque = torque or 0.0
    if moment is None:
        moment = c.out("moment", "彎矩 M", load * span / 4 / 1000, "N·m", "F·L ÷ 4", 2)
    m, t = moment * 1000, torque * 1000
    sb = c.out("sigma_b", "彎曲應力 σb", 32 * m / (math.pi * d**3), "MPa", "32·M ÷ (π·d³)", 1)
    tau = c.out("tau", "扭轉剪應力 τ", 16 * t / (math.pi * d**3), "MPa", "16·T ÷ (π·d³)", 1)
    sv = c.out("sigma_v", "等效應力 σv", math.sqrt(sb**2 + 3 * tau**2), "MPa", "√(σb² + 3τ²)（von Mises）", 1)
    if sv <= 0:
        fail(422, "彎矩與扭矩都是 0，沒有可以計算的應力")
    c.check("靜強度安全係數", st["yield_strength"] / sv, ">=", cfg["static_sf"], "", "降伏強度 ÷ σv")
    sw = c.out("sigma_w", "彎曲疲勞限 σw", 0.5 * st["tensile_strength"], "MPa", "0.5·σB（簡化）", 1)
    inv = kt * sb / sw + math.sqrt(3) * tau / st["tensile_strength"]
    if inv > 0:
        c.check("疲勞安全係數", 1 / inv, ">=", cfg["fatigue_sf"], "", "Goodman：1/S = Kt·σb/σw + √3·τ/σB")
    if load:
        i = math.pi * d**4 / 64
        delta = c.out("delta", "中央撓度 δ", load * span**3 / (48 * st["elastic_modulus"] * 1000 * i), "mm", "F·L³ ÷ (48·E·I)", 4)
        if delta > 0:
            c.check("跨距 ÷ 撓度", span / delta, ">=", cfg["deflection_ratio"], "", f"撓度上限 L/{cfg['deflection_ratio']:g}")
    dmin = (32 * cfg["static_sf"] * math.sqrt(m**2 + 0.75 * t**2) / (math.pi * st["yield_strength"])) ** (1 / 3)
    c.out("d_min", "靜強度所需最小直徑", dmin, "mm", f"依安全係數 {cfg['static_sf']:g} 反算", 2)
    return {"d": d, "span": span, "load": load, "moment": x.get("moment") if x.get("moment") not in ("", None) else None,
            "torque": x.get("torque") if x.get("torque") not in ("", None) else None, "power": power, "rpm": rpm, "kt": kt,
            "material": x.get("material") or "", **st}


def _key(x: dict, cfg: dict, c: _Ctx) -> dict:
    d = _num(x, "d", "軸徑")
    length = _num(x, "length", "鍵長")
    torque = _num(x, "torque", "扭矩")
    end = _choice(x, "end", "鍵端形狀", ("flat", "round"))
    hub = _choice(x, "hub", "轂材質", ("steel", "cast"))
    ky = _num(x, "key_yield", "鍵材降伏強度")
    k = T.key_for(d)
    if not k:
        fail(422, "軸徑要在 6～130 mm 之間（JIS B 1301 平行鍵）")
    b, h, t1 = k
    c.out("bh", "鍵尺寸 b × h", None, "", f"{b} × {h}，軸槽深 t1 = {t1}")
    c.extra["key"] = {"b": b, "h": h, "t1": t1}
    leff = length - b if end == "round" else length
    if leff <= 0:
        fail(422, "圓頭鍵的長度要大於鍵寬")
    c.out("l_eff", "有效長度", leff, "mm", "l − b" if end == "round" else "l", 1)
    f = c.out("force", "圓周力 F", 2 * torque * 1000 / d, "N", "2·T ÷ d", 0)
    tau = c.out("tau", "鍵剪應力 τ", f / (b * leff), "MPa", "F ÷ (b·l)", 1)
    p = c.out("p", "轂側面壓 p", f / ((h - t1) * leff), "MPa", "F ÷ ((h − t1)·l)", 1)
    p_allow = cfg["p_steel"] if hub == "steel" else cfg["p_cast"]
    c.check("側面壓", p, "<=", p_allow, "MPa")
    c.check("鍵剪應力", tau, "<=", 0.5 * ky / cfg["shear_sf"], "MPa", f"0.5·σy ÷ {cfg['shear_sf']:g}")
    lmin = f / ((h - t1) * p_allow) + (b if end == "round" else 0)
    c.out("l_min", "建議最短鍵長", lmin, "mm", "依容許面壓反算", 1)
    if length > 1.5 * d:
        c.notes.append("鍵長超過 1.5 倍軸徑時負荷分布不均，建議改用兩支鍵或栓槽軸")
    return {"d": d, "length": length, "torque": torque, "end": end, "hub": hub, "key_yield": ky}


def _spring(x: dict, cfg: dict, c: _Ctx) -> dict:
    d = _num(x, "wire", "線徑")
    dm = _num(x, "mean_d", "平均徑")
    n = _num(x, "turns", "有效圈數")
    l0 = _num(x, "free_length", "自由長")
    f1 = _num(x, "f1", "負荷 F1", required=False, allow_zero=True)
    f2 = _num(x, "f2", "負荷 F2")
    st = _strength(x, ("tensile_strength", "shear_modulus"))
    if d >= dm:
        fail(422, "線徑要小於平均徑")
    hs = c.out("hs", "密著長 Hs", (n + 2) * d, "mm", "(n + 2)·d（兩端磨平密著）", 2)
    if l0 <= hs:
        fail(422, "自由長要大於密著長")
    g = st["shear_modulus"] * 1000
    k = c.out("k", "彈簧常數 k", g * d**4 / (8 * dm**3 * n), "N/mm", "G·d⁴ ÷ (8·D³·n)", 3)
    ci = c.out("c", "彈簧指數 c", dm / d, "", "D ÷ d", 2)
    kw = c.out("kw", "Wahl 修正係數 K", (4 * ci - 1) / (4 * ci - 4) + 0.615 / ci, "", "(4c − 1)/(4c − 4) + 0.615/c", 3)

    def tau(f):
        return kw * 8 * f * dm / (math.pi * d**3)

    if f1 is not None:
        c.out("l1", "安裝長 L1", l0 - f1 / k, "mm", "L0 − F1/k", 2)
        c.out("tau1", "安裝時剪應力 τ1", tau(f1), "MPa", "K·8·F·D ÷ (π·d³)", 1)
    l2 = c.out("l2", "最大負荷長 L2", l0 - f2 / k, "mm", "L0 − F2/k", 2)
    t2 = c.out("tau2", "最大剪應力 τ2", tau(f2), "MPa", "K·8·F2·D ÷ (π·d³)", 1)
    c.out("tau_s", "密著時剪應力", tau(k * (l0 - hs)), "MPa", "壓到密著長時", 1)
    c.check("最大剪應力", t2, "<=", cfg["tau_ratio"] * st["tensile_strength"], "MPa", f"{cfg['tau_ratio']:g} × 抗拉強度")
    c.check("彈簧指數下限", ci, ">=", 4)
    c.check("彈簧指數上限", ci, "<=", 12)
    if l2 <= hs:
        c.notes.append("最大負荷時已壓到密著")
    c.check("撓度使用率", (l0 - l2) / (l0 - hs), "<=", cfg["deflection_use"], "", "最大撓度 ÷ (L0 − Hs)")
    c.check("自由長 ÷ 平均徑", l0 / dm, "<=", cfg["slenderness"], "", "超過時有挫曲風險，需加導桿或導套")
    return {"wire": d, "mean_d": dm, "turns": n, "free_length": l0, "f1": f1, "f2": f2, "material": x.get("material") or "", **st}


ORING_USAGE = ("piston", "rod", "static_piston", "static_rod", "face")


def oring_suggest(size: str, usage: str, backups: int) -> dict:
    """依 O 型環稱呼帶入常用溝尺寸：活塞型溝底徑＝稱呼尺寸，缸徑＝稱呼 + (D − d)；桿型相反。"""
    if size not in T.ORINGS:
        fail(422, "請先選 O 型環規格")
    d1, d2 = T.ORINGS[size]
    diff, widths = T.GROOVES[d2]
    n = T.oring_nominal(size)
    w = widths[min(max(backups, 0), 2)]
    if usage == "face":
        return {"d1": d1, "d2": d2, "depth": round(d2 * 0.75, 2), "width": round(max(w, d2 * 1.4), 1), "mate_dia": None, "groove_dia": None}
    if usage in ("piston", "static_piston"):
        return {"d1": d1, "d2": d2, "groove_dia": n, "mate_dia": n + diff, "width": w, "depth": None}
    return {"d1": d1, "d2": d2, "mate_dia": n, "groove_dia": n + diff, "width": w, "depth": None}


def _oring(x: dict, cfg: dict, c: _Ctx) -> dict:
    size = str(x.get("size") or "custom")
    usage = _choice(x, "usage", "用途", ORING_USAGE)
    hard = _choice(x, "hardness", "硬度", ("70", "90"))
    backups = int(_choice(x, "backups", "背環數量", ("0", "1", "2")))
    if size != "custom":
        if size not in T.ORINGS:
            fail(422, "O 型環規格不正確")
        d1, d2 = T.ORINGS[size]
        if size.startswith("G") and usage in ("piston", "rod"):
            fail(422, "G 系列只用於固定，往復運動請選 P 系列")
    else:
        d1, d2 = _num(x, "d1", "O 型環內徑"), _num(x, "d2", "O 型環線徑")
    width = _num(x, "width", "溝寬")
    pressure = _num(x, "pressure", "使用壓力", allow_zero=True)
    gap = _num(x, "gap", "直徑間隙", required=False, allow_zero=True)
    dynamic = usage in ("piston", "rod")
    mate = groove = depth = None
    stretch = 0.0
    if usage == "face":
        depth = h = _num(x, "depth", "溝深")
    else:
        mate, groove = _num(x, "mate_dia", "配合面直徑"), _num(x, "groove_dia", "溝底徑")
        if usage in ("piston", "static_piston"):
            if groove >= mate:
                fail(422, "活塞型的溝底徑要小於缸徑")
            stretch = groove / d1 - 1
        else:
            if groove <= mate:
                fail(422, "桿型的溝底徑要大於軸徑")
            stretch = mate / d1 - 1
        h = c.out("depth", "溝深 H", abs(mate - groove) / 2, "mm", "|配合面直徑 − 溝底徑| ÷ 2", 3)
        c.out("stretch", "安裝伸長率", stretch * 100, "%", "溝底徑 ÷ d1 − 1" if usage in ("piston", "static_piston") else "軸徑 ÷ d1 − 1", 2)
    d2e = d2 / math.sqrt(1 + stretch) if stretch > 0 else d2
    c.out("d2e", "安裝後線徑", d2e, "mm", "d2 ÷ √(1 + 伸長率)（體積不變）", 3)
    sq = c.out("squeeze", "壓縮率", (d2e - h) / d2e * 100, "%", "(線徑 − H) ÷ 線徑", 2)
    fill = c.out("fill", "溝充填率", math.pi * d2e**2 / 4 / (h * width) * 100, "%", "O 型環斷面積 ÷ (H·b)", 2)
    lo, hi = ((cfg["dyn_min"], cfg["dyn_max"]) if dynamic else (cfg["face_min"], cfg["face_max"]) if usage == "face"
              else (cfg["static_min"], cfg["static_max"]))
    c.check("壓縮率下限", sq, ">=", lo, "%")
    c.check("壓縮率上限", sq, "<=", hi, "%")
    c.check("溝充填率", fill, "<=", cfg["fill_max"], "%")
    if usage != "face":
        c.check("安裝伸長率", stretch * 100, "<=", cfg["stretch_max"], "%")
    need_bu = pressure > (cfg["bu_dynamic"] if dynamic else cfg["bu_static"])
    if need_bu:
        c.check("背環數量", backups, ">=", 1, "個", f"壓力超過 {cfg['bu_dynamic'] if dynamic else cfg['bu_static']:g} MPa 需加背環")
    if d2 in T.GROOVES and backups:
        c.check("溝寬（含背環）", width, ">=", T.GROOVES[d2][1][backups], "mm", "加背環時溝寬要加寬")
    if gap is not None and usage != "face":
        allow = T.extrusion_gap(pressure, hard) * (2 if backups else 1)
        c.out("gap_allow", "容許擠出間隙", allow, "mm", f"Hs{hard}、{pressure:g} MPa" + ("，加背環放寬 2 倍" if backups else ""), 3)
        c.check("直徑間隙", gap, "<=", allow, "mm", "超過時 O 型環會被擠入間隙咬傷")
    if usage != "face" and size != "custom":
        c.extra["suggest"] = oring_suggest(size, usage, backups)
    return {"size": size, "d1": d1, "d2": d2, "usage": usage, "hardness": hard, "mate_dia": mate, "groove_dia": groove, "depth": depth,
            "width": width, "pressure": pressure, "backups": str(backups), "gap": gap}


def _oil_seal(x: dict, cfg: dict, c: _Ctx) -> dict:
    d = _num(x, "d", "軸徑")
    bore = _num(x, "bore", "殼孔徑", required=False)
    width = _num(x, "width", "寬", required=False)
    rpm = _num(x, "rpm", "轉速")
    typ = _choice(x, "type", "型式", T.SEAL_TYPES)
    lip = _choice(x, "lip", "唇材質", T.SEAL_MATERIALS)
    temp = _num(x, "temp", "使用溫度", positive=False)
    pressure = _num(x, "pressure", "內壓", allow_zero=True)
    ra = _num(x, "ra", "軸表面粗糙度", required=False)
    hrc = _num(x, "hrc", "軸硬度", required=False)
    runout = _num(x, "runout", "軸偏擺", required=False, allow_zero=True)
    offset = _num(x, "offset", "殼孔偏心", required=False, allow_zero=True)
    if bore is not None and bore <= d:
        fail(422, "殼孔徑要大於軸徑")
    v = c.out("v", "周速 v", math.pi * d * rpm / 60000, "m/s", "π·d·n ÷ 60000", 2)
    c.out("pv", "PV 值", pressure * v, "MPa·m/s", "內壓 × 周速", 3)
    c.check("周速", v, "<=", cfg[f"v_{lip}"], "m/s", f"{lip} 容許周速")
    p_allow = T.lookup(T.PRESSURE_TYPE, v) if typ == "TCV" else cfg["plain_pressure"]
    c.check("內壓", pressure, "<=", p_allow, "MPa", "耐壓型依周速" if typ == "TCV" else "一般型油封；壓力較高請改耐壓型")
    _, tmin, tmax = T.SEAL_MATERIALS[lip]
    c.check("使用溫度下限", temp, ">=", tmin, "°C", f"{lip} 耐溫範圍")
    c.check("使用溫度上限", temp, "<=", tmax, "°C", f"{lip} 耐溫範圍")
    if ra is not None:
        c.check("軸粗糙度下限", ra, ">=", cfg["ra_min"], "μm", "太光滑唇口無法保持油膜")
        c.check("軸粗糙度上限", ra, "<=", cfg["ra_max"], "μm")
    if hrc is not None:
        c.check("軸硬度", hrc, ">=", 30 if v <= 4 else 40, "HRC", "周速超過 4 m/s 需 HRC 40 以上")
    if runout is not None:
        c.check("軸偏擺", runout, "<=", T.lookup(T.RUNOUT, rpm), "mm", f"{rpm:g} rpm 容許值（參考）")
    if offset is not None:
        c.check("殼孔偏心", offset, "<=", T.lookup(T.HOUSING_OFFSET, d), "mm", "參考值")
    c.out("chamfer", "建議軸端導角", T.lookup(T.CHAMFER, d), "mm", "徑向長度，角度 15～30°", 1)
    c.out("fits", "建議公差", None, "", "殼孔 H8、軸 h11")
    sizes = T.seal_sizes(d)
    c.extra["sizes"] = sizes
    if bore is not None and width is not None and sizes and not any(s["D"] == bore and s["b"] == width for s in sizes):
        c.notes.append(f"{d:g}×{bore:g}×{width:g} 不在常用尺寸表內，請確認廠商有供貨")
    if not sizes:
        c.notes.append("常用尺寸表沒有這個軸徑")
    return {"d": d, "bore": bore, "width": width, "rpm": rpm, "type": typ, "lip": lip, "temp": temp, "pressure": pressure, "ra": ra,
            "hrc": hrc, "runout": runout, "offset": offset}


G = 9.80665
E_STEEL = 206000.0  # MPa


def _cyl_r(od: float, id_: float) -> float:
    """均勻壓力下的摩擦有效半徑 2/3·(ro³ − ri³)/(ro² − ri²)（mm）。"""
    ro, ri = od / 2, id_ / 2
    return 2 / 3 * (ro**3 - ri**3) / (ro**2 - ri**2)


def _roller_cam(x: dict, cfg: dict, c: _Ctx) -> dict:
    z, n = _num(x, "z", "轉塔滾子數"), _num(x, "starts", "凸輪頭數")
    if not float(z).is_integer() or not float(n).is_integer():
        fail(422, "滾子數與凸輪頭數要是整數")
    rr = _num(x, "turret_r", "滾子節圓半徑")
    cam_d = _num(x, "cam_d", "凸輪節圓直徑")
    k = _num(x, "engaged", "同時受力滾子數")
    alpha = _num(x, "pressure_angle", "壓力角", allow_zero=True)
    if alpha >= 60:
        fail(422, "壓力角要小於 60°")
    pre = _num(x, "preload", "預壓力", required=False, allow_zero=True) or 0.0
    rd, rw = _num(x, "roller_d", "滾子外徑"), _num(x, "roller_w", "滾子有效寬度")
    cr, c0 = _num(x, "roller_c", "滾子動額定負荷"), _num(x, "roller_c0", "滾子靜額定負荷")
    cam_r = _num(x, "cam_r", "凸輪面曲率半徑", required=False, positive=False)
    t, tmax = _num(x, "torque", "常用輸出扭矩", allow_zero=True), _num(x, "torque_max", "最大輸出扭矩")
    rpm, hours = _num(x, "cam_rpm", "凸輪軸轉速"), _num(x, "hours", "需求壽命")
    if tmax < t:
        fail(422, "最大輸出扭矩要大於等於常用扭矩")
    ratio = c.out("ratio", "減速比 i", z / n, "", "轉塔滾子數 Z ÷ 凸輪頭數 n", 3)
    c.out("table_rpm", "轉盤轉速", rpm / ratio, "rpm", "凸輪轉速 ÷ i", 3)
    cos = math.cos(math.radians(alpha))
    ft = c.out("ft", "常用時每顆滾子切線力", t * 1000 / (rr * k), "N", "T ÷ (R·受力滾子數)", 0)
    fn = c.out("fn", "常用時滾子法向力", ft / cos + pre, "N", "Ft ÷ cos α + 預壓", 0)
    fn_max = c.out("fn_max", "最大時滾子法向力", tmax * 1000 / (rr * k) / cos + pre, "N", "T_max ÷ (R·受力滾子數) ÷ cos α + 預壓", 0)
    nr = c.out("roller_rpm", "滾子轉速", cam_d * rpm / rd, "rpm", "凸輪節圓直徑 × 凸輪轉速 ÷ 滾子外徑", 0)
    if fn > 0:
        life = c.out("life", "滾子壽命 L10h", (cr * 1000 / fn) ** (10 / 3) * 1e6 / (60 * nr), "h", "(C ÷ Fn)^(10/3) × 10⁶ ÷ (60·滾子轉速)", 0)
        c.check("滾子壽命", life, ">=", hours, "h")
    c.check("滾子靜安全係數", c0 * 1000 / fn_max, ">=", cfg["static_sf"], "", "C0 ÷ 最大法向力")
    inv = 2 / rd + (1 / cam_r if cam_r else 0)
    if inv <= 0:
        fail(422, "凸輪凹面曲率半徑要大於滾子半徑")
    rho = c.out("rho", "等效曲率半徑", 1 / inv, "mm", "1/ρ = 1/r滾子 + 1/r凸輪面", 3)
    sigma = c.out("sigma", "最大接觸應力", 0.418 * math.sqrt(fn_max * E_STEEL / (rw * rho)), "MPa", "0.418·√(Fn·E ÷ (L·ρ))，E = 206 GPa", 0)
    c.check("最大接觸應力", sigma, "<=", cfg["sigma_allow"], "MPa", "淬硬鋼容許值可在設定調整")
    if k < 2 and pre == 0:
        c.notes.append("只有 1 顆滾子受力且沒有預壓時會有背隙，分度精度不佳")
    return {"z": z, "starts": n, "turret_r": rr, "cam_d": cam_d, "engaged": k, "pressure_angle": alpha, "preload": pre, "roller_d": rd,
            "roller_w": rw, "roller_c": cr, "roller_c0": c0, "cam_r": cam_r, "torque": t, "torque_max": tmax, "cam_rpm": rpm, "hours": hours}


def _axis_motor(x: dict, cfg: dict, c: _Ctx) -> dict:
    axis = _choice(x, "axis", "軸型式", AXIS_TYPES)
    tilt = axis != "c"
    bm = _num(x, "body_mass", "轉盤質量", allow_zero=True)
    bd = _num(x, "body_d", "轉盤直徑", required=False)
    bj = _num(x, "body_j", "轉盤慣量", required=False)
    be = (_num(x, "body_e", "轉盤重心偏離", required=False, allow_zero=True) or 0.0) if tilt else 0.0
    shape = _choice(x, "work_shape", "工件形狀", ("disc", "block", "direct"))
    wm = _num(x, "work_mass", "工件質量", allow_zero=True)
    we = _num(x, "work_e", "工件重心偏離", required=False, allow_zero=True) or 0.0
    i1, i2 = _num(x, "ratio", "凸輪減速比"), _num(x, "ratio2", "前段減速比")
    eff = _num(x, "eff", "傳動效率")
    if eff > 1:
        fail(422, "傳動效率要在 0～1 之間")
    tf = _num(x, "friction_t", "摩擦扭矩", required=False, allow_zero=True) or 0.0
    ang, tm, ta = _num(x, "angle", "分度角"), _num(x, "move_time", "分度時間"), _num(x, "acc_time", "加減速時間")
    dwell = _num(x, "dwell", "停止時間", allow_zero=True)
    if 2 * ta > tm:
        fail(422, "加減速時間的兩倍不能超過分度時間")
    cut = _num(x, "cut_t", "切削扭矩", required=False, allow_zero=True) or 0.0
    clamped = _choice(x, "clamped", "加工時夾緊", ("yes", "no")) == "yes"
    rt, mt = _num(x, "rated_t", "馬達額定扭矩"), _num(x, "max_t", "馬達最大扭矩")
    jm = _num(x, "motor_j", "馬達轉子慣量") * 1e-4
    rrpm, mrpm = _num(x, "rated_rpm", "馬達額定轉速"), _num(x, "max_rpm", "馬達最高轉速")

    if bj is not None:
        jb = c.out("j_body", "轉盤慣量", bj, "kg·m²", "直接填寫", 5)
    else:
        if not bd:
            fail(422, "請填轉盤直徑或轉盤慣量")
        jb = c.out("j_body", "轉盤慣量", bm * (bd / 2000) ** 2 / 2, "kg·m²", "m·r² ÷ 2（圓盤）", 5)
    if be:
        jb += bm * (be / 1000) ** 2
    if shape == "disc":
        d = _num(x, "work_d", "工件直徑")
        jw0, f0 = wm * (d / 2000) ** 2 / 2, "m·r² ÷ 2（圓盤）"
    elif shape == "block":
        a, b = _num(x, "work_a", "工件邊長 a"), _num(x, "work_b", "工件邊長 b")
        jw0, f0 = wm * ((a / 1000) ** 2 + (b / 1000) ** 2) / 12, "m·(a² + b²) ÷ 12（方塊）"
    else:
        jw0, f0 = _num(x, "work_j", "工件慣量"), "直接填寫"
    jw = c.out("j_work", "工件與治具慣量", jw0 + wm * (we / 1000) ** 2, "kg·m²", f0 + (" + m·e²" if we else ""), 5)
    jl = c.out("j_table", "轉盤側總慣量", jb + jw, "kg·m²", "轉盤 + 工件與治具", 5)
    i = c.out("i_total", "總減速比", i1 * i2, "", "凸輪 × 前段", 3)
    jlm = jl / i**2
    c.out("j_motor_side", "換算到馬達軸的負載慣量", jlm * 1e4, "kg·cm²", "J_L ÷ i²", 4)
    ir = c.out("inertia_ratio", "慣量比", jlm / jm, "", "負載慣量 ÷ 轉子慣量", 2)
    theta = math.radians(ang)
    w = theta / (tm - ta)  # 梯形：θ = ω·(t − ta)
    trpm = c.out("table_rpm", "轉盤最高轉速", w * 60 / (2 * math.pi), "rpm", "分度角 ÷ (分度時間 − 加減速時間)", 3)
    mrpm_need = c.out("motor_rpm", "馬達最高轉速", trpm * i, "rpm", "轉盤轉速 × i", 0)
    alpha = w / ta
    tg = c.out("t_gravity", "重力不平衡扭矩（轉盤側）", (wm * we + bm * be) / 1000 * G if tilt else 0.0, "N·m",
               "m·g·e，取最不利角度" if tilt else "C 軸沒有重力扭矩", 2)
    tload = (tf + tg) / (i * eff)
    tacc = c.out("t_acc", "加速扭矩", (jm + jlm / eff) * alpha * i + tload, "N·m", "(Jm + J_L' ÷ η)·α·i + 負載扭矩", 3)
    tcon = c.out("t_const", "等速扭矩", tload, "N·m", "(摩擦 + 重力) ÷ (i·η)", 3)
    tdec = c.out("t_dec", "減速扭矩", tload - (jm + jlm * eff) * alpha * i, "N·m", "負載扭矩 − (Jm + J_L'·η)·α·i", 3)
    thold = 0.0 if clamped else (tg + cut) / (i * eff)
    c.out("t_hold", "停止時保持扭矩", thold, "N·m", "夾緊時為 0" if clamped else "(重力 + 切削) ÷ (i·η)", 3)
    peak = c.out("t_peak", "峰值扭矩", max(abs(tacc), abs(tdec), abs(thold)), "N·m", "", 3)
    cycle = tm + dwell
    trms = c.out("t_rms", "實效扭矩 Trms", math.sqrt((tacc**2 * ta + tcon**2 * (tm - 2 * ta) + tdec**2 * ta + thold**2 * dwell) / cycle), "N·m",
                 "√(ΣT²·t ÷ 週期)", 3)
    c.out("t_table_peak", "轉盤側最大扭矩", jl * alpha + tf + tg, "N·m", "J_L·α + 摩擦 + 重力（可帶入滾齒凸輪工具）", 1)
    c.out("t_cut_hold", "加工時需保持扭矩（轉盤側）", cut + tg, "N·m", "切削 + 重力（可帶入夾緊工具）", 1)
    c.check("慣量比", ir, "<=", cfg["inertia_max"])
    c.check("峰值扭矩", peak, "<=", mt * cfg["torque_margin"], "N·m", f"最大扭矩 × {cfg['torque_margin']:g}")
    c.check("實效扭矩", trms, "<=", rt * cfg["torque_margin"], "N·m", f"額定扭矩 × {cfg['torque_margin']:g}")
    c.check("馬達轉速", mrpm_need, "<=", mrpm, "rpm", "最高轉速")
    if mrpm_need > rrpm:
        c.notes.append("超過額定轉速，進入定輸出區，請確認該轉速下的扭矩特性")
    if not clamped and thold > 0:
        c.check("保持扭矩", thold, "<=", rt, "N·m", "不夾緊時馬達持續輸出")
    t1, t2 = ta, tm - ta
    c.extra["profile"] = {
        "time": [0, round(t1, 4), round(t2, 4), round(tm, 4), round(cycle, 4)],
        "speed": [0, round(mrpm_need, 1), round(mrpm_need, 1), 0, 0],
        "torque": [{"t0": 0, "t1": round(t1, 4), "value": round(tacc, 3), "label": "加速"},
                   {"t0": round(t1, 4), "t1": round(t2, 4), "value": round(tcon, 3), "label": "等速"},
                   {"t0": round(t2, 4), "t1": round(tm, 4), "value": round(tdec, 3), "label": "減速"},
                   {"t0": round(tm, 4), "t1": round(cycle, 4), "value": round(thold, 3), "label": "停止"}],
        "rated_t": rt, "max_t": mt,
    }
    return {"axis": axis, "body_mass": bm, "body_d": bd, "body_j": bj, "body_e": be if tilt else None, "work_shape": shape, "work_mass": wm,
            "work_d": x.get("work_d") if shape == "disc" else None, "work_a": x.get("work_a") if shape == "block" else None,
            "work_b": x.get("work_b") if shape == "block" else None, "work_j": x.get("work_j") if shape == "direct" else None,
            "work_e": we, "ratio": i1, "ratio2": i2, "eff": eff, "friction_t": tf, "angle": ang, "move_time": tm, "acc_time": ta,
            "dwell": dwell, "cut_t": cut, "clamped": "yes" if clamped else "no", "rated_t": rt, "max_t": mt, "motor_j": jm * 1e4,
            "rated_rpm": rrpm, "max_rpm": mrpm}


def _bearing_loads(axis: str, wm: float, tm: float, e: float, h: float, fa_c: float, fr_c: float, ch: float) -> tuple[float, float, float]:
    """回傳 Fa、Fr（N）與 M（N·mm）。"""
    if axis == "c":
        return (wm + tm) * G + fa_c, fr_c, wm * G * e + fr_c * ch
    return fa_c, (wm + tm) * G + fr_c, wm * G * h + fr_c * ch


def _main_bearing(x: dict, cfg: dict, c: _Ctx) -> dict:
    axis = _choice(x, "axis", "軸型式", ("c", "tilt"))
    mode = _choice(x, "mode", "負荷輸入", ("mass", "direct"))
    dp = _num(x, "dp", "滾子節圓直徑")
    cr, c0 = _num(x, "c", "動額定負荷"), _num(x, "c0", "靜額定負荷")
    rpm, fw, hours = _num(x, "rpm", "平均轉速"), _num(x, "fw", "負荷係數"), _num(x, "hours", "需求壽命")
    clean = {"axis": axis, "mode": mode, "dp": dp, "c": cr, "c0": c0, "rpm": rpm, "fw": fw, "hours": hours}
    if mode == "mass":
        wm, tm = _num(x, "work_mass", "工件質量", allow_zero=True), _num(x, "table_mass", "轉動件質量", allow_zero=True)
        e = _num(x, "work_e", "工件重心偏心", required=False, allow_zero=True) or 0.0
        h = _num(x, "work_h", "工件重心距離", required=False, allow_zero=True) or 0.0
        fa_c = _num(x, "cut_axial", "軸向切削力", required=False, allow_zero=True) or 0.0
        fr_c = _num(x, "cut_radial", "徑向切削力", required=False, allow_zero=True) or 0.0
        ch = _num(x, "cut_h", "切削力作用高度", required=False, allow_zero=True) or 0.0
        fa, fr, m = _bearing_loads(axis, wm, tm, e, h, fa_c, fr_c, ch)
        clean.update({"work_mass": wm, "table_mass": tm, "work_e": e, "work_h": h, "cut_axial": fa_c, "cut_radial": fr_c, "cut_h": ch})
        fml = ("Fa = (工件 + 轉動件)·g + 軸向切削力；Fr = 徑向切削力；M = 工件·g·偏心 + 徑向切削力·高度" if axis == "c"
               else "Fa = 軸向切削力；Fr = (工件 + 轉動件)·g + 徑向切削力；M = 工件·g·懸臂距離 + 徑向切削力·高度")
    else:
        fa = _num(x, "fa", "軸向負荷", allow_zero=True)
        fr = _num(x, "fr", "徑向負荷", allow_zero=True)
        m = _num(x, "moment", "傾覆力矩", allow_zero=True) * 1000
        clean.update({"fa": fa, "fr": fr, "moment": m / 1000})
        fml = "直接填寫"
    c.out("fa", "軸向負荷 Fa", fa, "N", fml, 0)
    c.out("fr", "徑向負荷 Fr", fr, "N", "", 0)
    c.out("moment", "傾覆力矩 M", m / 1000, "N·m", "", 1)
    rad = fr + 2 * m / dp
    if rad + fa <= 0:
        fail(422, "沒有負荷，無法計算")
    xx, yy = (1.0, 0.45) if fa <= 1.5 * rad else (0.67, 0.67)
    p = c.out("p", "等價動負荷 P", xx * rad + yy * fa, "N", f"X(Fr + 2M/dp) + Y·Fa，X = {xx:g}、Y = {yy:g}", 0)
    life = c.out("life", "額定壽命 L10h", (cr * 1000 / (fw * p)) ** (10 / 3) * 1e6 / (60 * rpm), "h",
                 "(C ÷ (fw·P))^(10/3) × 10⁶ ÷ (60·n)", 0)
    p0 = c.out("p0", "靜等價負荷 P0", rad + 0.44 * fa, "N", "Fr + 2M/dp + 0.44·Fa", 0)
    c.check("額定壽命", life, ">=", hours, "h")
    c.check("靜安全係數", c0 * 1000 / p0, ">=", cfg["static_sf"], "", "C0 ÷ P0")
    if mode == "mass":
        def p0_of(mass):
            a, r, mm = _bearing_loads(axis, mass, clean["table_mass"], clean["work_e"], clean["work_h"], clean["cut_axial"],
                                      clean["cut_radial"], clean["cut_h"])
            return r + 2 * mm / dp + 0.44 * a
        base, slope = p0_of(0), p0_of(1) - p0_of(0)
        if slope > 0:
            mx = max(0.0, (c0 * 1000 / cfg["static_sf"] - base) / slope)
            c.out("max_work_mass", "可裝最大工件質量", mx, "kg", f"目前偏心、距離與切削力下，靜安全係數 ≥ {cfg['static_sf']:g}", 1)
            c.extra["max_work_mass"] = round(mx, 1)
    return clean


def _clamp(x: dict, cfg: dict, c: _Ctx) -> dict:
    typ = _choice(x, "type", "夾緊方式", ("hydraulic", "pneumatic", "spring"))
    z, mu = _num(x, "faces", "摩擦面數"), _num(x, "mu", "摩擦係數")
    od, id_ = _num(x, "ring_od", "摩擦環外徑"), _num(x, "ring_id", "摩擦環內徑", allow_zero=True)
    if id_ >= od:
        fail(422, "摩擦環內徑要小於外徑")
    req = _num(x, "required", "需求扭矩")
    rated = _num(x, "rated", "額定夾緊扭矩", required=False)
    clean = {"type": typ, "faces": z, "mu": mu, "ring_od": od, "ring_id": id_, "required": req, "rated": rated}
    r = c.out("r_eff", "有效摩擦半徑", _cyl_r(od, id_), "mm", "2/3·(ro³ − ri³) ÷ (ro² − ri²)", 2)
    if typ == "spring":
        f = c.out("force", "夾緊力", _num(x, "spring_force", "彈簧夾緊力"), "N", "彈簧力", 0)
        clean["spring_force"] = f
    else:
        p = _num(x, "pressure", "使用壓力")
        area = _num(x, "area", "受壓面積", required=False)
        if area is None:
            po, pi = _num(x, "piston_od", "活塞外徑"), _num(x, "piston_id", "活塞內徑", allow_zero=True)
            if pi >= po:
                fail(422, "活塞內徑要小於外徑")
            area = c.out("area", "受壓面積", math.pi / 4 * (po**2 - pi**2), "mm²", "π/4·(外徑² − 內徑²)", 0)
            clean.update({"piston_od": po, "piston_id": pi})
        clean.update({"pressure": p, "area": x.get("area") if x.get("area") not in (None, "") else None})
        f = c.out("force", "夾緊力", p * area, "N", "壓力 × 面積", 0)
    t = c.out("torque", "夾緊扭矩", mu * f * r * z / 1000, "N·m", "μ·F·R·z", 1)
    c.check("夾緊安全係數", t / req, ">=", cfg["sf"], "", "夾緊扭矩 ÷ 需求扭矩")
    if typ != "spring":
        c.out("p_need", "達到安全係數所需壓力", req * cfg["sf"] * 1000 / (mu * r * z * area), "MPa", "需求 × 安全係數 ÷ (μ·R·z·A)", 2)
    else:
        c.out("f_need", "達到安全係數所需彈簧力", req * cfg["sf"] * 1000 / (mu * r * z), "N", "需求 × 安全係數 ÷ (μ·R·z)", 0)
    if rated is not None:
        c.check("需求 × 安全係數 ≤ 型錄額定", req * cfg["sf"], "<=", rated, "N·m")
    if typ == "pneumatic" and clean.get("pressure", 0) > 1.0:
        c.notes.append("氣壓一般在 0.4～0.7 MPa，請確認供氣壓力")
    return clean

# ---------------------------------------------------------------- 配合與公差（P56）


def _code(x: dict, key: str, label: str, kind: str) -> str:
    v = str(x.get(key) or "").strip()
    if not v:
        fail(422, f"請選{label}")
    letter = fits.split(v)[0]
    if (kind == "hole") != letter[0].isupper():
        fail(422, f"{label}的記號要用{'大寫（例：H7）' if kind == 'hole' else '小寫（例：g6）'}")
    return v


def _zone(title: str, a: dict, b: dict, mx: float, mn: float) -> dict:
    k = fits.classify(mx, mn)
    return {"title": title, "items": [a, b], "max_clearance": round(mx, 1), "min_clearance": round(mn, 1), "kind": k,
            "kind_label": fits.FIT_KINDS[k]}


def _fit(x: dict, cfg: dict, c: _Ctx) -> dict:
    hole, shaft = _code(x, "hole", "孔公差", "hole"), _code(x, "shaft", "軸公差", "shaft")
    f = fits.fit(_num(x, "size", "公稱尺寸"), hole, shaft)
    s, h, sh = f["size"], f["hole"], f["shaft"]
    rmin = _num(x, "req_min", "要求最小間隙", required=False, positive=False)
    rmax = _num(x, "req_max", "要求最大間隙", required=False, positive=False)
    if rmin is not None and rmax is not None and rmin >= rmax:
        fail(422, "要求最小間隙要小於最大間隙")
    c.out("hole_upper", f"孔 {hole} 上偏差 ES", h["upper"], "μm", f"IT{h['grade']} = {h['it']:g} μm", 1)
    c.out("hole_lower", f"孔 {hole} 下偏差 EI", h["lower"], "μm", "", 1)
    c.out("shaft_upper", f"軸 {shaft} 上偏差 es", sh["upper"], "μm", f"IT{sh['grade']} = {sh['it']:g} μm", 1)
    c.out("shaft_lower", f"軸 {shaft} 下偏差 ei", sh["lower"], "μm", "", 1)
    c.out("hole_max", "孔最大尺寸", h["max"], "mm", "", 4)
    c.out("hole_min", "孔最小尺寸", h["min"], "mm", "", 4)
    c.out("shaft_max", "軸最大尺寸", sh["max"], "mm", "", 4)
    c.out("shaft_min", "軸最小尺寸", sh["min"], "mm", "", 4)
    c.out("max_clearance", "最大間隙（負值為干涉）", f["max_clearance"], "μm", "ES − ei", 1)
    c.out("min_clearance", "最小間隙（負值為干涉）", f["min_clearance"], "μm", "EI − es", 1)
    c.out("mean_clearance", "平均間隙", f["mean_clearance"], "μm", "(最大 + 最小) ÷ 2", 1)
    c.notes.append(f"Ø{s:g} {hole}/{shaft}：{f['kind_label']}（{f['system']}）")
    if rmin is not None:
        c.check("最小間隙", f["min_clearance"], ">=", rmin, "μm", "要求範圍下限")
    if rmax is not None:
        c.check("最大間隙", f["max_clearance"], "<=", rmax, "μm", "要求範圍上限")
    c.extra["zones"] = [_zone(f"Ø{s:g} {hole}/{shaft}", {"label": f"孔 {hole}", "kind": "hole", "upper": h["upper"], "lower": h["lower"]},
                              {"label": f"軸 {shaft}", "kind": "shaft", "upper": sh["upper"], "lower": sh["lower"]},
                              f["max_clearance"], f["min_clearance"])]
    return {"size": s, "hole": hole, "shaft": shaft, "req_min": rmin, "req_max": rmax}


def _press_fit(x: dict, cfg: dict, c: _Ctx) -> dict:
    asm = _choice(x, "assembly", "組裝方式", ("shrink", "press"))
    mode = _choice(x, "mode", "干涉量", ("grade", "direct"))
    d = _num(x, "d", "配合直徑")
    clean: dict = {"assembly": asm, "mode": mode, "d": d}
    if mode == "grade":
        hole, shaft = _code(x, "hole", "孔公差", "hole"), _code(x, "shaft", "軸公差", "shaft")
        f = fits.fit(d, hole, shaft)
        imin, imax = -f["max_clearance"], -f["min_clearance"]
        if imax <= 0:
            fail(422, f"{hole}/{shaft} 沒有干涉，請改用干涉配合（例如 H7/s6）")
        clean.update(hole=hole, shaft=shaft)
        c.out("i_min", "最小干涉量", imin, "μm", f"{hole}/{shaft}：ei − ES", 1)
        c.out("i_max", "最大干涉量", imax, "μm", "es − EI", 1)
    else:
        imin = _num(x, "i_min", "最小干涉量", allow_zero=True)
        imax = _num(x, "i_max", "最大干涉量")
        if imin > imax:
            fail(422, "最小干涉量不能大於最大干涉量")
        clean.update(i_min=imin, i_max=imax)
    di = _num(x, "shaft_id", "軸內徑", required=False, allow_zero=True) or 0.0
    da, length = _num(x, "hub_od", "輪轂外徑"), _num(x, "length", "配合長度")
    if di >= d:
        fail(422, "軸內徑要小於配合直徑")
    if da <= d:
        fail(422, "輪轂外徑要大於配合直徑")
    es = _num(x, "shaft_elastic_modulus", "軸楊氏係數") * 1000
    eh = _num(x, "hub_elastic_modulus", "輪轂楊氏係數") * 1000
    ys, yh = _num(x, "shaft_yield_strength", "軸降伏強度"), _num(x, "hub_yield_strength", "輪轂降伏強度")
    nu, mu = _num(x, "nu", "蒲松比"), _num(x, "mu", "摩擦係數")
    if nu >= 0.5:
        fail(422, "蒲松比要小於 0.5")
    rzs, rzh = _num(x, "rz_shaft", "軸面粗糙度", allow_zero=True), _num(x, "rz_hub", "孔面粗糙度", allow_zero=True)
    torque = _num(x, "torque", "需傳遞扭矩", allow_zero=True)
    axial = _num(x, "axial", "需傳遞軸向力", required=False, allow_zero=True) or 0.0
    sf = cfg["sf"]
    loss = c.out("smooth", "粗糙度壓平量", 0.8 * (rzs + rzh), "μm", "0.8 × (Rz軸 + Rz孔)", 1)
    emin = c.out("e_min", "最小有效干涉量", imin - loss, "μm", "最小干涉量 − 壓平量", 1)
    emax = c.out("e_max", "最大有效干涉量", imax - loss, "μm", "最大干涉量 − 壓平量", 1)
    if emax <= 0:
        fail(422, "扣除粗糙度壓平量後沒有干涉，請加大干涉量")
    qa, qi = d / da, di / d
    k = (1 / eh) * ((1 + qa**2) / (1 - qa**2) + nu) + (1 / es) * ((1 + qi**2) / (1 - qi**2) - nu)

    def pressure(e):
        return max(0.0, e / 1000 / (d * k))

    pmin = c.out("p_min", "最小接觸壓力", pressure(emin), "MPa",
                 "p = δ ÷ (d·[(1/Ea)((1+Qa²)/(1−Qa²)+ν) + (1/Ei)((1+Qi²)/(1−Qi²)−ν)])，Qa = d/Da、Qi = di/d", 2)
    pmax = c.out("p_max", "最大接觸壓力", pressure(emax), "MPa", "同上，用最大有效干涉量", 2)
    cap_f = pmin * math.pi * d * length * mu
    t_cap = c.out("t_cap", "可傳遞扭矩（最小干涉）", cap_f * d / 2 / 1000, "N·m", "p·π·d²·L·μ ÷ 2", 1)
    c.out("fa_cap", "可傳遞軸向力（最小干涉）", cap_f, "N", "p·π·d·L·μ", 0)
    c.out("press_force", "壓入力（最大干涉）", pmax * math.pi * d * length * mu / 1000, "kN", "p_max·π·d·L·μ", 2)
    s_hub = c.out("s_hub", "輪轂內壁等效應力", 2 * pmax / (1 - qa**2), "MPa", "2p ÷ (1 − Qa²)（Tresca）", 1)
    s_shaft = c.out("s_shaft", "軸等效應力", pmax if di == 0 else 2 * pmax / (1 - qi**2), "MPa",
                    "實心軸 p；空心軸 2p ÷ (1 − Qi²)", 1)
    if emin <= 0:
        c.notes.append("最小干涉量扣除粗糙度壓平量後沒有干涉，公差下限組合時無法靠干涉傳遞扭矩")
    c.check("可傳遞扭矩", t_cap, ">=", torque * sf, "N·m", f"需求 × 安全係數 {sf:g}")
    if axial > 0:
        need = math.hypot(2000 * torque / d, axial)
        c.check("可傳遞合力（扭矩＋軸向）", cap_f, ">=", need * sf, "N", f"√((2T/d)² + Fa²) × {sf:g}")
    c.check("輪轂應力", s_hub, "<=", yh / sf, "MPa", f"降伏強度 ÷ {sf:g}")
    c.check("軸應力", s_shaft, "<=", ys / sf, "MPa", f"降伏強度 ÷ {sf:g}")
    clean.update(shaft_id=di, hub_od=da, length=length, shaft_material=x.get("shaft_material") or "", hub_material=x.get("hub_material") or "",
                 shaft_elastic_modulus=es / 1000, hub_elastic_modulus=eh / 1000, shaft_yield_strength=ys, hub_yield_strength=yh, nu=nu, mu=mu,
                 rz_shaft=rzs, rz_hub=rzh, torque=torque, axial=axial)
    if asm == "shrink":
        alpha = _num(x, "alpha", "線膨脹係數")
        gap = _num(x, "assy_clear", "組裝間隙", required=False, allow_zero=True)
        gap = 0.001 * d if gap is None else gap
        room = _num(x, "room", "室溫", positive=False)
        temp = c.out("heat_temp", "熱裝加熱溫度", room + (imax / 1000 + gap) / (alpha * 1e-6 * d), "°C",
                     f"室溫 + (最大干涉 + 組裝間隙 {gap:g} mm) ÷ (α·d)", 0)
        c.check("熱裝加熱溫度", temp, "<=", cfg["max_temp"], "°C", "避免輪轂回火或變質")
        clean.update(alpha=alpha, assy_clear=x.get("assy_clear"), room=room)
    return clean


DEFAULT_BEARING_TABLE = [
    # 內圈旋轉（負荷方向固定）：軸緊配合、殼孔 H7
    *[{"group": "ball", "rotate": "inner", "load": "light", "d_max": dm, "shaft": sc, "housing": "H7"}
      for dm, sc in ((18, "h5"), (100, "js6"), (200, "k6"), (None, "m6"))],
    *[{"group": "ball", "rotate": "inner", "load": "normal", "d_max": dm, "shaft": sc, "housing": "H7"}
      for dm, sc in ((18, "js5"), (100, "k5"), (140, "m5"), (200, "m6"), (None, "n6"))],
    *[{"group": "ball", "rotate": "inner", "load": "heavy", "d_max": dm, "shaft": sc, "housing": "H7"}
      for dm, sc in ((50, "n6"), (140, "p6"), (None, "r6"))],
    *[{"group": "roller", "rotate": "inner", "load": "light", "d_max": dm, "shaft": sc, "housing": "H7"}
      for dm, sc in ((40, "js6"), (140, "k6"), (None, "m6"))],
    *[{"group": "roller", "rotate": "inner", "load": "normal", "d_max": dm, "shaft": sc, "housing": "H7"}
      for dm, sc in ((40, "k5"), (100, "m5"), (140, "m6"), (200, "n6"), (None, "p6"))],
    *[{"group": "roller", "rotate": "inner", "load": "heavy", "d_max": dm, "shaft": sc, "housing": "H7"}
      for dm, sc in ((50, "n6"), (140, "p6"), (None, "r6"))],
    # 外圈旋轉：殼孔緊配合、軸 h6
    *[{"group": g, "rotate": "outer", "load": ld, "d_max": None, "shaft": "h6", "housing": hc}
      for g in ("ball", "roller") for ld, hc in (("light", "M7"), ("normal", "N7"), ("heavy", "P7"))],
    # 交叉滾子軸承（型錄常見建議）
    {"group": "crossed", "rotate": "inner", "load": "any", "d_max": None, "shaft": "h5", "housing": "H7"},
    {"group": "crossed", "rotate": "outer", "load": "any", "d_max": None, "shaft": "h5", "housing": "M7"},
]


def bearing_table(db: Session) -> list[dict]:
    row = db.get(SystemSetting, BEARING_FIT_KEY)
    return list(row.value.get("rows", [])) if row and row.value.get("rows") else [dict(r) for r in DEFAULT_BEARING_TABLE]


def save_bearing_table(db: Session, user: User, rows: list) -> list[dict]:
    if user.role != Role.admin:
        fail(403, "只有管理員可以修改軸承配合建議表")
    clean = []
    for i, r in enumerate(rows or [], 1):
        if not isinstance(r, dict):
            fail(422, f"第 {i} 列格式不正確")
        g, rot, ld = r.get("group"), r.get("rotate"), r.get("load")
        if g not in ("ball", "roller", "crossed") or rot not in ("inner", "outer") or ld not in ("light", "normal", "heavy", "any"):
            fail(422, f"第 {i} 列的軸承種類、旋轉圈或負荷不正確")
        dm = r.get("d_max")
        if dm not in (None, ""):
            try:
                dm = float(dm)
            except (TypeError, ValueError):
                fail(422, f"第 {i} 列的內徑上限要填數字")
        else:
            dm = None
        sc, hc = str(r.get("shaft") or "").strip(), str(r.get("housing") or "").strip()
        try:
            if fits.split(sc)[0][0].isupper() or fits.split(hc)[0][0].islower():
                raise VersioningError(422, "")
        except VersioningError:
            fail(422, f"第 {i} 列的軸或殼孔公差不正確（軸小寫、孔大寫）")
        clean.append({"group": g, "rotate": rot, "load": ld, "d_max": dm, "shaft": sc, "housing": hc})
    if not clean:
        fail(422, "建議表至少要有一列")
    row = db.get(SystemSetting, BEARING_FIT_KEY)
    if row is None:
        row = SystemSetting(key=BEARING_FIT_KEY, value={})
        db.add(row)
    row.value = {"rows": clean}
    row.updated_by_id = user.id
    db.flush()
    audit.log(db, user, "mech_calc_settings", "system_setting", None, part="bearing_fit")
    return bearing_table(db)


def _bearing_fit(x: dict, cfg: dict, c: _Ctx) -> dict:
    typ = _choice(x, "type", "軸承種類", BEARING_TYPES)
    d, big_d = _num(x, "bore_d", "軸承內徑"), _num(x, "outer_d", "軸承外徑")
    if big_d <= d:
        fail(422, "外徑要大於內徑")
    rot = _choice(x, "rotate", "旋轉的圈", ("inner", "outer"))
    load = _choice(x, "load", "負荷大小", LOADS)
    p = cr = None
    if load == "auto":
        p, cr = _num(x, "p", "等價負荷 P"), _num(x, "cr", "動額定負荷 Cr")
        ratio = c.out("p_cr", "P ÷ Cr", p / (cr * 1000), "", "≤ 0.06 輕、≤ 0.12 一般、> 0.12 重", 3)
        load = "light" if ratio <= 0.06 else "normal" if ratio <= 0.12 else "heavy"
    hollow = _choice(x, "hollow", "空心軸", ("no", "yes"))
    housing = _choice(x, "housing", "殼體材質", ("steel", "light"))
    group = BEARING_GROUP[typ]
    rows = [r for r in cfg.get("table", []) if r["group"] == group and r["rotate"] == rot and r["load"] in (load, "any")]
    rows.sort(key=lambda r: (r["d_max"] is None, r["d_max"] or 0))
    rec = next((r for r in rows if r["d_max"] is None or d <= r["d_max"]), None)
    if rec is None:
        fail(422, "軸承配合建議表沒有符合的列，請管理員補上或自訂公差")
    sc = str(x.get("shaft_code") or "").strip() or rec["shaft"]
    hc = str(x.get("housing_code") or "").strip() or rec["housing"]
    if fits.split(sc)[0][0].isupper() or fits.split(hc)[0][0].islower():
        fail(422, "軸公差用小寫、殼孔公差用大寫")
    shaft, hole = fits.deviation(d, sc), fits.deviation(big_d, hc)
    bore, od = fits.bearing_ring("bore", d), fits.bearing_ring("od", big_d)
    load_name = {"light": "輕負荷", "normal": "一般負荷", "heavy": "重負荷"}[load]
    c.notes.append(f"{BEARING_TYPES[typ]}、{'內圈' if rot == 'inner' else '外圈'}旋轉、{load_name}：建議軸 {rec['shaft']}、殼孔 {rec['housing']}"
                   + ("（使用自訂公差）" if (sc, hc) != (rec["shaft"], rec["housing"]) else ""))
    in_max, in_min = bore["upper"] - shaft["lower"], bore["lower"] - shaft["upper"]
    out_max, out_min = hole["upper"] - od["lower"], hole["lower"] - od["upper"]
    c.out("bore_tol", "內圈內徑容許差 Δdmp", bore["lower"], "μm", "上 0、下表值（0 級）", 1)
    c.out("shaft_upper", f"軸 {sc} 上偏差", shaft["upper"], "μm", "", 1)
    c.out("shaft_lower", f"軸 {sc} 下偏差", shaft["lower"], "μm", "", 1)
    c.out("inner_max_clear", "內圈最大間隙（負值為干涉）", in_max, "μm", "0 − 軸下偏差", 1)
    c.out("inner_min_clear", "內圈最小間隙（負值為干涉）", in_min, "μm", "Δdmp − 軸上偏差", 1)
    c.out("od_tol", "外圈外徑容許差 ΔDmp", od["lower"], "μm", "上 0、下表值（0 級）", 1)
    c.out("housing_upper", f"殼孔 {hc} 上偏差", hole["upper"], "μm", "", 1)
    c.out("housing_lower", f"殼孔 {hc} 下偏差", hole["lower"], "μm", "", 1)
    c.out("outer_max_clear", "外圈最大間隙（負值為干涉）", out_max, "μm", "殼孔上偏差 − ΔDmp", 1)
    c.out("outer_min_clear", "外圈最小間隙（負值為干涉）", out_min, "μm", "殼孔下偏差 − 0", 1)
    mean = (in_max + in_min) / 2 if rot == "inner" else (out_max + out_min) / 2
    c.check("旋轉圈平均干涉（防潛變）", mean, "<=", 0, "μm", "旋轉的圈平均要有干涉，避免潛滑")
    if hollow == "yes":
        c.notes.append("空心薄壁軸的實際干涉會變小，建議軸公差加緊一級或依型錄計算")
    if housing == "light":
        c.notes.append("輕合金殼體受熱膨脹大、剛性低，外圈配合建議加緊一級或依型錄")
    if typ == "crossed":
        c.notes.append("交叉滾子軸承依廠商型錄的建議配合為準，薄型與高精度級另有規定")
    c.extra["zones"] = [
        _zone(f"內圈 Ø{d:g} 與軸 {sc}", {"label": "內圈內徑", "kind": "hole", "upper": bore["upper"], "lower": bore["lower"]},
              {"label": f"軸 {sc}", "kind": "shaft", "upper": shaft["upper"], "lower": shaft["lower"]}, in_max, in_min),
        _zone(f"外圈 Ø{big_d:g} 與殼孔 {hc}", {"label": f"殼孔 {hc}", "kind": "hole", "upper": hole["upper"], "lower": hole["lower"]},
              {"label": "外圈外徑", "kind": "shaft", "upper": od["upper"], "lower": od["lower"]}, out_max, out_min),
    ]
    if in_min < 0:
        c.extra["press_preset"] = {"mode": "direct", "assembly": "press", "d": d, "i_min": round(max(0.0, -in_max), 1),
                                   "i_max": round(-in_min, 1), "hub_od": round((3 * d + big_d) / 4, 1)}
    return {"type": typ, "bore_d": d, "outer_d": big_d, "rotate": rot, "load": x.get("load"), "p": p, "cr": cr, "hollow": hollow,
            "housing": housing, "shaft_code": x.get("shaft_code") or None, "housing_code": x.get("housing_code") or None}


FUNCS = {"fit": _fit, "press_fit": _press_fit, "bearing_fit": _bearing_fit,
         "roller_cam": _roller_cam, "axis_motor": _axis_motor, "main_bearing": _main_bearing, "clamp": _clamp, "bolt": _bolt,
         "bearing": _bearing, "shaft": _shaft, "key": _key, "spring": _spring, "oring": _oring, "oil_seal": _oil_seal,
         **cam_tools.CAM_FUNCS, **stiffness_tools.STIFF_FUNCS,
         **spindle_tools.SPINDLE_FUNCS, **thermal_tools.THERMAL_FUNCS,
         **fluid_tools.FLUID_FUNCS, **drive_tools.DRIVE_FUNCS}


def compute(db: Session, tool: str, inputs: dict, cfg: dict | None = None) -> dict:
    if tool not in FUNCS:
        fail(404, "沒有這個計算工具")
    cfg = cfg or get_config(db)
    c = _Ctx()
    tcfg = dict(cfg[tool])
    if tool == "bearing_fit":
        tcfg["table"] = bearing_table(db)
    clean = FUNCS[tool](dict(inputs or {}), tcfg, c)
    return {"tool": tool, "inputs": clean, "outputs": c.outputs, "checks": c.checks, "ok": all(x["ok"] for x in c.checks),
            "notes": c.notes, "extra": c.extra}


def cam_export(db: Session, tool: str, inputs: dict, fmt: str) -> tuple[bytes, str]:
    """凸輪輪廓：CSV（滾子中心或溝槽中心座標）或 DXF（展開平面）。"""
    if tool not in cam_tools.CAM_FUNCS:
        fail(422, "這個工具沒有凸輪輪廓")
    if fmt not in ("csv", "dxf"):
        fail(422, "格式要是 csv 或 dxf")
    c = _Ctx()
    cam_tools.CAM_FUNCS[tool](dict(inputs or {}), dict(get_config(db)[tool]), c)
    data = cam_tools.to_csv(c.cam) if fmt == "csv" else cam_tools.to_dxf(c.cam)
    return data, ("text/csv; charset=utf-8" if fmt == "csv" else "application/dxf")


# ---------------------------------------------------------------- 帶入（料號參數、材料、外購件規格）


def _item(db: Session, doc: Document) -> Item | None:
    return db.scalar(select(Item).where(Item.number == doc.doc_number).options(selectinload(Item.material_ref), selectinload(Item.family)))


def _parse_kn(v) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(kN|N)?", str(v), re.I)
    if not m:
        return None
    x = float(m.group(1))
    unit = (m.group(2) or "").lower()
    return x / 1000 if unit == "n" or (not unit and x >= 500) else x


def _part_text(p: PurchasedPart) -> str:
    return " ".join([p.name or "", p.model_no or "", *[f"{k} {v}" for k, v in (p.specs or {}).items()]])


# 外購件規格欄名稱 → 欄位（先比對 C0 再比對 C）
SPEC_MAP = {
    "axis_motor": [("rated_t", r"額定扭矩|額定轉矩|rated[_\s]*(torque|t)"),
                   ("max_t", r"最大扭矩|瞬間最大扭矩|最大轉矩|(peak|max)[_\s]*(torque|t)"),
                   ("motor_j", r"轉子慣量|慣量|(rotor[_\s]*)?inertia|rotor[_\s]*j|jm"), ("rated_rpm", r"額定轉速|rated[_\s]*(speed|rpm)"),
                   ("max_rpm", r"最高轉速|最大轉速|max[_\s]*(speed|rpm)")],
    "roller_cam": [("roller_c0", r"C0r?|靜額定.*"), ("roller_c", r"Cr?|動額定.*"), ("roller_d", r"外徑|D|od|outer[_\s]*(d|dia)"),
                   ("roller_w", r"寬度?|B|W|width")],
    "main_bearing": [("c0", r"C0r?|靜額定.*"), ("c", r"Cr?|動額定.*"), ("dp", r"dp|pcd|節圓直徑|節圓")],
}
KN_FIELDS = {"roller_c", "roller_c0", "c", "c0"}
WEIGHT_FIELD = {"axis_motor": "body_mass", "main_bearing": "table_mass"}
# 從另一筆計算紀錄帶入：{目前工具: {來源工具: {欄位: 來源輸出}}}
RUN_LINKS = {
    "axis_motor": {"roller_cam": {"ratio": "ratio"}, "cam_lead": {"ratio": "ratio"}, "cam_barrel": {"friction_t": "t_cam"},
                   "worm_gear": {"ratio": "ratio", "eff": "eff"}},
    "roller_cam": {"axis_motor": {"torque_max": "t_table_peak"},
                   "cam_lead": {"z": "z", "starts": "starts", "turret_r": "turret_r", "cam_d": "cam_d", "pressure_angle": "pressure_angle"},
                   "cam_index": {"z": "stops", "turret_r": "turret_r", "cam_d": "cam_d", "pressure_angle": "pressure_angle",
                                 "torque_max": "t_out"}},
    "clamp": {"axis_motor": {"required": "t_cut_hold"}, "clamp_cylinder": {"spring_force": "force"}},
    "torsion_stiffness": {
        "roller_cam": {"z": "z", "turret_r": "turret_r", "engaged": "engaged", "pressure_angle": "pressure_angle", "preload": "preload",
                       "roller_d": "roller_d", "roller_w": "roller_w", "ratio": "ratio"},
        "cam_lead": {"z": "z", "turret_r": "turret_r", "pressure_angle": "pressure_angle", "ratio": "ratio"},
        "axis_motor": {"cut_t": "t_cut_hold", "load_j": "j_table"},
    },
    "tilt_stiffness": {"main_bearing": {"moment": "moment", "fa": "fa", "fr": "fr"}},
    "index_budget": {"torsion_stiffness": {"torsion": "defl_arcsec", "turret_r": "turret_r"}},
    "spindle_bearing": {"cutting_power": {"fr_cut": "f_radial", "fa_cut": "f_axial", "rpm_avg": "rpm"}},
    "spindle_stiffness": {"cutting_power": {"force": "f_radial"}, "spindle_bearing": {"span": "span", "nose": "nose"}},
    "swivel_balance": {"axis_motor": {"mass": "body_mass", "cg_r": "body_e"}},
    "bearing_heat": {"spindle_bearing": {"b1_fr": "front_fr", "b1_fa": "front_fa", "rpm": "rpm_avg", "b1_d": "front_d", "b1_od": "front_od",
                                         "b1_c0": "front_c0"}},
    "lubrication": {"bearing_heat": {"rpm": "rpm", "dm": "dm", "temp": "t_bearing"},
                    "spindle_bearing": {"l10h": "front_life", "p_load": "front_p"}},
    "thermal_growth": {"bearing_heat": {"dt_shaft": "dt"}, "spindle_bearing": {"span": "span", "nose": "nose"},
                       "roller_cam": {"turret_r": "turret_r", "cam_d": "cam_d", "preload": "preload"},
                       "torsion_stiffness": {"k_contact": "k_contact"}},
    "cooling": {"bearing_heat": {"heat_bearing": "h_total"}, "cutting_power": {"motor_kw": "p_need"},
                "hyd_cylinder": {"heat_hyd": "heat_loss"}},
    "clamp_cylinder": {"axis_motor": {"required": "t_cut_hold"}},
    "pipe_loss": {"hyd_cylinder": {"flow": "pump_flow"}, "lubrication": {"visc": "nu"}},
    "accumulator": {"clamp_cylinder": {"dv": "vol_clamp"}},
    "main_bearing": {"tailstock": {"fa": "fa_bearing"}},
    "tailstock": {"cutting_power": {"f_radial": "f_radial", "f_tang": "fc"}},
    "worm_gear": {"axis_motor": {"torque_max": "t_table_peak"}},
    "backlash_gear": {"axis_motor": {"torque": "t_table_peak"}},
    "drive_compare": {"worm_gear": {"worm_eff": "eff"}, "backlash_gear": {"gear_k": "kt_arcmin"},
                      "torsion_stiffness": {"cam_k": "k_total_arcmin"}, "axis_motor": {"rpm_need": "table_rpm"}},
}


def _parse_num(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?", str(v))
    return float(m.group(0)) if m else None


def _doc_weight(db: Session, doc: Document, it: Item | None) -> tuple[float, str] | None:
    """組立用 BOM 彙總總重（P33），零件用料號重量。"""
    from app.services import bom_rollup

    v = doc.latest_version
    if v is not None and v.bom_lines:
        try:
            total = bom_rollup.rollup(db, doc, v)["total_weight"]
        except VersioningError:
            total = None
        if total:
            return float(total), f"組立 {doc.doc_number} BOM 總重"
    if it is not None and it.weight:
        return float(it.weight), f"料號 {it.number} 重量"
    return None


def _run_value(run: CalcRun, key: str):
    o = next((o for o in run.outputs or [] if o["key"] == key), None)
    return o["value"] if o else (run.inputs or {}).get(key)


def source_from_run(db: Session, tool: str, src: CalcRun) -> dict:
    mapping = RUN_LINKS.get(tool, {}).get(src.tool)
    if not mapping:
        fail(422, f"{TOOLS[tool]['label']}不能從{TOOLS[src.tool]['label']}帶入")
    vals, fields, links = {}, {}, {}
    for k, out_key in mapping.items():
        v = _run_value(src, out_key)
        if v is not None:
            vals[k] = v
            fields[k] = f"計算紀錄 {src.number}"
            links[k] = {"run_id": src.id, "key": out_key}
    return {"values": vals, "fields": fields, "links": links}


def link_candidates(db: Session, tool: str) -> list[dict]:
    tools = list(RUN_LINKS.get(tool, {}))
    if not tools:
        return []
    rows = db.scalars(select(CalcRun).where(CalcRun.tool.in_(tools)).order_by(CalcRun.id.desc()).limit(200)).all()
    return [{"id": r.id, "number": r.number, "title": r.title, "tool": r.tool, "tool_label": TOOLS[r.tool]["label"], "ok": r.ok} for r in rows]


def source_values(db: Session, tool: str, doc: Document | None, part: PurchasedPart | None) -> dict:
    """回傳 {values: 欄位值, fields: 欄位 → 來源說明}。只帶入這個工具用得到的欄位。"""
    keys = {f["key"] for f in TOOLS[tool]["fields"]}
    vals: dict = {}
    src: dict = {}

    def put(k, v, label):
        if k in keys and v is not None:
            vals[k], src[k] = v, label

    it = None
    if doc is not None:
        it = _item(db, doc)
        if it is not None:
            params = it.params or {}
            fam = it.family.code if it.family else ""
            for k in ("D", "d"):
                if params.get(k) not in (None, ""):
                    put("d", float(params[k]), f"料號 {it.number} 參數 {k}")
                    break
            if fam == "SHAFT" and params.get("L") not in (None, ""):
                put("span", float(params["L"]), f"料號 {it.number} 參數 L（軸長，請改成支點跨距）")
            m = it.material_ref
            if m is not None:
                put("material", m.code, f"料號 {it.number} 材質")
                for k in ("yield_strength", "tensile_strength", "elastic_modulus", "shear_modulus"):
                    put(k, getattr(m, k), f"材料 {m.code}")
        if tool in WEIGHT_FIELD:
            w = _doc_weight(db, doc, it)
            if w:
                put(WEIGHT_FIELD[tool], w[0], w[1])
    if part is not None:
        text = _part_text(part)
        labels = {f["key"]: f.get("label") or f["key"] for f in (part.part_class.spec_fields if part.part_class else [])}
        for key, pat in SPEC_MAP.get(tool, []):
            for k, v in (part.specs or {}).items():
                names = (str(k), str(labels.get(k, k)))
                if key not in vals and any(re.fullmatch(rf"\s*(?:{pat})\s*", n, re.I) for n in names):
                    num = _parse_kn(v) if key in KN_FIELDS else _parse_num(v)
                    if num is not None:
                        put(key, num, f"外購件 {part.part_number} 規格 {labels.get(k, k)}")
        if tool == "bearing":
            for k, v in (part.specs or {}).items():
                if re.fullmatch(r"\s*(Cr|C|動額定負荷.*|基本動額定負荷.*)\s*", str(k), re.I):
                    kn = _parse_kn(v)
                    if kn:
                        put("c", kn, f"外購件 {part.part_number} 規格 {k}")
                        break
            if "roller" in text.lower() or "滾子" in text:
                put("type", "roller", f"外購件 {part.part_number}")
        if tool == "bearing_fit":
            lab = f"外購件 {part.part_number}"
            for k, v in (part.specs or {}).items():
                names = (str(k), str(labels.get(k, k)))
                num = _parse_num(v)
                if num is None:
                    continue
                if any(re.fullmatch(r"\s*(d|內徑|bore)\s*", n) for n in names):
                    put("bore_d", num, f"{lab} 規格 {labels.get(k, k)}")
                elif any(re.fullmatch(r"\s*(D|外徑|OD|od)\s*", n) for n in names):
                    put("outer_d", num, f"{lab} 規格 {labels.get(k, k)}")
                elif any(re.fullmatch(r"\s*(Cr|C|動額定負荷.*|基本動額定負荷.*)\s*", n, re.I) for n in names):
                    put("cr", _parse_kn(v), f"{lab} 規格 {labels.get(k, k)}")
            low = text.lower()
            for kw, typ in (("交叉", "crossed"), ("cross", "crossed"), ("圓錐", "tapered"), ("taper", "tapered"), ("角接觸", "angular"),
                            ("angular", "angular"), ("圓柱滾子", "cylindrical"), ("cylindrical", "cylindrical")):
                if kw in low:
                    put("type", typ, lab)
                    break
        if tool == "oring":
            m = re.search(r"\b([PG]\d{1,3}A?)\b", text.upper())
            if m and m.group(1) in T.ORINGS:
                put("size", m.group(1), f"外購件 {part.part_number}")
        if tool == "oil_seal":
            m = re.search(r"\b(TCV|TC|SC)?\s*(\d+)\s*[x×X*]\s*(\d+)\s*[x×X*]\s*(\d+)", text)
            if m:
                lab = f"外購件 {part.part_number}"
                if m.group(1):
                    put("type", m.group(1), lab)
                put("d", float(m.group(2)), lab)
                put("bore", float(m.group(3)), lab)
                put("width", float(m.group(4)), lab)
        if tool == "bolt":
            m = re.search(r"\bM(\d{1,2})(?:\s*[X×*]\s*(\d+(?:\.\d+)?))?", text.upper())
            if m:
                sz = T.norm_size(f"M{m.group(1)}×{m.group(2)}") if m.group(2) else f"M{m.group(1)}"
                if sz not in T.ALL_THREADS:
                    sz = f"M{m.group(1)}"  # 長度（M12×40）或沒列的細牙：用粗牙
                if sz in T.ALL_THREADS:
                    put("size", sz, f"外購件 {part.part_number}")
            g = re.search(r"\b(4\.8|6\.8|8\.8|10\.9|12\.9|A2-70|A4-80)\b", text.upper())
            if g:
                put("grade", g.group(1), f"外購件 {part.part_number}")
    return {"values": vals, "fields": src}


STRENGTH_KEYS = ("yield_strength", "tensile_strength", "elastic_modulus", "shear_modulus")


def _material_fields(tool: str) -> list[tuple[str, str]]:
    """材料欄位與它帶入的強度欄位字首：material → ""、shaft_material → "shaft_"。"""
    return [(f["key"], f["key"][: -len("material")]) for f in TOOLS[tool]["fields"] if f["type"] == "material"]


def material_values(db: Session, code: str) -> dict:
    m = db.scalar(select(Material).where(Material.code == code))
    if m is None:
        fail(404, "找不到材料")
    return {k: getattr(m, k) for k in ("yield_strength", "tensile_strength", "elastic_modulus", "shear_modulus")}


def _current_source(db: Session, run: CalcRun) -> dict:
    keys = list((run.source or {}).get("fields", {}))
    if not keys:
        return {}
    vals = source_values(db, run.tool, run.document, run.part)["values"]
    # 使用者選材料（不是從料號帶入）時，材料強度跟著材料主檔
    for mf, prefix in _material_fields(run.tool):
        mat = (run.inputs or {}).get(mf)
        if mat and mf not in vals:
            m = db.scalar(select(Material).where(Material.code == mat))
            if m is not None:
                for k in STRENGTH_KEYS:
                    vals.setdefault(prefix + k, getattr(m, k))
    for k, ln in ((run.source or {}).get("links") or {}).items():
        src = db.get(CalcRun, ln.get("run_id"))
        vals[k] = _run_value(src, ln.get("key")) if src is not None else None
    return {k: vals.get(k) for k in keys}


def stale_fields(db: Session, run: CalcRun) -> list[dict]:
    """帶入欄位現在的值與紀錄不同的清單（料號參數或材料改了）。"""
    out = []
    for k, now in _current_source(db, run).items():
        old = (run.inputs or {}).get(k)
        try:
            same = now is not None and old is not None and abs(float(now) - float(old)) < 1e-9
        except (TypeError, ValueError):
            same = now == old
        if not same:
            out.append({"key": k, "label": _label(run.tool, k), "old": old, "new": now})
    return out


def _label(tool: str, key: str) -> str:
    return next((f["label"] for f in TOOLS[tool]["fields"] if f["key"] == key), key)


# ---------------------------------------------------------------- 計算紀錄


def _next_number(db: Session) -> str:
    prefix = f"MC-{date.today().year}-"
    last = db.scalar(select(func.max(CalcRun.number)).where(CalcRun.number.like(prefix + "%")))
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{n:04d}"


def _targets(db: Session, data: dict) -> tuple[Document | None, PurchasedPart | None]:
    doc = part = None
    if data.get("document_id"):
        doc = db.get(Document, data["document_id"])
        if doc is None:
            fail(404, "找不到計算對象文件")
        if doc.doc_type == DocType.calculation:
            fail(422, "計算對象要選零件或組立文件，不是計算書")
    if data.get("part_id"):
        part = db.get(PurchasedPart, data["part_id"])
        if part is None:
            fail(404, "找不到外購件")
    return doc, part


def _apply(run: CalcRun, res: dict) -> None:
    run.inputs, run.outputs, run.checks, run.ok = res["inputs"], res["outputs"], res["checks"], res["ok"]
    run.source = {**(run.source or {}), "notes": res["notes"], "extra": res["extra"]}


def save_run(db: Session, user: User, data: dict, run: CalcRun | None = None) -> CalcRun:
    _editor(user)
    tool = data.get("tool") or (run.tool if run else None)
    if tool not in TOOLS:
        fail(422, "不認得的計算工具")
    doc, part = _targets(db, data)
    res = compute(db, tool, data.get("inputs") or {})
    new = run is None
    if new:
        run = CalcRun(number=_next_number(db), tool=tool, created_by_id=user.id)
        db.add(run)
    run.title = (data.get("title") or "").strip()[:200] or TOOLS[tool]["label"]
    run.note = (data.get("note") or "").strip()
    run.document_id, run.part_id = (doc.id if doc else None), (part.id if part else None)
    run.document, run.part = doc, part
    run.updated_by_id = user.id
    # 帶入欄位：前端送來哪些欄位是從料號或外購件帶入的；材料欄位跟著材料主檔
    fields = [k for k in (data.get("source_fields") or []) if any(f["key"] == k for f in TOOLS[tool]["fields"])]
    for mf, prefix in _material_fields(tool):
        if (data.get("inputs") or {}).get(mf):
            fields += [prefix + k for k in STRENGTH_KEYS if any(f["key"] == prefix + k for f in TOOLS[tool]["fields"]) and prefix + k not in fields]
    links = {}
    for k, ln in (data.get("source_links") or {}).items():
        if not any(f["key"] == k for f in TOOLS[tool]["fields"]) or not isinstance(ln, dict):
            continue
        src = db.get(CalcRun, ln.get("run_id"))
        if src is None or RUN_LINKS.get(tool, {}).get(src.tool, {}).get(k) != ln.get("key"):
            fail(422, "帶入來源的計算紀錄不正確")
        if run is not None and src.id == run.id:
            fail(422, "不能從自己帶入")
        links[k] = {"run_id": src.id, "key": ln["key"], "number": src.number}
        if k not in fields:
            fields.append(k)
    run.source = {"fields": {k: True for k in fields}, "links": links}
    _apply(run, res)
    db.flush()
    audit.log(db, user, "mech_calc_create" if new else "mech_calc_update", "calc_run", run.id, number=run.number, tool=tool, ok=run.ok)
    return run


def recheck(db: Session, user: User, run: CalcRun) -> dict:
    """用目前的料號參數與材料數值重新計算；回傳前後判定差異。"""
    _editor(user)
    before = {c["name"]: c for c in run.checks or []}
    inputs = dict(run.inputs or {})
    inputs.update({k: v for k, v in _current_source(db, run).items() if v is not None})
    res = compute(db, run.tool, inputs)
    src = dict(run.source or {})
    _apply(run, res)
    run.source = {**run.source, "fields": src.get("fields", {})}
    run.updated_by_id = user.id
    run.updated_at = utcnow()
    audit.log(db, user, "mech_calc_update", "calc_run", run.id, number=run.number, recheck=True, ok=run.ok)
    return {c["name"]: {"before": before.get(c["name"], {}).get("value"), "after": c["value"]} for c in run.checks}


def copy_run(db: Session, user: User, run: CalcRun) -> CalcRun:
    return save_run(db, user, {"tool": run.tool, "title": f"{run.title}（複製）", "inputs": run.inputs, "note": run.note,
                               "document_id": run.document_id, "part_id": run.part_id,
                               "source_fields": list((run.source or {}).get("fields", {})),
                               "source_links": (run.source or {}).get("links") or {}})


def delete_run(db: Session, user: User, run: CalcRun) -> None:
    _editor(user)
    if user.role != Role.admin and run.created_by_id != user.id:
        fail(403, "只有建立人或管理員可以刪除計算紀錄")
    audit.log(db, user, "mech_calc_delete", "calc_run", run.id, number=run.number)
    from app.services import calc_packs

    calc_packs.forget_run(db, run)
    # 其他紀錄從這筆帶入的欄位改成手動值（不再追蹤）
    for other in db.scalars(select(CalcRun).where(CalcRun.tool.in_(list(RUN_LINKS)), CalcRun.id != run.id)).all():
        links = dict((other.source or {}).get("links") or {})
        gone = [k for k, ln in links.items() if ln.get("run_id") == run.id]
        if gone:
            fields = {k: v for k, v in ((other.source or {}).get("fields") or {}).items() if k not in gone}
            other.source = {**other.source, "fields": fields, "links": {k: v for k, v in links.items() if k not in gone}}
    db.delete(run)


def load(db: Session, rid: int) -> CalcRun:
    run = db.scalar(select(CalcRun).where(CalcRun.id == rid).options(
        selectinload(CalcRun.document), selectinload(CalcRun.part), selectinload(CalcRun.calc_document),
        selectinload(CalcRun.created_by), selectinload(CalcRun.updated_by)))
    if run is None:
        fail(404, "找不到計算紀錄")
    return run


def _doc(d: Document | None) -> dict | None:
    return {"id": d.id, "full_number": d.full_number, "title": d.title, "state": d.state.value} if d else None


def run_out(db: Session, run: CalcRun, detail: bool = True) -> dict:
    stale = stale_fields(db, run)
    o = {
        "id": run.id, "number": run.number, "tool": run.tool, "tool_label": TOOLS[run.tool]["label"], "title": run.title,
        "ok": run.ok, "ng": [c["name"] for c in run.checks or [] if not c["ok"]], "document": _doc(run.document),
        "part": {"id": run.part.id, "part_number": run.part.part_number, "name": run.part.name} if run.part else None,
        "calc_document": _doc(run.calc_document), "stale": bool(stale), "note": run.note,
        "created_by": run.created_by.display_name if run.created_by else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
    if detail:
        o.update({"inputs": run.inputs, "outputs": run.outputs, "checks": run.checks, "stale_fields": stale,
                  "source_fields": list((run.source or {}).get("fields", {})), "source_links": (run.source or {}).get("links") or {},
                  "notes": (run.source or {}).get("notes", []),
                  "extra": (run.source or {}).get("extra", {})})
        from app.services import calc_packs

        o["packs"] = calc_packs.packs_of_run(db, run.id)
    return o


def search(db: Session, *, tool: str = "", document_id: int | None = None, ng: bool = False, stale: bool = False, q: str = "") -> list[dict]:
    stmt = select(CalcRun).order_by(CalcRun.id.desc()).options(
        selectinload(CalcRun.document), selectinload(CalcRun.part), selectinload(CalcRun.calc_document), selectinload(CalcRun.created_by))
    if tool:
        stmt = stmt.where(CalcRun.tool == tool)
    if document_id:
        stmt = stmt.where(CalcRun.document_id == document_id)
    if ng:
        stmt = stmt.where(CalcRun.ok.is_(False))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(CalcRun.number.ilike(like) | CalcRun.title.ilike(like))
    rows = [run_out(db, r, detail=False) for r in db.scalars(stmt).all()]
    return [r for r in rows if r["stale"]] if stale else rows


# ---------------------------------------------------------------- 寫入 P34 計算書


def to_calc(db: Session, user: User, run: CalcRun, calc_document_id: int | None = None, new: dict | None = None) -> Document:
    """判定項目寫入計算書的關鍵結果（名稱前綴紀錄編號，重寫時取代同編號的項目）；有計算對象時建立關聯。
    new={doc_number, title}：以這筆計算的 Excel 建立新的計算書文件。"""
    from app.models import CalcLink
    from app.services import calcs, versioning

    _editor(user)
    if calc_document_id:
        calc = db.get(Document, calc_document_id)
        if calc is None:
            fail(404, "找不到計算書")
        if calc.doc_type != DocType.calculation:
            fail(422, "請選「計算書」類型的文件")
    else:
        title = ((new or {}).get("title") or "").strip() or f"{run.title}計算書"
        upload = _upload(export_run(run), f"{run.number}.xlsx")
        calc = versioning.create_document(db, user, title=title[:255], doc_type=DocType.calculation, upload=upload,
                                          doc_number=(new or {}).get("doc_number") or None,
                                          description=f"由機構計算 {run.number} 建立")
    if calc.state != DocState.in_work:
        fail(409, "計算書已發行或審核中，請先開新版次再寫入")
    sheet = calcs.get_sheet(db, calc)
    prefix = f"{run.number} "
    old = [r for r in (sheet.results if sheet else []) if not str(r.get("name", "")).startswith(prefix)]
    rows = old + [{"name": f"{prefix}{c['name']}"[:100], "value": c["value"], "unit": c["unit"], "criterion": c["criterion"],
                   "limit": c["limit"]} for c in run.checks or []]
    summary = (sheet.summary if sheet and sheet.summary else "") or f"{TOOLS[run.tool]['label']}（{TOOLS[run.tool]['standard']}）"
    kind = sheet.kind if sheet and sheet.kind != "other" else CALC_KIND[run.tool]
    calcs.save_sheet(db, calc, user, {"kind": kind, "summary": summary, "results": rows})
    if run.document is not None and not db.scalar(select(CalcLink.id).where(CalcLink.calc_document_id == calc.id,
                                                                            CalcLink.target_document_id == run.document_id)):
        calcs.add_link(db, calc, run.document, user, note=f"機構計算 {run.number}")
    run.calc_document_id, run.calc_document = calc.id, calc
    audit.log(db, user, "mech_calc_to_calc", "calc_run", run.id, number=run.number, calc=calc.full_number)
    return calc


def _upload(content: bytes, filename: str):
    from app.config import get_settings
    from app.services.versioning import Upload
    from app.storage import spool_upload

    path, sha, size = spool_upload(io.BytesIO(content), get_settings().max_upload_mb * 1024 * 1024)
    return Upload(path=path, sha256=sha, size=size, filename=filename,
                  content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def for_document(db: Session, doc: Document) -> list[dict]:
    return search(db, document_id=doc.id)


# ---------------------------------------------------------------- 匯出


def _fmt(v):
    return "" if v is None else v


def export_run(run: CalcRun) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    t = TOOLS[run.tool]
    wb = Workbook()
    ws = wb.active
    ws.title = "計算"
    bold = Font(bold=True)
    ws.append([f"{run.number} {run.title}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"{t['label']}｜{t['standard']}"])
    ws.append([])
    ws.append(["輸入", "數值", "單位"])
    for c in ws[ws.max_row]:
        c.font = bold
    for f in t["fields"]:
        v = (run.inputs or {}).get(f["key"])
        if v in (None, ""):
            continue
        label = next((o["label"] for o in f["options"] if str(o["value"]) == str(v)), v) if f["options"] else v
        ws.append([f["label"], label, f["unit"]])
    ws.append([])
    ws.append(["中間值", "數值", "單位", "公式"])
    for c in ws[ws.max_row]:
        c.font = bold
    for o in run.outputs or []:
        ws.append([o["label"], _fmt(o["value"]), o["unit"], o["formula"]])
    ws.append([])
    ws.append(["判定", "數值", "單位", "判定", "限值", "結果", "說明"])
    for c in ws[ws.max_row]:
        c.font = bold
    for c in run.checks or []:
        ws.append([c["name"], c["value"], c["unit"], c["criterion"], c["limit"], "合格" if c["ok"] else "不合格", c.get("note", "")])
    for n in (run.source or {}).get("notes", []):
        ws.append(["注意", n])
    for col, w in zip("ABCDEFG", (24, 14, 10, 40, 10, 8, 30)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_list(rows: list[dict]) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    _sheet(wb, "機構計算紀錄", ["編號", "工具", "標題", "計算對象", "外購件", "結果", "不合格項目", "需重新計算", "計算書", "建立人", "更新"],
           [[r["number"], r["tool_label"], r["title"], r["document"]["full_number"] if r["document"] else "",
             r["part"]["part_number"] if r["part"] else "", "合格" if r["ok"] else "不合格", "、".join(r["ng"]),
             "是" if r["stale"] else "", r["calc_document"]["full_number"] if r["calc_document"] else "", r["created_by"] or "",
             (r["updated_at"] or "")[:10]] for r in rows],
           [14, 14, 24, 18, 16, 8, 30, 10, 16, 10, 12], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
