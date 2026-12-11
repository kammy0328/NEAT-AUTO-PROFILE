"""DaVinci Resolve 스크립팅 API.

여기서 쓰는 것: 지금 컬러 페이지에서 선택된 클립(GetCurrentVideoItem), 노드 라벨, 클립 수, 프로젝트 저장.
Neat 버튼은 API 로 누를 수 없어서 화면에서 찾아 클릭한다 (runner.py).
Resolve Studio + 환경설정 > 시스템 > 일반 > '외부 스크립트 사용: 로컬' 이 필요하다.
모든 호출은 작업 스레드 하나에서만 한다.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys


class ResolveError(Exception):
    pass


def frames_to_tc(frame: int, fps: float, drop: bool = False) -> str:
    base = int(round(fps)) or 24
    frame = int(frame)
    if drop and base in (30, 60):
        d = 2 if base == 30 else 4
        per10 = base * 600 - d * 9
        tens, rem = divmod(frame, per10)
        if rem >= d:
            frame += d * 9 * tens + d * ((rem - d) // (base * 60 - d))
        else:
            frame += d * 9 * tens
    ff = frame % base
    s = frame // base
    sep = ";" if drop and base in (30, 60) else ":"
    return f"{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}{sep}{ff:02d}"


_module = None


def _lib_candidates():
    env = os.environ.get("RESOLVE_SCRIPT_LIB")
    if env:
        yield env
    if sys.platform == "win32":
        for base in {os.environ.get("PROGRAMFILES", r"C:\Program Files"), r"C:\Program Files"}:
            yield os.path.join(base, "Blackmagic Design", "DaVinci Resolve", "fusionscript.dll")
    elif sys.platform == "darwin":
        yield "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
    else:
        yield "/opt/resolve/libs/Fusion/fusionscript.so"


def load_resolve():
    """실행 중인 Resolve 에 붙는다 (fusionscript 를 직접 올린다)."""
    global _module
    if _module is None:
        lib = next((p for p in _lib_candidates() if p and os.path.isfile(p)), None)
        if lib is None:
            raise ResolveError("DaVinci Resolve 설치 경로(fusionscript.dll)를 찾지 못했습니다.")
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(os.path.dirname(lib))
            except OSError:
                pass
        try:
            loader = importlib.machinery.ExtensionFileLoader("fusionscript", lib)
            spec = importlib.util.spec_from_loader("fusionscript", loader)
            mod = importlib.util.module_from_spec(spec)
            loader.exec_module(mod)
        except Exception as e:  # noqa: BLE001
            raise ResolveError(f"Resolve 스크립팅 모듈을 불러오지 못했습니다 ({type(e).__name__}).") from e
        _module = mod
    resolve = _module.scriptapp("Resolve")
    if resolve is None:
        raise ResolveError(
            "Resolve 에 연결하지 못했습니다.\n"
            "Resolve Studio 가 실행 중인지, 환경설정 > 시스템 > 일반 >\n"
            "'외부 스크립트 사용(External scripting using)' 이 '로컬(Local)' 인지 확인하세요.")
    return resolve


def _call(obj, name, *args, default=None):
    fn = getattr(obj, name, None) if obj is not None else None
    if fn is None:
        return default
    try:
        r = fn(*args)
    except Exception:  # noqa: BLE001
        return default
    return default if r is None else r


class ResolveLink:
    def __init__(self):
        self.resolve = None

    def connect(self):
        self.resolve = load_resolve()
        if not self.timeline():
            raise ResolveError("열려 있는 타임라인이 없습니다.")

    def project(self):
        pm = _call(self.resolve, "GetProjectManager")
        return _call(pm, "GetCurrentProject")

    def timeline(self):
        return _call(self.project(), "GetCurrentTimeline")

    def alive(self) -> bool:
        return _call(self.resolve, "GetProjectManager") is not None

    def ensure_color_page(self):
        if str(_call(self.resolve, "GetCurrentPage", default="")).lower() != "color":
            _call(self.resolve, "OpenPage", "color")

    def current_item(self):
        return _call(self.timeline(), "GetCurrentVideoItem")

    @staticmethod
    def item_id(item) -> str | None:
        if item is None:
            return None
        uid = _call(item, "GetUniqueId")
        if uid:
            return str(uid)
        return f"{_call(item, 'GetName', default='')}@{_call(item, 'GetStart', default='')}"

    @staticmethod
    def item_name(item) -> str:
        return str(_call(item, "GetName", default="") or "")

    @staticmethod
    def labels(item) -> list[str] | None:
        """노드 라벨 목록 (소문자). 읽을 수 없으면 None."""
        graph = _call(item, "GetNodeGraph")
        target = graph if graph else item
        n = _call(target, "GetNumNodes")
        if n is None:
            return None
        return [str(_call(target, "GetNodeLabel", i, default="") or "").strip().lower() for i in range(1, int(n) + 1)]

    @staticmethod
    def neat_nodes(item) -> list[int] | None:
        """Neat Video(Reduce Noise) 가 들어 있는 노드 번호들. 도구 목록을 못 읽는 버전이면 None."""
        graph = _call(item, "GetNodeGraph")
        n = _call(graph, "GetNumNodes")
        if not graph or n is None or not hasattr(graph, "GetToolsInNode"):
            return None
        out = []
        for i in range(1, int(n) + 1):
            tools = _call(graph, "GetToolsInNode", i, default=[]) or []
            names = " ".join(str(x).lower() for x in tools) if isinstance(tools, (list, tuple)) else ""
            if "reduce noise" in names or "neat" in names:
                out.append(i)
        return out

    @staticmethod
    def node_count(item) -> int | None:
        graph = _call(item, "GetNodeGraph")
        n = _call(graph if graph else item, "GetNumNodes")
        return int(n) if n is not None else None

    def analysis_jobs(self, first_iid=None) -> list:
        """클립 분석 작업 목록 (타임라인 순서, first_iid 클립부터)."""
        from .analysis import Job
        tl = self.timeline()
        project = self.project()
        tfps = _call(tl, "GetSetting", "timelineFrameRate") or _call(project, "GetSetting", "timelineFrameRate", default="24")
        try:
            tfps = float(tfps)
        except (TypeError, ValueError):
            tfps = 24.0
        rows = []
        for t in range(1, int(_call(tl, "GetTrackCount", "video", default=0) or 0) + 1):
            if _call(tl, "GetIsTrackEnabled", "video", t, default=True) is False:
                continue
            for item in (_call(tl, "GetItemListInTrack", "video", t, default=[]) or []):
                mpi = _call(item, "GetMediaPoolItem")
                if mpi is None:                              # 트랜지션 · 제너레이터 등
                    continue
                props = _call(mpi, "GetClipProperty", default={}) or {}
                path = str(props.get("File Path", "") or "")
                if not path:
                    continue
                try:
                    fps = float(props.get("FPS") or tfps)
                except (TypeError, ValueError):
                    fps = tfps
                dur = int(_call(item, "GetDuration", default=0) or 0)
                ss, se = _call(item, "GetSourceStartFrame"), _call(item, "GetSourceEndFrame")
                src_len = int(se) - int(ss) + 1 if ss is not None and se is not None else 0
                left = int(_call(item, "GetLeftOffset", default=0) or 0)
                rows.append((int(_call(item, "GetStart", default=0) or 0), -t, Job(
                    iid=self.item_id(item), path=path, left=left, dur=dur, fps=fps,
                    name=self.item_name(item), src_len=src_len)))
        rows.sort(key=lambda r: (r[0], r[1]))
        jobs = [r[2] for r in rows]
        if first_iid:
            idx = next((i for i, j in enumerate(jobs) if j.iid == first_iid), 0)
            jobs = jobs[idx:] + jobs[:idx]
        return jobs

    def clip_count(self) -> int:
        tl = self.timeline()
        total = 0
        for t in range(1, int(_call(tl, "GetTrackCount", "video", default=0) or 0) + 1):
            if _call(tl, "GetIsTrackEnabled", "video", t, default=True) is False:
                continue
            total += len(_call(tl, "GetItemListInTrack", "video", t, default=[]) or [])
        return total

    def items(self) -> list:
        """현재 타임라인의 켜진 비디오 트랙 클립 전부."""
        tl = self.timeline()
        out = []
        for t in range(1, int(_call(tl, "GetTrackCount", "video", default=0) or 0) + 1):
            if _call(tl, "GetIsTrackEnabled", "video", t, default=True) is False:
                continue
            out += list(_call(tl, "GetItemListInTrack", "video", t, default=[]) or [])
        return out

    def set_label_enabled(self, label: str, enabled: bool, progress=None) -> dict:
        """라벨이 label 인 노드를 모든 클립에서 켜거나 끈다 (대소문자 무시, 한 클립에 여러 개면 전부).
        Graph.SetNodeEnabled 는 Resolve 19 부터 있다."""
        want = label.strip().lower()
        items = self.items()
        res = {"changed": 0, "missing": 0, "failed": 0, "total": len(items)}
        for n, item in enumerate(items, 1):
            graph = _call(item, "GetNodeGraph")
            labels = self.labels(item) or []
            idx = [i + 1 for i, lb in enumerate(labels) if lb == want]
            if not idx:
                res["missing"] += 1
            elif not graph or not hasattr(graph, "SetNodeEnabled"):
                res["failed"] += 1
            else:
                ok = all(bool(_call(graph, "SetNodeEnabled", i, bool(enabled), default=False)) for i in idx)
                res["changed" if ok else "failed"] += 1
            if progress:
                progress(n, len(items))
        return res

    # ------------------------------------------------ 클립 컬러 (처리 표시)
    @staticmethod
    def clip_color(item) -> str:
        return str(_call(item, "GetClipColor", default="") or "")

    @staticmethod
    def set_clip_color(item, color: str) -> bool:
        return bool(_call(item, "SetClipColor", color, default=False))

    @staticmethod
    def clear_clip_color(item) -> bool:
        return bool(_call(item, "ClearClipColor", default=False))

    @staticmethod
    def item_start(item) -> int | None:
        s = _call(item, "GetStart")
        return int(s) if s is not None else None

    # ------------------------------------------------ 재시작 후 같은 자리로
    def context(self) -> dict:
        """프로젝트 이름 · 프로젝트 매니저 폴더 경로 · 타임라인 이름 (다빈치를 다시 켠 뒤 돌아오기용)."""
        pm = _call(self.resolve, "GetProjectManager")
        project = self.project()
        tl = self.timeline()
        path: list[str] = []
        for _ in range(30):                                   # 지금 폴더에서 루트까지 이름을 모은다
            name = str(_call(pm, "GetCurrentFolder", default="") or "")
            if not _call(pm, "GotoParentFolder", default=False):
                break
            path.insert(0, name)
        _call(pm, "GotoRootFolder")
        for name in path:                                     # 원래 폴더로 되돌아간다
            _call(pm, "OpenFolder", name)
        return {"project": str(_call(project, "GetName", default="") or ""), "folders": path,
                "timeline": str(_call(tl, "GetName", default="") or "")}

    def reopen(self, ctx: dict):
        pm = _call(self.resolve, "GetProjectManager")
        if pm is None:
            raise ResolveError("프로젝트 매니저에 연결하지 못했습니다.")
        cur = _call(pm, "GetCurrentProject")
        if str(_call(cur, "GetName", default="")) != ctx["project"]:
            _call(pm, "GotoRootFolder")
            for name in ctx["folders"]:
                _call(pm, "OpenFolder", name)
            if not _call(pm, "LoadProject", ctx["project"]):
                raise ResolveError(f"프로젝트 '{ctx['project']}' 를 다시 열지 못했습니다.")
        project = self.project()
        tl = self.timeline()
        if str(_call(tl, "GetName", default="")) != ctx["timeline"]:
            for i in range(1, int(_call(project, "GetTimelineCount", default=0) or 0) + 1):
                cand = _call(project, "GetTimelineByIndex", i)
                if str(_call(cand, "GetName", default="")) == ctx["timeline"]:
                    _call(project, "SetCurrentTimeline", cand)
                    break
        if not self.timeline():
            raise ResolveError(f"타임라인 '{ctx['timeline']}' 를 다시 열지 못했습니다.")
        _call(self.resolve, "OpenPage", "color")

    def timeline_rate(self) -> tuple[float, bool]:
        """(fps, 드롭 프레임). '29.97 DF' 같은 값도 읽는다."""
        import re
        tl = self.timeline()
        raw = _call(tl, "GetSetting", "timelineFrameRate") or _call(self.project(), "GetSetting", "timelineFrameRate", default="24")
        m = re.search(r"\d+(?:\.\d+)?", str(raw))
        fps = float(m.group()) if m else 24.0
        drop = str(_call(tl, "GetSetting", "timelineDropFrameTimecode", default="0")) == "1" or "DF" in str(raw).upper()
        return fps, drop

    def current_tc(self) -> str:
        return str(_call(self.timeline(), "GetCurrentTimecode", default="") or "")

    def goto_frame(self, frame: int) -> tuple[bool, str, str]:
        """재생헤드를 타임라인 frame 으로. (성공, 목표 TC, 실제 TC)"""
        fps, drop = self.timeline_rate()
        tc = frames_to_tc(frame, fps, drop)
        _call(self.timeline(), "SetCurrentTimecode", tc)
        actual = self.current_tc()
        same = actual.replace(";", ":") == tc.replace(";", ":")
        return same, tc, actual

    def quit(self):
        _call(self.resolve, "Quit")

    def save(self) -> bool:
        pm = _call(self.resolve, "GetProjectManager")
        return bool(_call(pm, "SaveProject", default=False))
