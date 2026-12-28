"""P107：回答的數字與型號核對。"""

import pytest

from app.services.ai.verify import check

SRC = [
    "滾齒凸輪轉台設計規範：從動滾子預壓量 0.010～0.015 mm，鎖附扭力 25 N·m（M8），表面硬度 HRC 58~62。\n"
    "軸承採 HR 30208 J 與 6205-ZZ，配合 25H7/g6。定位精度依 ISO 230-2:2014 量測，重複精度 ±3 arcsec。轉速 1,500 rpm，溫升 15℃。",
    "扭力表（單位 N·m）\nM10｜49\nM12｜86",
]


def texts(answer):
    return [x["text"] for x in check(answer, SRC)]


@pytest.mark.parametrize("answer", [
    "預壓量為 0.010~0.015 mm [1]，M8 鎖附 25 N·m。",
    "預壓 ０．０１０ mm，扭力 25Nm、25 N.m、25 N-m 都一樣。",
    "硬度 HRC58～62；軸承 HR30208J、6205ZZ、6205-ZZ；配合 25H7/g6。",
    "依 ISO 230-2:2014（ISO 230-2）量測，重複精度 ±3 角秒，轉速 1500 r/min，溫升 15 °C。",
    "M12 扭力是 86 N·m。",  # 單位寫在表頭
    "1. 先檢查 3 個螺栓\n2. 第 2 頁有說明，共 4 種方式 [1][2]",
    "",
])
def test_correct_values_not_flagged(answer):
    assert texts(answer) == []


@pytest.mark.parametrize("answer,wrong", [
    ("鎖附扭力 28 N·m", ["28 N·m"]),
    ("預壓量 0.020 mm，其餘 0.015 mm 正確", ["0.020 mm"]),
    ("預壓量 0.015 µm", ["0.015 µm"]),  # 單位錯
    ("重複精度 ±5 arcsec", ["±5 arcsec"]),
    ("硬度 HRC 60~65", ["HRC 60~65"]),
    ("軸承 6205-2RS 或 HL 30208 J", ["HL 30208", "6205-2RS"]),
    ("配合 25H8", ["25H8"]),
    ("依 ISO 230-2:2006 與 ISO 1101", ["ISO 230-2:2006", "ISO 1101"]),
    ("使用 M16 螺栓，扭力 210 N·m", ["M16", "210 N·m"]),
    ("換算為 2.55 kgf·m", ["2.55 kgf·m"]),
    ("公差 ±0.02", ["±0.02"]),
])
def test_wrong_values_flagged(answer, wrong):
    assert sorted(texts(answer)) == sorted(wrong)


def test_question_counts_as_source():
    assert check("你問的 32 mm 軸徑", SRC) and not check("你問的 32 mm 軸徑", [*SRC, "軸徑 32 mm 可以嗎"])


@pytest.mark.parametrize("dated", [
    "發行日 2026-12-28", "2026/12/28 14:30 發行", "2026.12.28", "民國 115/12/28", "115.12.28 修訂", "2026 年 12 月 28 日", "12月28日會議",
])
def test_dates_are_not_evidence(dated):
    """資料裡的日期不能讓剛好同數字的扭力、尺寸變成有出處；同一段的真正數值仍然算。"""
    src = [f"{dated}：扭力 25 N·m，比值 1:10，外徑 120 mm"]
    assert [x["text"] for x in check("扭力 28 N·m、12 mm、25 N·m、120 mm", src)] == ["28 N·m", "12 mm"]


def test_ratios_and_sizes_are_still_evidence():
    src = ["外形 100/12/90、減速比 1:90，表格（mm）｜12.5｜28"]
    assert check("寬 12 mm、長 100 mm、28 mm、12.5 mm", src) == []
