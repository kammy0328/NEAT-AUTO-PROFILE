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
THRESH = {"nr": 0.86, "prep": 0.86, "auto": 0.80, "cancel": 0.80, "smallarea": 0.86, "n01": 0.85}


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


def node01(gray: np.ndarray, tmpl: np.ndarray, k: float = 1.0, offset=(0, 0)) -> Box | None:
    """노드 에디터의 '01' 노드 번호. 숫자 위에 노드 특유의 밝은 줄(썸네일 아래 바)이 있는 것만 인정."""
    for b in find_all(gray, tmpl, THRESH["n01"], offset):
        x, y = b.x - offset[0], b.y - offset[1]
        bar_y, dark_y = y - round(7 * k), y - round(9 * k)
        x1, x2 = max(0, x - round(8 * k)), min(gray.shape[1], x + round(30 * k))
        if bar_y < 0 or dark_y < 0 or x2 <= x1:
            continue
        bar = float(gray[bar_y, x1:x2].mean())
        dark = float(gray[dark_y, x1:x2].mean())
        if 110 <= bar <= 220 and dark < 30:
            return b
    return None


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
