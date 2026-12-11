"""클립 원본 프레임 분석: 검은 화면인지, Auto Profile 을 어느 프레임에서 할지.

- 원본 파일을 PyAV 로 직접 읽어 클립 구간에서 프레임 몇 장을 고르게 뽑는다.
- 모든 샘플이 거의 검으면 '검은 화면' → 건너뜀.
- 아니면 충분히 밝은 프레임(가장 밝은 샘플의 80% 이상) 중에서 노이즈가 가장 큰 프레임.
  페이드 인 · 조명 변화가 있어도 밝아진 뒤의 노이즈 기준으로 고른다.
다빈치 API 와 무관한 순수 계산이라 백그라운드 스레드에서 다음 클립을 미리 분석한다.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

import cv2
import numpy as np

log = logging.getLogger("neatauto")

SAMPLES = 8
BLACK_MEAN = 0.03          # 모든 샘플의 평균 밝기가 이보다 낮고
BLACK_P99 = 0.08           # 밝은 부분(99%)도 이보다 낮으면 검은 화면
BRIGHT_RATIO = 0.8         # 가장 밝은 샘플 대비 이 비율 이상인 프레임만 후보


@dataclass
class Job:
    iid: str
    path: str
    left: int              # 원본 파일에서 클립이 시작하는 프레임 (0 부터)
    dur: int               # 클립 길이 (프레임)
    fps: float
    name: str = ""
    src_len: int = 0       # 원본에서 쓰는 길이 (속도 변경이면 dur 과 다름)


@dataclass
class Result:
    ok: bool                                   # 분석 성공 여부 (실패하면 지금 프레임 그대로 진행)
    black: bool = False
    best: int | None = None                    # 클립 시작 기준 프레임 (Auto Profile 할 곳)
    detail: list = field(default_factory=list)  # (offset, 평균 밝기, p99, 노이즈)
    why: str = ""


# ---------------------------------------------------------------- 계산
def noise_sigma(g: np.ndarray, block: int = 64) -> float:
    """밝기 0..1 회색조 프레임의 노이즈 크기 (Immerkaer 방식을 블록별로, 평평한 블록 기준)."""
    m = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)
    r = np.abs(cv2.filter2D(g, cv2.CV_32F, m))
    h, w = g.shape
    hb, wb = h // block, w // block
    if hb == 0 or wb == 0:
        return float(r.mean() * np.sqrt(np.pi / 2) / 6)
    rb = r[:hb * block, :wb * block].reshape(hb, block, wb, block).mean(axis=(1, 3))
    mb = g[:hb * block, :wb * block].reshape(hb, block, wb, block).mean(axis=(1, 3))
    valid = (mb > 0.03) & (mb < 0.95)          # 완전히 검거나 하얗게 날아간 블록은 노이즈가 안 보임
    if not valid.any():
        return 0.0
    sig = rb[valid] * np.sqrt(np.pi / 2) / 6
    return float(np.percentile(sig, 30))       # 디테일 많은 블록 영향을 줄이려고 아래쪽 값


def frame_stats(g: np.ndarray) -> tuple[float, float, float]:
    return float(g.mean()), float(np.percentile(g, 99)), noise_sigma(g)


def choose(stats: list[tuple[int, float, float, float]]) -> Result:
    """stats: (offset, mean, p99, noise)."""
    if not stats:
        return Result(False, why="샘플 없음")
    if max(s[1] for s in stats) < BLACK_MEAN and max(s[2] for s in stats) < BLACK_P99:
        return Result(True, black=True, detail=stats)
    top = max(s[1] for s in stats)
    cands = [s for s in stats if s[1] >= top * BRIGHT_RATIO]
    best = max(cands, key=lambda s: s[3])
    return Result(True, best=best[0], detail=stats)


def sample_offsets(dur: int, n: int = SAMPLES) -> list[int]:
    n = max(1, min(n, dur))
    return sorted({min(dur - 1, int((i + 0.5) * dur / n)) for i in range(n)})


# ---------------------------------------------------------------- 디코딩
def read_gray(path: str, frames: list[int], fps: float):
    """원본에서 frames(파일 기준 프레임 번호) 를 읽어 0..1 회색조로. 순서대로 (frame, ndarray)."""
    import av  # PyAV (FFmpeg)
    out = []
    with av.open(path) as c:
        st = c.streams.video[0]
        st.thread_type = "AUTO"
        tb = float(st.time_base)
        rate = float(st.average_rate or st.guessed_rate or fps or 24)
        start = st.start_time or 0
        for f in frames:
            target = start + int(round(f / rate / tb))
            c.seek(target, stream=st, backward=True, any_frame=False)
            got = None
            for fr in c.decode(st):
                if fr.pts is None or fr.pts >= target - 1:
                    got = fr
                    break
            if got is None:
                continue
            arr = got.to_ndarray(format="gray16le").astype(np.float32) / 65535.0
            out.append((f, arr))
    return out


def analyze(job: Job) -> Result:
    if not job.path:
        return Result(False, why="원본 경로 없음")
    if job.dur < 1:
        return Result(False, why="길이 0")
    offs = sample_offsets(job.dur)
    ratio = (job.src_len / job.dur) if job.src_len and abs(job.src_len - job.dur) > 2 else 1.0  # 속도 변경
    src = {job.left + int(o * ratio): o for o in offs}
    try:
        frames = read_gray(job.path, sorted(src), job.fps)
    except Exception as e:  # noqa: BLE001
        return Result(False, why=f"원본 읽기 실패: {type(e).__name__}: {e}")
    stats = []
    for f, g in frames:
        m, p, n = frame_stats(g)
        stats.append((src.get(f, 0), round(m, 4), round(p, 4), round(n * 1000, 3)))
    if not stats:
        return Result(False, why="프레임을 읽지 못함")
    return choose(stats)


# ---------------------------------------------------------------- 미리 분석
class Analyzer:
    """지금 클립 바로 다음 몇 개만 미리 분석하는 백그라운드 스레드.
    너무 앞서 읽으면 NAS 대역폭을 다빈치(Neat 프레임 준비)와 나눠 써서 오히려 느려진다."""

    LOOKAHEAD = 2

    def __init__(self, jobs: list[Job]):
        self.order = [j.iid for j in jobs]
        self.jobs = {j.iid: j for j in jobs}
        self.results: dict[str, Result] = {}
        self._cur = 0
        self._busy: str | None = None
        self._cv = threading.Condition()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def stop(self):
        self._stop.set()
        with self._cv:
            self._cv.notify_all()

    def set_current(self, iid: str):
        """지금 처리 중인 클립을 알려준다 (그 다음부터 미리 읽음)."""
        with self._cv:
            if iid in self.jobs:
                self._cur = self.order.index(iid)
            self._cv.notify_all()

    def _next_job(self):
        for i in range(self._cur, min(len(self.order), self._cur + 1 + self.LOOKAHEAD)):
            iid = self.order[i]
            if iid not in self.results and iid != self._busy:
                return self.jobs[iid]
        return None

    def _loop(self):
        while not self._stop.is_set():
            with self._cv:
                j = self._next_job()
                if j is None:
                    self._cv.wait(timeout=1.0)
                    continue
                self._busy = j.iid
            r = analyze(j)
            with self._cv:
                self.results.setdefault(j.iid, r)
                self._busy = None
                self._cv.notify_all()
            log.info("분석 %s: %s", j.name, _fmt(r))

    def get(self, iid: str, timeout: float = 30.0) -> Result | None:
        """결과를 기다린다. 미리 분석 중이 아니면 지금 바로 분석."""
        import time
        self.set_current(iid)
        end = time.time() + timeout
        while time.time() < end:
            with self._cv:
                if iid in self.results:
                    return self.results[iid]
                busy = self._busy == iid
            if not busy:
                j = self.jobs.get(iid)
                if j is None:
                    return None
                r = analyze(j)
                with self._cv:
                    self.results.setdefault(iid, r)
                    self._cv.notify_all()
                log.info("분석 %s: %s", j.name, _fmt(r))
                return r
            time.sleep(0.05)
        return None


def _fmt(r: Result) -> str:
    if not r.ok:
        return f"실패 ({r.why})"
    if r.black:
        return "검은 화면"
    return f"프레임 +{r.best} (샘플: " + ", ".join(f"+{o} 밝기{m:.2f} 노이즈{n:.2f}" for o, m, p, n in r.detail) + ")"
