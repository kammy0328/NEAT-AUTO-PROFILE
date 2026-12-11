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

    def save(self) -> bool:
        pm = _call(self.resolve, "GetProjectManager")
        return bool(_call(pm, "SaveProject", default=False))
