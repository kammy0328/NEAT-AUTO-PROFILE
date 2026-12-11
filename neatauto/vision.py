"""화면 캡처와 이미지 찾기 (OpenCV 정규화 상관).

템플릿은 4K · 배율 200% 화면에서 뜬 회색조 PNG 다. 다른 배율이면 그 비율로 줄이거나 키워서 찾는다.
정규화 상관(TM_CCOEFF_NORMED)이라 배경 격자선 · 밝기가 조금 달라도 찾는다.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

import cv2
import numpy as np

BASE_DPI = 192  # 템플릿을 뜬 화면 배율 (200%)

# 이름: 통과 점수
THRESH = {"nr": 0.86, "prep": 0.86, "auto": 0.80, "cancel": 0.80, "smallarea": 0.86, "continue": 0.86, "settings": 0.8}


def resource_dir() -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "templates") if getattr(sys, "_MEIPASS", None) else os.path.join(base, "templates")


@dataclass
class Box:
    x: int
    y: int
    w: int
    h: int
    score: float

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


class Templates:
    def __init__(self, folder: str | None = None):
        self.folder = folder or resource_dir()
        self._raw: dict[str, np.ndarray] = {}
        self._scaled: dict[tuple[str, int], np.ndarray] = {}

    def raw(self, name: str) -> np.ndarray:
        if name not in self._raw:
            path = os.path.join(self.folder, name + ".png")
            img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
            if img is None:
                raise FileNotFoundError(path)
            self._raw[name] = img
        return self._raw[name]

    def get(self, name: str, dpi: int = BASE_DPI) -> np.ndarray:
        key = (name, int(dpi))
        if key not in self._scaled:
            t = self.raw(name)
            k = dpi / BASE_DPI
            if abs(k - 1) > 0.01:
                t = cv2.resize(t, (max(4, round(t.shape[1] * k)), max(4, round(t.shape[0] * k))),
                               interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
            self._scaled[key] = t
        return self._scaled[key]


def find(gray: np.ndarray, tmpl: np.ndarray, thresh: float, offset=(0, 0)) -> Box | None:
    """gray 안에서 tmpl 과 가장 잘 맞는 곳. 점수가 thresh 미만이면 None. offset 은 gray 의 화면 좌표."""
    if gray is None or gray.shape[0] < tmpl.shape[0] or gray.shape[1] < tmpl.shape[1]:
        return None
    r = cv2.matchTemplate(gray, tmpl, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(r)
    if not np.isfinite(mx) or mx < thresh:
        return None
    return Box(loc[0] + offset[0], loc[1] + offset[1], tmpl.shape[1], tmpl.shape[0], float(mx))


def find_all(gray: np.ndarray, tmpl: np.ndarray, thresh: float, offset=(0, 0), limit: int = 20) -> list[Box]:
    """점수가 thresh 이상인 곳 전부 (겹치는 건 하나로). 점수 높은 순."""
    if gray is None or gray.shape[0] < tmpl.shape[0] or gray.shape[1] < tmpl.shape[1]:
        return []
    r = cv2.matchTemplate(gray, tmpl, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(r >= thresh)
    order = np.argsort(-r[ys, xs])
    out: list[Box] = []
    gap = max(tmpl.shape) // 2
    for i in order:
        x, y = int(xs[i]), int(ys[i])
        if any(abs(x - b.x + offset[0]) < gap and abs(y - b.y + offset[1]) < gap for b in out):
            continue
        out.append(Box(x + offset[0], y + offset[1], tmpl.shape[1], tmpl.shape[0], float(r[y, x])))
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 노드 그래프 (첫 노드 찾기)
def _blobs(mask: np.ndarray, kk: float) -> list[dict]:
    n, _, st, cen = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    out = []
    lo, hi = 25 * kk * kk, 260 * kk * kk
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if lo <= a <= hi and 5 * kk <= w <= 20 * kk and 5 * kk <= h <= 20 * kk:
            out.append({"x": int(x), "y": int(y), "w": int(w), "h": int(h), "cx": float(cen[i][0]),
                        "cy": float(cen[i][1]), "fill": a / float(w * h)})
    return out


def line_cover(gray: np.ndarray, p, q, r: int = 3, thr: int = 80) -> float:
    """p→q 직선을 따라 밝은 선(노드 연결선)이 이어진 비율 (양 끝 일부 제외)."""
    n = max(20, int(np.hypot(q[0] - p[0], q[1] - p[1]) / 4))
    hits = tot = 0
    for i in range(int(n * 0.08), int(n * 0.92)):
        x = p[0] + (q[0] - p[0]) * i / n
        y = p[1] + (q[1] - p[1]) * i / n
        xi, yi = int(round(x)), int(round(y))
        if yi - r < 0 or xi - r < 0 or yi + r >= gray.shape[0] or xi + r >= gray.shape[1]:
            continue
        tot += 1
        hits += gray[yi - r:yi + r + 1, xi - r:xi + r + 1].max() > thr
    return hits / tot if tot else 0.0


def node_inputs(bgr: np.ndarray, k: float = 1.0) -> list[dict]:
    """노드 입력 = 초록 삼각형 + 바로 아래(약 43px) 파란 삼각형."""
    b, g, r = (bgr[..., i].astype(np.int16) for i in range(3))
    green = (g > 150) & (r < 175) & (b < 100) & (g - r > 40)
    blue = (b > 180) & (g > 110) & (r < 120) & (b - r > 80)
    gb, bb = _blobs(green, k), _blobs(blue, k)
    out = []
    for G in gb:
        if G["fill"] > 0.75:                       # 사각형(출력) · 원(소스/출력 점)은 제외, 삼각형만
            continue
        for B in bb:
            if abs(B["cx"] - G["cx"]) < 6 * k and 30 * k < B["cy"] - G["cy"] < 58 * k and B["fill"] <= 0.75:
                out.append(G)
                break
    return out


def first_node(bgr: np.ndarray, k: float = 1.0, offset=(0, 0)):
    """소스(왼쪽 초록 점)에서 연결선이 이어진 노드 입력을 찾아, 그 노드 썸네일 가운데(화면 좌표)를 돌려준다.
    연결을 확인하지 못하면 가장 왼쪽 노드. 노드가 없으면 None.  반환: (x, y, '연결'|'왼쪽', 노드 수)"""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    inputs = node_inputs(bgr, k)
    if not inputs:
        return None
    b, g, r = (bgr[..., i].astype(np.int16) for i in range(3))
    green = (g > 150) & (r < 175) & (b < 100) & (g - r > 40)
    # 원(소스 · 최종 출력 점): 삼각형(~0.55)보다 차 있고 사각형(노드 출력, ~1.0)보다 덜 찬 것
    dots = [d for d in _blobs(green, k) if 0.6 < d["fill"] < 0.93 and d["w"] <= 14 * k
            and not any(abs(d["cx"] - i["cx"]) < 4 and abs(d["cy"] - i["cy"]) < 4 for i in inputs)]
    best = None
    for d in dots:
        for i in inputs:
            tip = (i["x"] - 1, i["cy"])
            if tip[0] <= d["cx"]:                      # 소스는 입력보다 왼쪽에 있다
                continue
            start = (d["x"] + d["w"] + 3 * k, d["cy"])     # 연결선은 점의 오른쪽 끝에서 나간다
            if np.hypot(tip[0] - start[0], tip[1] - start[1]) < 30 * k:
                continue
            c = line_cover(gray, start, tip, max(2, round(3 * k)))
            if c >= 0.85 and (best is None or c > best[0]):
                best = (c, i)
    how = "연결"
    if best is None:
        i = min(inputs, key=lambda e: (e["cx"], e["cy"]))
        how = "왼쪽"
    else:
        i = best[1]
    x = i["cx"] + 71 * k + offset[0]
    y = i["cy"] + 4 * k + offset[1]
    return int(round(x)), int(round(y)), how, len(inputs)


def max_bright(gray: np.ndarray) -> int:
    return int(gray.max()) if gray is not None and gray.size else 0


class Screen:
    """mss 화면 캡처. 한 스레드에서만 쓴다 (mss 객체는 스레드 간 공유 불가)."""

    def __init__(self):
        import mss  # Windows 에서만 실제 사용
        self._sct = mss.mss()

    def gray(self, x: int, y: int, w: int, h: int) -> np.ndarray:
        if w <= 0 or h <= 0:
            return np.zeros((1, 1), np.uint8)
        shot = self._sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
        return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2GRAY)

    def bgr(self, x: int, y: int, w: int, h: int) -> np.ndarray:
        shot = self._sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
        return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)

    def small(self, x: int, y: int, w: int, h: int, sw: int = 480) -> np.ndarray:
        """창 전체를 작게 줄인 회색조 (변화 감지용)."""
        g = self.gray(x, y, w, h)
        sh = max(1, round(g.shape[0] * sw / max(1, g.shape[1])))
        return cv2.resize(g, (sw, sh), interpolation=cv2.INTER_AREA)
