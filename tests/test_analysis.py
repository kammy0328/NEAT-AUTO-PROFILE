import numpy as np
import pytest

from neatauto import analysis
from neatauto.analysis import Job, analyze, choose, noise_sigma

av = pytest.importorskip("av")


def _write(path, frames, fps=24):
    """frames: 0..1 회색조 (H, W) 목록 → ProRes 파일."""
    with av.open(str(path), "w") as c:
        s = c.add_stream("prores_ks", rate=fps)
        s.width, s.height = frames[0].shape[1], frames[0].shape[0]
        s.pix_fmt = "yuv422p10le"
        for g in frames:
            rgb = (np.clip(g, 0, 1) * 255).astype(np.uint8)
            rgb = np.repeat(rgb[..., None], 3, axis=2)
            fr = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for p in s.encode(fr):
                c.mux(p)
        for p in s.encode():
            c.mux(p)


def _frame(rng, level, sigma, h=180, w=320):
    base = np.full((h, w), level, np.float32)
    base[:, : w // 3] *= 0.7                       # 화면 안에 밝기 차이 조금
    return base + rng.normal(0, sigma, (h, w)).astype(np.float32)


def test_noise_sigma_tracks_noise():
    rng = np.random.default_rng(0)
    a = noise_sigma(_frame(rng, 0.5, 0.01))
    b = noise_sigma(_frame(rng, 0.5, 0.04))
    assert b > a * 2.5


def test_fade_in_picks_bright_noisy_part(tmp_path):
    rng = np.random.default_rng(1)
    frames = []
    for i in range(48):
        if i < 16:                                     # 페이드 인: 어두운 구간은 노이즈가 커 보여도 제외돼야 함
            frames.append(_frame(rng, 0.03 + 0.47 * i / 16, 0.06 if i < 12 else 0.015))
        elif 30 <= i < 40:                             # 밝아진 뒤 노이즈가 가장 많은 구간
            frames.append(_frame(rng, 0.5, 0.045))
        else:
            frames.append(_frame(rng, 0.5, 0.015))
    p = tmp_path / "fade.mov"
    _write(p, frames)
    r = analyze(Job("a", str(p), left=0, dur=48, fps=24))
    assert r.ok and not r.black
    assert 30 <= r.best < 40, r.detail


def test_black_clip_is_skipped(tmp_path):
    rng = np.random.default_rng(2)
    p = tmp_path / "black.mov"
    _write(p, [_frame(rng, 0.004, 0.002) for _ in range(24)])
    r = analyze(Job("b", str(p), left=0, dur=24, fps=24))
    assert r.ok and r.black


def test_clip_uses_left_offset(tmp_path):
    """클립이 원본 파일 중간(left=20)부터일 때 그 구간 안에서 고른다."""
    rng = np.random.default_rng(3)
    frames = [_frame(rng, 0.5, 0.05) for _ in range(20)] + [_frame(rng, 0.5, 0.012) for _ in range(20)] \
        + [_frame(rng, 0.5, 0.04) for _ in range(8)]
    p = tmp_path / "offset.mov"
    _write(p, frames)
    r = analyze(Job("c", str(p), left=20, dur=28, fps=24))
    assert r.ok and r.best >= 20, r.detail                 # 클립 기준 +20 이후 = 원본 40 이후의 노이즈 구간


def test_choose_ignores_dark_frames():
    stats = [(0, 0.05, 0.2, 9.0), (10, 0.45, 0.9, 2.0), (20, 0.5, 0.9, 3.0)]
    assert choose(stats).best == 20


def test_missing_file_falls_back():
    r = analyze(Job("d", "Z:/nope.mov", left=0, dur=10, fps=24))
    assert not r.ok


def test_analyzer_get(tmp_path):
    rng = np.random.default_rng(4)
    p = tmp_path / "x.mov"
    _write(p, [_frame(rng, 0.5, 0.02) for _ in range(12)])
    an = analysis.Analyzer([Job("x", str(p), 0, 12, 24, "x")])
    r = an.get("x", 30)
    an.stop()
    assert r is not None and r.ok


def test_analyzer_only_reads_ahead_a_few(tmp_path):
    rng = np.random.default_rng(5)
    p = tmp_path / "y.mov"
    _write(p, [_frame(rng, 0.5, 0.02) for _ in range(12)])
    jobs = [Job(f"j{i}", str(p), 0, 12, 24, f"j{i}") for i in range(8)]
    an = analysis.Analyzer(jobs)
    import time
    time.sleep(2.0)
    done = set(an.results)
    an.stop()
    assert done <= {"j0", "j1", "j2"}                 # 지금(j0) + 다음 2개까지만
