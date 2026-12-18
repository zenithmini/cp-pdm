"""凸輪運動曲線（P59）：無因次曲線 S(T)，T、S 都是 0～1。

V = dS/dT、A = d²S/dT²、J = d³S/dT³。多項式、擺線、簡諧用解析式；修正正弦、修正梯形、修正等速
由分段加速度形狀數值積分後正規化到 S(1)=1。
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

N_SAMPLES = 2001
CURVES = {
    "ms": "修正正弦 MS",
    "mt": "修正梯形 MT",
    "mcv": "修正等速 MCV",
    "poly345": "3-4-5 多項式",
    "poly4567": "4-5-6-7 多項式",
    "cycloidal": "擺線",
    "harmonic": "簡諧",
}
# 端點加速度不連續（躍度無限大）的曲線
INFINITE_JERK = {"harmonic"}


def _accel_shape(curve: str, t: np.ndarray, cv: float) -> np.ndarray:
    """分段加速度形狀（未正規化）。"""
    a = np.zeros_like(t)
    if curve == "ms":
        m1 = t <= 1 / 8
        m3 = t >= 7 / 8
        m2 = ~m1 & ~m3
        a[m1] = np.sin(4 * np.pi * t[m1])
        a[m2] = np.cos(4 * np.pi / 3 * (t[m2] - 1 / 8))
        a[m3] = -np.sin(4 * np.pi * (1 - t[m3]))
    elif curve == "mt":
        seg = [(0, 1 / 8, lambda u: np.sin(4 * np.pi * u)), (1 / 8, 3 / 8, lambda u: np.ones_like(u)),
               (3 / 8, 5 / 8, lambda u: np.cos(4 * np.pi * (u - 3 / 8))), (5 / 8, 7 / 8, lambda u: -np.ones_like(u)),
               (7 / 8, 1.0 + 1e-12, lambda u: -np.sin(4 * np.pi * (1 - u)))]
        for lo, hi, f in seg:
            m = (t >= lo) & (t < hi)
            a[m] = f(t[m])
    elif curve == "mcv":
        # 加速段長 p = (1 − 等速比例)/2；段內用修正正弦前半（1/4 正弦上升、3/4 餘弦下降）
        p = (1 - cv) / 2

        def half(u):
            out = np.where(u <= 0.25, np.sin(2 * np.pi * u), np.cos(2 * np.pi / 3 * (u - 0.25)))
            return np.where((u >= 0) & (u <= 1), out, 0.0)

        # 減速段：與加速段點對稱
        a = half(t / p) - half((1 - t) / p)
    else:
        raise ValueError(curve)
    return a


def _integrate(y: np.ndarray, t: np.ndarray) -> np.ndarray:
    out = np.zeros_like(y)
    out[1:] = np.cumsum((y[1:] + y[:-1]) / 2 * np.diff(t))
    return out


@lru_cache(maxsize=64)
def _sample(curve: str, n: int, cv: float):
    t = np.linspace(0.0, 1.0, n)
    pi = math.pi
    if curve == "poly345":
        s = 10 * t**3 - 15 * t**4 + 6 * t**5
        v = 30 * t**2 - 60 * t**3 + 30 * t**4
        a = 60 * t - 180 * t**2 + 120 * t**3
        j = 60 - 360 * t + 360 * t**2
    elif curve == "poly4567":
        s = 35 * t**4 - 84 * t**5 + 70 * t**6 - 20 * t**7
        v = 140 * t**3 - 420 * t**4 + 420 * t**5 - 140 * t**6
        a = 420 * t**2 - 1680 * t**3 + 2100 * t**4 - 840 * t**5
        j = 840 * t - 5040 * t**2 + 8400 * t**3 - 4200 * t**4
    elif curve == "cycloidal":
        s = t - np.sin(2 * pi * t) / (2 * pi)
        v = 1 - np.cos(2 * pi * t)
        a = 2 * pi * np.sin(2 * pi * t)
        j = 4 * pi**2 * np.cos(2 * pi * t)
    elif curve == "harmonic":
        s = (1 - np.cos(pi * t)) / 2
        v = pi / 2 * np.sin(pi * t)
        a = pi**2 / 2 * np.cos(pi * t)
        j = -(pi**3) / 2 * np.sin(pi * t)
    elif curve in ("ms", "mt", "mcv"):
        a0 = _accel_shape(curve, t, cv)
        v0 = _integrate(a0, t)
        s0 = _integrate(v0, t)
        k = 1.0 / s0[-1]
        a, v, s = a0 * k, v0 * k, s0 * k
        j = np.gradient(a, t)
    else:
        raise ValueError(curve)
    for arr in (s, v, a, j):
        arr.setflags(write=False)
    return t, s, v, a, j


def sample(curve: str, n: int = N_SAMPLES, cv: float = 0.5) -> dict:
    if curve not in CURVES:
        raise ValueError(curve)
    cv = round(float(cv), 4) if curve == "mcv" else 0.5
    t, s, v, a, j = _sample(curve, n, cv)
    return {"curve": curve, "label": CURVES[curve], "t": t, "s": s, "v": v, "a": a, "j": j,
            "vm": float(np.max(np.abs(v))), "am": float(np.max(np.abs(a))),
            "jm": None if curve in INFINITE_JERK else float(np.max(np.abs(j))),
            "avm": float(np.max(np.abs(a * v)))}


def evaluate(curve: str, tt: np.ndarray, cv: float = 0.5) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """在任意 T（0～1）求 S、V、A、J（用 2001 點取樣內插）。"""
    d = sample(curve, cv=cv)
    tt = np.clip(tt, 0.0, 1.0)
    return tuple(np.interp(tt, d["t"], d[k]) for k in ("s", "v", "a", "j"))


def compare(cv: float = 0.5) -> list[dict]:
    rows = []
    for k in CURVES:
        d = sample(k, cv=cv)
        rows.append({"key": k, "label": d["label"] + (f"（等速 {cv:g}）" if k == "mcv" else ""),
                     "vm": round(d["vm"], 3), "am": round(d["am"], 3),
                     "jm": None if d["jm"] is None else round(d["jm"], 2), "avm": round(d["avm"], 3)})
    return rows


def dimless_accel(cv: float = 0.5, points: int = 101) -> dict:
    """各曲線的無因次加速度（前端疊圖比較用）。"""
    tt = np.linspace(0, 1, points)
    return {k: [round(float(x), 4) for x in evaluate(k, tt, cv)[2]] for k in CURVES}
