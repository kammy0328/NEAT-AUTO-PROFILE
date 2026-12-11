"""자동 실행 로직 (작업 스레드에서 돈다).

클립마다:
  1. (API) 지금 클립에 'NR' 라벨 노드가 있는지 확인. 없으면 건너뜀
  2. 노드 에디터에서 'NR' 라벨을 찾아 그 노드를 클릭 (클립마다 위치가 달라도 찾음)
  3. OpenFX 패널의 Prepare Noise Profile 클릭
  4. Neat 창이 열리면 Auto Profile → (작은 영역 확인창이 뜨면 Use the small area) → Apply
  5. ↓ 로 다음 클립. (API) 선택된 클립이 안 바뀌면 끝
이상한 창 · 오류 · 시간 초과 · Resolve 종료/무응답이면 Alert 로 멈춘다.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
import traceback

import cv2

from . import win
from .analysis import Analyzer
from .resolve_api import ResolveError, ResolveLink, load_resolve
from .vision import THRESH, Screen, Templates, find, first_node, max_bright

log = logging.getLogger("neatauto")

RPROC = "resolve.exe"

# 4K 200% 화면 기준 좌표 (다른 배율이면 k 배)
NR_TO_NODE = (54, 56)            # NR 라벨 템플릿 왼쪽 위 → 노드 썸네일 가운데
NEAT_AUTO = (125, 161)           # Neat 창 왼쪽 위 → Auto Profile 글자 가운데
NEAT_CANCEL = (277, 33)          # Neat 창 오른쪽 아래 → Cancel 가운데
NEAT_APPLY = (130, 33)           # Neat 창 오른쪽 아래 → Apply 가운데
APPLY_FROM_CANCEL = 147          # 이미지로 찾았을 때: Cancel 가운데 → Apply 가운데
WHITE = 210                      # 활성 버튼 글자 밝기
ADJUST_ON = 115                  # OpenFX 패널 Adjust Filter Settings 켜짐 (프로파일 적용됨)

T_REACT, T_OPEN, T_PROFILE, T_HUNG, T_NEXT = 45, 180, 120, 90, 3.0


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.getcwd()


def _safe(fn):
    try:
        fn()
    except Exception:  # noqa: BLE001
        pass


class Relaunch(Exception):
    """다빈치를 다시 켰고, 앱도 새로 실행해서 이어가야 함."""


def spawn_self(args: list[str]):
    """이 앱을 새 프로세스로 다시 실행. PyInstaller exe 는 이전 프로세스의 임시 폴더(_MEI…) 정보를 물려받으면
    이전 앱이 끝나며 그 폴더를 지울 때 'No such file' 로 죽으므로, 깨끗한 환경으로 실행한다."""
    import subprocess
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, *args]
    else:
        cmd = [sys.executable, "-m", "neatauto", *args]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0   # DETACHED | NEW_PROCESS_GROUP
    subprocess.Popen(cmd, cwd=app_dir(), close_fds=True, env=env, creationflags=flags)


def resume_path() -> str:
    return os.path.join(app_dir(), "NeatAutoProfile_resume.json")


def write_resume(data: dict):
    import json
    with open(resume_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def read_resume() -> dict | None:
    import json
    try:
        with open(resume_path(), encoding="utf-8") as f:
            d = json.load(f)
        if time.time() - float(d.get("time", 0)) > 3600:   # 오래된 건 무시
            return None
        return d
    except Exception:  # noqa: BLE001
        return None


def clear_resume():
    try:
        os.remove(resume_path())
    except OSError:
        pass


class Alert(Exception):
    pass


class Stopped(Exception):
    pass


class NeedRestart(Exception):
    """다빈치를 껐다 켜야 하는 상황 (Neat Internal Error · 크래시 · 무응답)."""


DONE_COLOR = "Tan"        # 처리한 클립 표시
SAVE_EVERY = 10           # 이 개수마다 프로젝트 저장 (크래시 때 잃는 작업을 줄임)
MAX_RESTARTS = 3


class Runner:
    def __init__(self, ui):
        self.ui = ui                      # ui(kind, **data) : 'status' | 'progress' | 'done'
        self.overlay_hwnd = 0
        self.stop_evt = threading.Event()
        self.pause = False
        self.thread: threading.Thread | None = None
        self.tpl = Templates()
        self.done = 0
        self.skipped = 0
        self.clip_no = 0
        self.scale = None
        self.neat_k = None
        self.resume = None          # 다빈치 재시작 후 이어가기 (resume.json 내용)
        self.only_new = True        # Tan 클립(이미 처리) 건너뛰기
        self.add_missing = True     # NR 노드가 없으면 맨 앞에 추가
        self.smart = True           # 검은 화면 건너뛰기 · 밝고 노이즈 많은 프레임에서 프로파일
        self.analyzer = None
        self.nr_copied = False
        self.restarts = 0

    # ------------------------------------------------------------ 제어
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_evt.clear()
        self.pause = False
        self.thread = threading.Thread(target=self._main, daemon=True)
        self.thread.start()

    def toggle_nr(self, enabled: bool):
        """모든 클립의 NR 노드 켜기/끄기 (작업 스레드에서)."""
        if self.running():
            return
        self.stop_evt.clear()
        self.thread = threading.Thread(target=self._toggle, args=(enabled,), daemon=True)
        self.thread.start()

    def _toggle(self, enabled: bool):
        word = "켜기" if enabled else "끄기"
        try:
            link = ResolveLink()
            link.connect()
            self.status(f"NR 노드 {word} 중…")
            r = link.set_label_enabled("NR", enabled,
                                       lambda n, tot: self.ui("progress", clip=n + 1, total=tot, done=0, skipped=0))
            log.info("NR %s: %s", word, r)
            if r["failed"] and not r["changed"]:
                msg = (f"NR 노드 {word}에 실패했습니다.\n"
                       "노드 켜기/끄기 API 는 DaVinci Resolve 19 이상에서만 됩니다.")
                self.ui("toggled", ok=False, msg=msg)
                return
            msg = f"NR {word} 완료 · {r['changed']}개 클립"
            if r["missing"]:
                msg += f" · NR 없는 클립 {r['missing']}개"
            if r["failed"]:
                msg += f" · 실패 {r['failed']}개"
            self.ui("toggled", ok=True, msg=msg)
        except ResolveError as e:
            self.ui("toggled", ok=False, msg=str(e))
        except Exception as e:  # noqa: BLE001
            log.error("NR %s 오류\n%s", word, traceback.format_exc())
            self.ui("toggled", ok=False, msg=f"NR {word} 중 오류: {type(e).__name__}: {e}")

    def verify_all(self):
        """모든 컷의 NR 노드에 프로파일이 적용됐는지 검사 (작업 스레드에서)."""
        if self.running():
            return
        self.stop_evt.clear()
        self.pause = False
        self.thread = threading.Thread(target=self._verify_main, daemon=True)
        self.thread.start()

    def _verify_main(self):
        t0 = time.time()
        self.done = self.skipped = self.clip_no = 0
        self.times = {}
        self.scale = None
        result, msg = "alert", ""
        try:
            self.scr = Screen()
            msg = self._verify()
            result = "verified"
        except Stopped:
            result = "stop"
        except Alert as e:
            msg = str(e)
        except Exception as e:  # noqa: BLE001
            log.error("검사 중 오류\n%s", traceback.format_exc())
            msg = f"프로그램 내부 오류: {type(e).__name__}: {e}"
        self.ui("done", result=result, msg=msg, done=self.done, skipped=self.skipped, elapsed=time.time() - t0)

    def _verify(self) -> str:
        self._hung_since = self._odd_since = 0
        self.base_wins = {w.hwnd for w in win.list_windows(RPROC)}
        self.nr_copied = True                       # 검사에선 복사하지 않음
        link = ResolveLink()
        try:
            link.connect()
        except ResolveError as e:
            raise Alert(str(e))
        link.ensure_color_page()
        self.link = link
        jobs = link.analysis_jobs()
        total = link.clip_count()
        if jobs:                                    # 타임라인 첫 클립부터
            first = next((it for it in link.items() if ResolveLink.item_id(it) == jobs[0].iid), None)
            s = ResolveLink.item_start(first) if first is not None else None
            if s is not None:
                link.goto_frame(s)
                time.sleep(0.3)
        log.info("==== 전체 검사 시작 (클립 %d개) ====", total)
        ok, bad, nonr = [], [], []
        seen: set[str] = set()
        boxes = [None, None]
        while True:
            self.check_stop()
            self.clip_no += 1
            self.ui("progress", done=self.done, skipped=self.skipped, clip=self.clip_no, total=total)
            self.health()
            item = link.current_item()
            iid = ResolveLink.item_id(item)
            if iid in seen:
                break
            seen.add(iid)
            name = ResolveLink.item_name(item)
            labels = ResolveLink.labels(item)
            pre = f"검사 #{self.clip_no}"
            if labels is not None and "nr" not in labels:
                nonr.append(self.clip_no)
            else:
                main = self.resolve_main()
                self.front(main)
                self.status(f"{pre} · 확인 중")
                boxes[0] = self.select_nr(pre, main, boxes[0])
                box = self.find_prep(pre, main, boxes[1], soft=True)
                if box is None:
                    bad.append(self.clip_no)
                    log.info("%s %s: Prepare 버튼 없음 (Neat 없음?)", pre, name)
                else:
                    boxes[1] = box
                    time.sleep(0.1)
                    if self.adjust_on(box):
                        ok.append(self.clip_no)
                        self.done += 1
                    else:
                        bad.append(self.clip_no)
                        if ResolveLink.clip_color(item) == DONE_COLOR:
                            ResolveLink.clear_clip_color(item)
                        log.info("%s %s: 프로파일 적용 안 됨 → Tan 해제", pre, name)
            if not self.next_clip(iid):
                break
        try:
            link.save()
        except Exception:  # noqa: BLE001
            pass
        msg = f"검사 끝 · 적용됨 {len(ok)}개 · 적용 안 됨 {len(bad)}개 · NR 없음 {len(nonr)}개"
        if bad:
            msg += "\n적용 안 된 컷: " + ", ".join(f"#{n}" for n in bad[:40]) + \
                   "\n(Tan 표시를 지웠습니다. '처리 안 한 클립만' 으로 다시 시작하면 이 컷들만 처리합니다)"
        log.info(msg.replace("\n", " "))
        return msg

    def request_stop(self):
        self.pause = False
        self.stop_evt.set()

    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    # ------------------------------------------------------------ 진입
    def _main(self):
        self.done = self.skipped = self.clip_no = 0
        self.times = {}
        self.scale = None
        t0 = time.time()
        result, msg = "alert", ""
        try:
            self.scr = Screen()
            result = self._run()
        except Relaunch:
            log.info("앱 새로 실행 → 이어서")
            self.ui("relaunch")
            return
        except Stopped:
            result = "stop"
        except Alert as e:
            msg = str(e)
        except Exception as e:  # noqa: BLE001
            log.error("예상 못 한 오류\n%s", traceback.format_exc())
            msg = f"프로그램 내부 오류: {type(e).__name__}: {e}\n(로그 파일에 자세한 내용이 있습니다)"
        el = time.time() - t0
        log.info("끝: %s 완료 %d 건너뜀 %d %.1fs %s", result, self.done, self.skipped, el, msg.replace("\n", " "))
        self.ui("done", result=result, msg=msg, done=self.done, skipped=self.skipped, elapsed=el)

    def status(self, text):
        self.ui("status", text=text)

    # ------------------------------------------------------------ 창
    def resolve_main(self, wins=None) -> int:
        best, area = 0, 0
        for w in (wins if wins is not None else win.list_windows(RPROC)):
            if w.cls == "#32770" or "Neat Video" in w.title or w.title == "Confirm":
                continue
            x, y, ww, hh = win.vis_rect(w.hwnd)
            if ww * hh > area:
                best, area = w.hwnd, ww * hh
        return best

    def neat_main(self) -> int:
        for w in win.list_windows(RPROC):
            if "Neat Video" in w.title and w.cls != "#32770":
                return w.hwnd
        return 0

    def msgbox(self):
        for w in win.list_windows(RPROC):
            if w.cls == "#32770":
                return w
        return None

    def confirm(self) -> int:
        for w in win.list_windows(RPROC):
            if w.title.strip() == "Confirm" and w.cls != "#32770":
                return w.hwnd
        return 0

    def k_of(self, hwnd) -> float:
        """화면 요소 크기 배율 (템플릿 기준 1.0). 다빈치는 Windows 배율과 별개로 자체 UI 배율을 쓰므로
        DPI 로 계산하지 않고, 실제로 템플릿이 맞은 배율(self.scale)을 쓴다."""
        return self.scale or 1.0

    def scale_candidates(self) -> list[float]:
        if self.scale:
            return [self.scale]
        try:
            dk = round(win.window_dpi(self.resolve_main()) / 192, 2)
        except Exception:  # noqa: BLE001
            dk = 1.0
        out = []
        for s in (1.0, dk, 0.75, 1.25, 0.5, 1.5, 0.67, 1.33, 0.875, 1.125):
            if s not in out:
                out.append(s)
        return out

    # ------------------------------------------------------------ 감시
    def health(self, unknown: bool = False, allow=()):
        wins = win.list_windows(RPROC)
        main = self.resolve_main(wins)
        if not main:
            raise NeedRestart("다빈치가 꺼짐 (크래시)")
        if win.is_hung(main):
            if not self._hung_since:
                self._hung_since = time.time()
            elif time.time() - self._hung_since > T_HUNG:
                raise NeedRestart(f"다빈치 {T_HUNG}초 이상 응답 없음")
        else:
            self._hung_since = 0
        mb = next((w for w in wins if w.cls == "#32770"), None)
        if mb:
            self.handle_msgbox(mb)
        if unknown:
            h = self.unknown_window(allow, wins)
            if h:
                if not self._odd_since:
                    self._odd_since = time.time()
                elif time.time() - self._odd_since > 1.0:
                    p = self.save_debug("window")
                    raise Alert(f"클립 #{self.clip_no}: 처음 보는 창이 떴습니다: '{h.title or '(제목 없음)'}'"
                                + (f"\n화면 저장: {p}" if p else ""))
            else:
                self._odd_since = 0

    def unknown_window(self, allow=(), wins=None):
        for w in (wins if wins is not None else win.list_windows(RPROC)):
            if w.hwnd in self.base_wins or w.hwnd in allow:
                continue
            x, y, ww, hh = win.vis_rect(w.hwnd)
            k = self.k_of(w.hwnd)
            if ww < 400 * k or hh < 120 * k:          # 툴팁 같은 작은 창은 무시
                continue
            return w
        return None

    def handle_msgbox(self, mb):
        text, buttons = win.dialog_parts(mb.hwnd)
        log.info("메시지 상자 [%s] %s", mb.title, text)
        if "internal error" in text.lower():
            if buttons:
                win.press_button(buttons[0])
            end = time.time() + 3
            while win.is_window(mb.hwnd) and time.time() < end:
                time.sleep(0.05)
            n = self.neat_main()
            if n:
                win.close_window(n)
                time.sleep(0.5)
            if self.link:
                try:
                    log.info("프로젝트 저장: %s", self.link.save())
                except Exception:  # noqa: BLE001
                    pass
            raise NeedRestart("Neat Internal Error")
        raise Alert(f"클립 #{self.clip_no}: 처음 보는 오류창 [{mb.title}] {text}")

    def check_stop(self):
        if self.stop_evt.is_set():
            raise Stopped()

    def wait_pause(self):
        if self.pause and not self.stop_evt.is_set():
            self.status("일시정지됨 · 재개를 누르세요")
            while self.pause and not self.stop_evt.is_set():
                time.sleep(0.1)
        self.check_stop()

    # ------------------------------------------------------------ 화면
    def grab_win(self, hwnd):
        x, y, w, h = win.vis_rect(hwnd)
        return self.scr.gray(x, y, w, h), (x, y)

    def find_in(self, name, hwnd, near=None, pad=80):
        """창 안에서 찾기. near(지난 위치)가 있으면 그 주변부터.
        배율을 아직 모르면 여러 크기로 찾아보고, 맞은 배율을 기억한다."""
        if self.scale is None and near is None:
            # 창 영역 → 그래도 없으면 화면 전체 (창 위치를 잘못 잡았을 때 대비)
            vx, vy, vw, vh = win.virtual_screen()
            for g, off in (self.grab_win(hwnd), (self.scr.gray(vx, vy, vw, vh), (vx, vy))):
                for s in self.scale_candidates():
                    b = find(g, self.tpl.get(name, round(192 * s)), THRESH[name], off)
                    if b:
                        self.scale = s
                        log.info("화면 요소 배율 %.3g (템플릿 '%s' 기준, 위치 %d,%d)", s, name, b.x, b.y)
                        return b
            return None
        k = self.k_of(hwnd)
        t = self.tpl.get(name, round(192 * k))
        if near is not None:
            p = round(pad * k)
            wx, wy, ww, wh = win.vis_rect(hwnd)
            x1, y1 = max(wx, near.x - p), max(wy, near.y - p)
            x2, y2 = min(wx + ww, near.x + near.w + p), min(wy + wh, near.y + near.h + p)
            if x2 > x1 and y2 > y1:
                g = self.scr.gray(x1, y1, x2 - x1, y2 - y1)
                b = find(g, t, THRESH[name], (x1, y1))
                if b:
                    return b
        g, off = self.grab_win(hwnd)
        b = find(g, t, THRESH[name], off)
        if b is None and name in ("nr", "prep"):
            vx, vy, vw, vh = win.virtual_screen()
            b = find(self.scr.gray(vx, vy, vw, vh), t, THRESH[name], (vx, vy))
        return b

    def bright_at(self, cx, cy, hw, hh) -> int:
        return max_bright(self.scr.gray(cx - hw, cy - hh, 2 * hw, 2 * hh))

    def save_debug(self, tag) -> str:
        try:
            vx, vy, vw, vh = win.virtual_screen()
            img = self.scr.bgr(vx, vy, vw, vh)
            d = os.path.join(app_dir(), "debug")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, f"{tag}_{time.strftime('%H%M%S')}.png")
            cv2.imwrite(p, img)
            return p
        except Exception:  # noqa: BLE001
            return ""

    def click(self, x, y):
        self.dodge(x, y)
        win.click(int(x), int(y))

    def dodge(self, x, y):
        """클릭 지점이 오버레이에 가려지면 오버레이를 반대편 구석으로."""
        h = self.overlay_hwnd
        if not h or not win.is_window(h):
            return
        ox, oy, ow, oh = win.vis_rect(h)
        if not (ox - 10 <= x <= ox + ow + 10 and oy - 10 <= y <= oy + oh + 10):
            return
        vx, vy, vw, vh = win.virtual_screen()
        nx = vx + 24 if x > vx + vw / 2 else vx + vw - ow - 24
        ny = vy + 24 if y > vy + vh / 2 else vy + vh - oh - 80
        win.move_window(h, nx, ny)
        time.sleep(0.05)

    # ------------------------------------------------------------ 실행
    def _run(self) -> str:
        self._hung_since = 0
        self._odd_since = 0
        self.link = None
        self.restarts = 0
        if self.resume:
            self.resume_after_restart(self.resume)
        self.base_wins = {w.hwnd for w in win.list_windows(RPROC)}
        main = self.resolve_main()
        if not main:
            raise Alert("DaVinci Resolve 창을 찾지 못했습니다.")
        pid = next((w.pid for w in win.list_windows(RPROC) if w.hwnd == main), 0)
        log.info("다빈치 창 %s · DPI %s · 화면 %s · 다빈치 창 목록 %s", win.vis_rect(main), win.window_dpi(main),
                 win.virtual_screen(), [(w.title[:30], win.vis_rect(w.hwnd)) for w in win.list_windows(RPROC)])
        self.resolve_exe = win.process_path(pid) if pid else ""

        try:
            link = None
            for attempt in range(4):
                try:
                    link = ResolveLink()
                    link.connect()
                    break
                except ResolveError:
                    if attempt == 3:
                        raise
                    self.status("Resolve 연결 재시도 중…")
                    time.sleep(2)
            link.ensure_color_page()
            self.link = link
            self.ctx = link.context()
            total = link.clip_count()
            log.info("Resolve API 연결됨 · 클립 %d개 · %s · 처리 안 한 클립만=%s",
                     total, self.ctx, self.only_new)
        except ResolveError as e:
            raise Alert(str(e))
        if self.smart:
            try:
                jobs = link.analysis_jobs(ResolveLink.item_id(link.current_item()))
                self.analyzer = Analyzer(jobs)
                log.info("클립 미리 분석 시작 (%d개)", len(jobs))
            except Exception:  # noqa: BLE001
                log.error("분석 준비 실패\n%s", traceback.format_exc())
                self.analyzer = None

        self.boxes = [None, None]           # NR 라벨 · Prepare 버튼 지난 위치
        self.nr_copied = False
        seen: set[str] = set()
        since_save = 0
        try:
            while True:
                self.wait_pause()
                self.clip_no += 1
                pre = f"클립 #{self.clip_no}"
                self.ui("progress", done=self.done, skipped=self.skipped, clip=self.clip_no, total=total)
                iid, start = None, None
                try:
                    self.health(unknown=True)
                    item = self.link.current_item()
                    iid = ResolveLink.item_id(item)
                    start = ResolveLink.item_start(item)
                    if iid in seen:                       # 같은 클립으로 돌아왔으면 끝
                        return "end"
                    seen.add(iid)
                    if self.analyzer:
                        self.analyzer.set_current(iid)
                    name = ResolveLink.item_name(item)
                    labels = ResolveLink.labels(item)
                    if self.only_new and ResolveLink.clip_color(item) == DONE_COLOR:
                        log.info("%s %s: 이미 처리(%s) → 건너뜀", pre, name, DONE_COLOR)
                        self.skipped += 1
                    elif self.analyzer and self.pick_frame(pre, iid, start) == "black":
                        log.info("%s %s: 검은 화면 → 건너뜀", pre, name)
                        self.skipped += 1
                    else:
                        how = "nr"
                        if labels is not None and "nr" not in labels:
                            neat = ResolveLink.neat_nodes(item)
                            if neat:
                                how = "first"                # 라벨 없는 Neat 노드가 있음 (전에 맨 앞에 추가한 것일 수 있음)
                            elif neat is None or not self.add_missing:
                                how = None                   # 노드 안 도구를 읽을 수 없으면 손대지 않음
                            else:
                                how = self.add_nr(pre, item)
                        if how is None or not self.process_clip(pre, how):
                            log.info("%s %s: NR 노드 없음 → 건너뜀", pre, name)
                            self.skipped += 1
                        else:
                            ResolveLink.set_clip_color(item, DONE_COLOR)
                            self.done += 1
                            since_save += 1
                            log.info("%s %s: OK (%s)", pre, name, how)
                            if since_save >= SAVE_EVERY:
                                log.info("중간 저장: %s", self.link.save())
                                since_save = 0

                    self.check_stop()
                    self.status(f"{pre} · 다음 클립으로 이동")
                    self._t = time.perf_counter()
                    moved = self.next_clip(iid)
                    if moved:
                        self.mark("이동")
                    if self.times and self.done:
                        avg = {k: v / self.done for k, v in self.times.items()}
                        self.ui("timing", avg=avg)
                        log.info("%s 누적 평균: %s", pre, " · ".join(f"{k} {v:.2f}s" for k, v in avg.items()))
                    if not moved:
                        return "end"
                except NeedRestart as e:
                    seen.discard(iid)
                    self.clip_no -= 1
                    self.restart(str(e), start, iid)
        finally:
            if self.analyzer:
                self.analyzer.stop()
                self.analyzer = None
            if self.link:
                try:
                    self.link.save()
                except Exception:  # noqa: BLE001
                    pass

    def connect_wait(self, total: float = 300) -> ResolveLink:
        """다빈치가 뜨고 스크립트 API 가 응답할 때까지. 한 번의 연결 시도가 멈춰도 계속 기다리지 않는다."""
        end = time.time() + total
        while time.time() < end:
            self.check_stop()
            box: dict = {}

            def attempt():
                try:
                    cand = ResolveLink()
                    cand.resolve = load_resolve()
                    if cand.alive() and cand.project():
                        box["link"] = cand
                except Exception as e:  # noqa: BLE001
                    box["err"] = e

            th = threading.Thread(target=attempt, daemon=True)
            th.start()
            th.join(20)
            if "link" in box:
                return box["link"]
            time.sleep(2)
        raise Alert("다빈치를 다시 켰지만 5분 안에 스크립트 연결이 되지 않았습니다.")

    def resume_after_restart(self, r: dict):
        """새로 실행된 앱: 다빈치 연결 → 같은 프로젝트 · 타임라인 · 컬러 페이지 → 그 클립으로."""
        self.restarts = int(r.get("restarts", 0))
        self.status(f"다빈치 재시작 후 이어가기 · 연결 대기 ({r.get('reason', '')})")
        log.info("이어가기: %s", {k: v for k, v in r.items() if k != "ctx"})
        link = self.connect_wait()
        log.info("이어가기: API 연결됨")
        try:
            link.reopen(r["ctx"])
        except ResolveError as e:
            raise Alert(f"다빈치 재시작 후 {e}")
        end = time.time() + 120
        m = 0
        while time.time() < end:
            m = self.resolve_main()
            if m and not win.is_hung(m):
                break
            time.sleep(0.5)
        time.sleep(3)
        if m:
            log.info("이어가기: 다빈치 맨 앞으로 %s", win.bring_to_front(m))
            time.sleep(0.5)
        start, iid = r.get("start"), r.get("iid")
        if start is not None:
            for _ in range(5):
                ok, tc, actual = link.goto_frame(int(start))
                time.sleep(0.4)
                if ResolveLink.item_id(link.current_item()) == iid:
                    break
            log.info("이어가기: 클립 위치 %s (지금 %s)", tc, link.current_tc())
        clear_resume()
        self.resume = None

    # ------------------------------------------------------------ 다빈치 재시작
    def restart(self, reason: str, start, iid):
        self.restarts += 1
        log.warning("다빈치 재시작 %d/%d: %s (클립 시작 프레임 %s)", self.restarts, MAX_RESTARTS, reason, start)
        if self.restarts > MAX_RESTARTS:
            raise Alert(f"다빈치를 {MAX_RESTARTS}번 재시작했는데도 문제가 반복됩니다.\n마지막 원인: {reason}")
        exe = self.resolve_exe or os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                                               "Blackmagic Design", "DaVinci Resolve", "Resolve.exe")
        if not os.path.isfile(exe):
            raise Alert(f"{reason}\n다빈치 실행 파일을 찾지 못해 재시작할 수 없습니다.")

        # 1) 끄기: API 로 종료 → 안 꺼지면 강제 종료
        self.status(f"다빈치 재시작 중 ({reason}) · 종료")
        for w in win.list_windows(RPROC):
            if "Neat Video" in w.title or w.cls == "#32770":
                win.close_window(w.hwnd)
        if self.link:
            # API Quit 은 다빈치가 오류 상태면 응답 없이 멈출 수 있어서 별도 스레드로 보내고 기다리지 않는다
            link = self.link
            threading.Thread(target=lambda: _safe(link.quit), daemon=True).start()
        log.info("재시작: 종료 요청")
        end = time.time() + 20                  # 프로젝트는 이미 저장됨 → 오래 기다리지 않는다
        while win.process_ids(RPROC) and time.time() < end:
            self.check_stop()
            time.sleep(0.5)
        for pid in win.process_ids(RPROC):
            log.warning("다빈치 강제 종료 pid %s", pid)
            win.terminate(pid)
        end = time.time() + 20
        while win.process_ids(RPROC) and time.time() < end:
            time.sleep(0.5)
        log.info("재시작: 종료됨 (남은 프로세스 %s)", win.process_ids(RPROC))
        time.sleep(2)

        # 2) 켜기. API 연결은 이 프로세스에서 다시 하면 이전 다빈치에 묶여 붙지 않는 경우가 있어서
        #    앱을 새로 실행해 이어서 진행한다 (resume.json 에 이어갈 자리를 남김)
        self.status(f"다빈치 재시작 중 ({reason}) · 실행")
        win.launch(exe)
        log.info("재시작: 실행 %s → 앱도 새로 실행해서 이어감", exe)
        write_resume({"ctx": self.ctx, "start": start, "iid": iid, "restarts": self.restarts,
                      "options": {"only_new": True, "add_missing": self.add_missing, "smart": self.smart},
                      "reason": reason, "time": time.time()})
        raise Relaunch()

    def adjust_on(self, prep_box) -> bool:
        """Prepare 버튼 아래 'Adjust Filter Settings' 가 켜져 있으면 프로파일이 적용된 것 (꺼짐 ~83, 켜짐 ~146)."""
        k = self.k_of(self.resolve_main())
        x, y = prep_box.x, prep_box.y + round(39 * k)
        return max_bright(self.scr.gray(x, y, prep_box.w, round(24 * k))) > ADJUST_ON

    def wait_applied(self, main, prep_box, timeout=2.5) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.front(main)
            box = self.find_in("prep", main, prep_box) or prep_box
            if self.adjust_on(box):
                return True
            time.sleep(0.1)
        return False

    def front(self, main):
        """화면에서 찾고 클릭하려면 다빈치가 보여야 한다. 다른 창(크롬 등)이 덮고 있으면 맨 앞으로."""
        if win.is_foreground(main):
            return
        # Neat 창 · 확인창이 떠 있으면 그게 앞이어야 하므로 건드리지 않는다
        if self.neat_main() or self.confirm():
            return
        ok = win.bring_to_front(main)
        time.sleep(0.2)
        if not ok:
            log.warning("다빈치를 맨 앞으로 가져오지 못함 (포그라운드 %s)", ok)

    def pick_frame(self, pre, iid, start):
        """분석 결과로 검은 화면이면 'black', 아니면 고른 프레임으로 재생헤드를 옮기고 'ok'."""
        self.status(f"{pre} · 프레임 분석")
        r = self.analyzer.get(iid, 90)
        if r is None or not r.ok:
            log.info("%s: 분석 못 함 (%s) → 지금 프레임으로 진행", pre, r.why if r else "시간 초과")
            return "ok"
        if r.black:
            return "black"
        if r.best is not None and start is not None:
            before = self.link.current_tc()
            ok, tc, actual = False, "", ""
            for _ in range(5):
                ok, tc, actual = self.link.goto_frame(start + r.best)
                time.sleep(0.1)
                actual = self.link.current_tc()
                ok = actual.replace(";", ":") == tc.replace(";", ":")
                if ok and ResolveLink.item_id(self.link.current_item()) == iid:
                    break
                ok = False
            log.info("%s: 재생헤드 %s → 목표 %s (+%d) · 실제 %s", pre, before, tc, r.best, actual)
            if not ok:
                raise Alert(f"{pre}: 재생헤드를 고른 프레임(+{r.best}, {tc})으로 옮기지 못했습니다 (지금 {actual}).\n"
                            "검은 프레임에서 프로파일이 잡히지 않게 여기서 멈췄습니다.")
            time.sleep(0.15)                       # 뷰어가 그 프레임으로 갱신될 시간
        return "ok"

    def mark(self, step):
        now = time.perf_counter()
        self.times[step] = self.times.get(step, 0) + now - self._t
        self._t = now

    def process_clip(self, pre, how="nr") -> bool:
        """how: 'nr' = NR 라벨로 노드 선택, 'first' = 맨 앞 노드 선택(그 노드에 Neat 가 있을 때만 진행),
        None = 이미 선택돼 있음 (방금 맨 앞에 붙여넣은 노드). 처리했으면 True."""
        nr_box, prep_box = self.boxes
        main = self.resolve_main()
        self.front(main)
        self._t = time.perf_counter()
        if how == "nr":
            nr_box = self.select_nr(pre, main, nr_box)
        elif how == "first":
            self.select_first(pre, main)
        prep_box = self.press_prepare(pre, main, prep_box, soft=(how == "first"))
        if prep_box is None:
            log.info("%s: 맨 앞 노드에 Neat 가 없음", pre)
            return False
        self.finish_neat(pre)
        self.boxes = [nr_box, prep_box]
        # Apply 가 실제로 적용됐는지: OpenFX 패널 Adjust Filter Settings 가 켜졌는지 확인
        if not self.wait_applied(main, prep_box):
            log.warning("%s: Apply 후 프로파일이 적용되지 않음 → 한 번 더", pre)
            self.status(f"{pre} · 적용 확인 실패 → 다시 처리")
            prep_box = self.press_prepare(pre, main, prep_box)
            self.finish_neat(pre)
            if not self.wait_applied(main, prep_box):
                p = self.save_debug("apply")
                raise Alert(f"{pre}: Auto Profile 후 Apply 가 적용되지 않았습니다 (두 번 시도)"
                            + (f"\n화면 저장: {p}" if p else ""))
        log.info("%s: 적용 확인됨", pre)
        return True

    def select_nr(self, pre, main, nr_box):
        self.status(f"{pre} · NR 노드 선택")
        box = None
        end = time.time() + (1.5 if nr_box else 10)     # 첫 클립 · 재시작 직후엔 화면이 늦게 뜰 수 있음
        while time.time() < end and not box:
            self.front(main)                      # 중간에 다른 창이 덮어도 다시 앞으로
            box = self.find_in("nr", main, nr_box)
            if not box:
                time.sleep(0.08)
        if not box:
            p = self.save_debug("nr")
            raise Alert(f"{pre}: 노드 에디터에서 'NR' 라벨을 찾지 못했습니다"
                        + (f"\n화면 저장: {p}" if p else ""))
        k = self.k_of(main)
        win.foreground(main)
        self.click(box.x + round(NR_TO_NODE[0] * k), box.y + round(NR_TO_NODE[1] * k))
        if not self.nr_copied:                     # NR 없는 클립에 붙여넣을 수 있게 한 번 복사해 둔다
            time.sleep(0.05)
            win.hotkey([win.VK_CONTROL], ord("C"))
            self.nr_copied = True
            log.info("%s: NR 노드 복사 (Ctrl+C)", pre)
        return box

    def select_first(self, pre, main):
        """소스 입력에 연결된 맨 앞 노드를 클릭 (노드 번호와 상관없이)."""
        self.status(f"{pre} · 맨 앞 노드 선택")
        k = self.k_of(main)
        end = time.time() + 3
        while True:
            x, y, w, h = win.vis_rect(main)
            hit = first_node(self.scr.bgr(x, y, w, h), k, (x, y))
            if hit:
                break
            if time.time() > end:
                p = self.save_debug("firstnode")
                raise Alert(f"{pre}: 노드 에디터에서 노드를 찾지 못했습니다" + (f"\n화면 저장: {p}" if p else ""))
            time.sleep(0.1)
        nx, ny, how, n = hit
        log.info("%s: 맨 앞 노드 (%s, 노드 %d개) → 클릭 %d,%d", pre, how, n, nx, ny)
        win.foreground(main)
        self.click(nx, ny)
        time.sleep(0.05)

    def add_nr(self, pre, item):
        """맨 앞에 NR 노드 추가: 맨 앞 노드 선택 → Shift+S (앞에 시리얼 노드) → Ctrl+V (복사해 둔 NR 노드)."""
        if not self.nr_copied:
            raise Alert(f"{pre}: NR 노드가 없는데, 붙여넣을 NR 노드를 아직 복사하지 못했습니다.\n"
                        "NR 노드가 있는 클립에서 시작하세요.")
        before = ResolveLink.node_count(item)
        main = self.resolve_main()
        self.select_first(pre, main)
        self.status(f"{pre} · 맨 앞에 NR 노드 추가")
        win.hotkey([win.VK_SHIFT], ord("S"))
        end = time.time() + 3
        while time.time() < end and ResolveLink.node_count(item) == before:
            time.sleep(0.05)
        if before is not None and ResolveLink.node_count(item) != before + 1:
            raise Alert(f"{pre}: Shift+S 로 노드를 추가하지 못했습니다 (노드 수 {before} → {ResolveLink.node_count(item)})")
        time.sleep(0.1)
        win.hotkey([win.VK_CONTROL], ord("V"))
        end = time.time() + 3
        neat = None
        while time.time() < end:
            time.sleep(0.1)
            neat = ResolveLink.neat_nodes(item)
            if neat is None or neat:
                break
        if neat is not None and not neat:
            p = self.save_debug("paste")
            raise Alert(f"{pre}: 맨 앞 노드에 NR 노드를 붙여넣지 못했습니다 (Ctrl+V)" + (f"\n화면 저장: {p}" if p else ""))
        labels = ResolveLink.labels(item) or []
        log.info("%s: 맨 앞에 NR 노드 추가 (라벨 %s)", pre, labels[:1])
        # 붙여넣은 노드가 이미 선택돼 있으므로 바로 Prepare 로
        return None

    def find_prep(self, pre, main, prep_box, soft=False):
        """OpenFX 패널의 Prepare Noise Profile 버튼 (패널이 선택한 노드로 바뀔 때까지 재시도).
        못 찾으면 OpenFX 패널이 Library 탭일 수 있어서 Settings 탭을 누르고 다시 찾는다 (다빈치 재시작 직후 등)."""
        box = None
        for tab_try in range(2):
            end = time.time() + (1.0 if soft else 2.0 if prep_box else 5)
            while time.time() < end and not box:
                time.sleep(0.03)
                self.front(main)
                box = self.find_in("prep", main, prep_box)
            if box or tab_try == 1:
                break
            st = self.find_in("settings", main)
            if not st:
                break
            log.info("%s: OpenFX 패널 Settings 탭 클릭", pre)
            self.click(*st.center)
            time.sleep(0.4)
        if not box and soft:
            return None
        if not box:
            p = self.save_debug("prep")
            raise Alert(f"{pre}: OpenFX 패널에서 'Prepare Noise Profile' 버튼을 찾지 못했습니다\n"
                        "(NR 노드에 Neat Video 가 있는지, OpenFX 패널 Settings 탭이 열려 있는지 확인)"
                        + (f"\n화면 저장: {p}" if p else ""))
        return box

    def press_prepare(self, pre, main, prep_box, soft=False):
        box = self.find_prep(pre, main, prep_box, soft)
        if box is None:
            return None
        before = {w.hwnd for w in win.list_windows(RPROC)}
        self.mark("선택")
        self.status(f"{pre} · 프레임 준비 중")
        self.click(*box.center)
        self._before = before
        return box

    def finish_neat(self, pre):
        before = self._before

        # 3) Neat 창 대기
        neat = self.wait_neat(pre, before)
        au, cc, ap = self.neat_buttons(pre, neat)
        self.mark("준비")
        if self.stop_evt.is_set():
            self.click(*cc)
            raise Stopped()

        # 4) Auto Profile
        self.status(f"{pre} · Auto Profile 진행 중")
        self.click(*au)
        self.wait_apply(pre, neat, cc, ap)
        self.mark("프로파일")

        # 5) Apply
        self.click(*ap)
        end = time.time() + 30
        while win.is_window(neat):
            self.health()
            if time.time() > end:
                raise Alert(f"{pre}: Apply 후 Neat 창이 닫히지 않습니다")
            time.sleep(0.02)
        self.mark("적용")

    def wait_neat(self, pre, before) -> int:
        t0 = time.time()
        reacted = False
        while True:
            time.sleep(0.025)
            n = self.neat_main()
            if n:
                return n
            self.health()
            if not reacted:
                reacted = any(w.hwnd not in before for w in win.list_windows(RPROC))
                if not reacted and time.time() - t0 > T_REACT:
                    raise Alert(f"{pre}: Prepare Noise Profile 클릭에 반응이 없습니다")
            if time.time() - t0 > T_OPEN:
                raise Alert(f"{pre}: Neat 창이 열리지 않습니다 ({T_OPEN}초 초과)")

    def neat_buttons(self, pre, neat):
        t0 = time.time()
        while True:
            self.health()
            if not win.is_window(neat):
                raise Alert(f"{pre}: Neat 창이 바로 닫혔습니다")
            x, y, w, h = win.vis_rect(neat)
            ks = []
            for kk in (self.neat_k, 1.0, self.k_of(neat), round(win.window_dpi(neat) / 192, 3)):
                if kk and kk not in ks:
                    ks.append(kk)
            for k in ks:
                au = (x + round(NEAT_AUTO[0] * k), y + round(NEAT_AUTO[1] * k))
                cc = (x + w - round(NEAT_CANCEL[0] * k), y + h - round(NEAT_CANCEL[1] * k))
                ap = (x + w - round(NEAT_APPLY[0] * k), y + h - round(NEAT_APPLY[1] * k))
                if (self.bright_at(*cc, round(26 * k), round(8 * k)) > WHITE
                        and self.bright_at(*au, round(50 * k), round(9 * k)) > WHITE):
                    if self.neat_k != k:
                        log.info("Neat 창 배율 %.3g", k)
                    self.neat_k = k
                    return au, cc, ap
            k = self.neat_k or 1.0
            if time.time() - t0 > 1.2:            # 창 크기가 달라 배치가 다르면 이미지로
                cb = self.find_in("cancel", neat)
                ab = self.find_in("auto", neat) if cb else None
                if cb and ab:
                    cx, cy = cb.center
                    return ab.center, (cx, cy), (cx + round(APPLY_FROM_CANCEL * k), cy)
            if time.time() - t0 > 8:
                p = self.save_debug("neat")
                raise Alert(f"{pre}: Neat 창에서 Auto Profile / Cancel 버튼을 찾지 못했습니다"
                            + (f"\n화면 저장: {p}" if p else ""))
            time.sleep(0.03)

    def wait_apply(self, pre, neat, cc, ap):
        """Apply 가 꺼졌다가(진행 중) 다시 켜지면(완료) 끝."""
        k = self.neat_k or 1.0
        t0 = time.time()
        saw_off = False
        hits = 0
        confirms = 0
        while True:
            time.sleep(0.03)
            if self.stop_evt.is_set():
                if win.is_window(neat):
                    self.click(*cc)
                raise Stopped()
            cf = self.confirm()
            if cf:
                confirms += 1
                if confirms > 3:
                    raise Alert(f"{pre}: Neat 확인창이 반복해서 뜹니다")
                self.press_confirm(pre, cf)
                hits = 0
                continue
            self.health(unknown=True, allow={neat})
            if not win.is_window(neat):
                raise Alert(f"{pre}: Auto Profile 도중 Neat 창이 사라졌습니다")
            el = time.time() - t0
            if el > T_PROFILE:
                raise Alert(f"{pre}: Auto Profile 이 {T_PROFILE}초 안에 끝나지 않았습니다")
            on = self.bright_at(*ap, round(30 * k), round(10 * k)) > WHITE
            if not saw_off:
                if not on:
                    saw_off = True
                elif el > 8:
                    raise Alert(f"{pre}: Auto Profile 이 시작되지 않았습니다 (Apply 가 계속 켜져 있음)")
                continue
            if on and el > 0.2:
                hits += 1
                if hits >= 2:
                    return
            else:
                hits = 0

    def press_confirm(self, pre, cf):
        """Neat 확인창: 'The selected area is small' → Use the small area,
        'cannot automatically find a large uniform area' → Continue building profile.
        (본문에도 같은 글자가 있을 수 있어서 창 아래쪽 버튼 줄에서만 찾는다)"""
        end = time.time() + 2
        while time.time() < end:
            x, y, w, h = win.vis_rect(cf)
            by = y + int(h * 0.6)
            g = self.scr.gray(x, by, w, y + h - by)
            b = None
            for name in ("smallarea", "continue"):
                k = self.neat_k or self.k_of(cf)
                b = find(g, self.tpl.get(name, round(192 * k)), THRESH[name], (x, by))
                if b:
                    break
            if b:
                self.click(*b.center)
                log.info("%s: 확인창 → %s", pre, "Use the small area" if name == "smallarea" else "Continue building profile")
                t = time.time() + 3
                while win.is_window(cf) and time.time() < t:
                    time.sleep(0.03)
                return
            time.sleep(0.05)
        p = self.save_debug("confirm")
        raise Alert(f"{pre}: Neat 확인창에서 누를 버튼(Use the small area / Continue building profile)을 찾지 못했습니다"
                    + (f"\n화면 저장: {p}" if p else ""))

    def next_clip(self, iid) -> bool:
        """↓ 를 누르고 선택된 클립이 바뀌었는지 API 로 확인. 안 바뀌면 마지막 클립."""
        main = self.resolve_main()
        self.front(main)
        win.foreground(main)
        win.key(win.VK_DOWN, extended=True)
        t0 = time.time()
        while time.time() - t0 < T_NEXT:
            time.sleep(0.02)
            new = ResolveLink.item_id(self.link.current_item())
            if new and new != iid:
                time.sleep(0.05)
                return True
        if not self.resolve_main() or not self.link.alive():
            raise NeedRestart("다빈치가 꺼짐 (크래시)")
        return False
