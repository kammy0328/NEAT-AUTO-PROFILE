"""항상 위에 뜨는 작은 오버레이 (tkinter). 시작 · 일시정지 · 중지 · 진행 상황.

오버레이는 화면 캡처에서 빠지게 해서(SetWindowDisplayAffinity) 이미지 검색에 걸리지 않는다.
"""
from __future__ import annotations

import json
import os
import queue
import tkinter as tk

from . import win
from .runner import Runner, app_dir, read_resume

BG, BG_ALERT = "#18181B", "#4A1A1E"
FG, DIM, ACCENT = "#E6E6E6", "#8A8A8A", "#6EC1FF"
BTN, BTN_ON, BTN_OFF = "#3A3A42", "#2D6CDF", "#26262A"
FONT = "Malgun Gothic"


def _settings_path() -> str:
    return os.path.join(app_dir(), "NeatAutoProfile_settings.json")


class Overlay:
    def __init__(self, resume: bool = False):
        self.root = tk.Tk()
        self.q: queue.Queue = queue.Queue()
        self.runner = Runner(lambda kind, **d: self.q.put((kind, d)))
        self._drag = None
        self.enabled = {}

        r = self.root
        r.title("Neat Auto Profile")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.configure(bg=BG)
        try:
            r.tk.call("tk", "scaling", r.winfo_fpixels("1i") / 72.0)
        except tk.TclError:
            pass

        self.frame = tk.Frame(r, bg=BG, padx=14, pady=10, highlightthickness=1, highlightbackground="#33333A")
        self.frame.pack(fill="both", expand=True)

        top = tk.Frame(self.frame, bg=BG)
        top.pack(fill="x")
        self.title = tk.Label(top, text="NEAT AUTO PROFILE", bg=BG, fg=ACCENT, font=(FONT, 9, "bold"))
        self.title.pack(side="left")
        self.close_btn = tk.Label(top, text="✕", bg=BG, fg=DIM, font=(FONT, 10), cursor="hand2")
        self.close_btn.pack(side="right")
        self.close_btn.bind("<Button-1>", lambda e: self.quit())

        self.status = tk.Label(self.frame, text="대기 중 · 컬러 페이지에서 시작할 클립을 고르고 시작",
                               bg=BG, fg=FG, font=(FONT, 9), justify="left", anchor="w",
                               wraplength=int(340 * r.winfo_fpixels("1i") / 96))
        self.status.pack(fill="x", pady=(6, 2))
        self.bar = tk.Canvas(self.frame, height=5, bg="#2A2A2E", highlightthickness=0)
        self.bar.pack(fill="x", pady=(2, 2))
        self.info = tk.Label(self.frame, text="", bg=BG, fg="#9A9A9A", font=(FONT, 8), anchor="w")
        self.info.pack(fill="x")
        self.timing = tk.Label(self.frame, text="", bg=BG, fg="#7A7A82", font=(FONT, 8), anchor="w")
        self.timing.pack(fill="x")

        row = tk.Frame(self.frame, bg=BG)
        row.pack(fill="x", pady=(8, 0))
        self.b_start = self._btn(row, "시작", self.on_start)
        self.b_pause = self._btn(row, "일시정지", self.on_pause)
        self.b_stop = self._btn(row, "중지", self.on_stop)

        self.only_new = tk.BooleanVar(value=self._load().get("only_new", True))
        self.chk = tk.Checkbutton(self.frame, text="처리 안 한 클립만 (Tan 클립 건너뛰기)", variable=self.only_new,
                                  command=self._save, bg=BG, fg=FG, activebackground=BG, activeforeground=FG,
                                  selectcolor="#2A2A2E", font=(FONT, 8), anchor="w", highlightthickness=0, bd=0)
        self.chk.pack(fill="x", pady=(8, 0))
        self.add_missing = tk.BooleanVar(value=self._load().get("add_missing", True))
        self.chk2 = tk.Checkbutton(self.frame, text="NR 노드가 없으면 맨 앞에 추가 (Shift+S → 붙여넣기)",
                                   variable=self.add_missing, command=self._save, bg=BG, fg=FG,
                                   activebackground=BG, activeforeground=FG, selectcolor="#2A2A2E",
                                   font=(FONT, 8), anchor="w", highlightthickness=0, bd=0)
        self.chk2.pack(fill="x", pady=(2, 0))
        self.smart = tk.BooleanVar(value=self._load().get("smart", True))
        self.chk3 = tk.Checkbutton(self.frame, text="검은 화면 건너뛰기 · 밝고 노이즈 많은 프레임에서 프로파일",
                                   variable=self.smart, command=self._save, bg=BG, fg=FG,
                                   activebackground=BG, activeforeground=FG, selectcolor="#2A2A2E",
                                   font=(FONT, 8), anchor="w", highlightthickness=0, bd=0)
        self.chk3.pack(fill="x", pady=(2, 0))

        row2 = tk.Frame(self.frame, bg=BG)
        row2.pack(fill="x", pady=(6, 0))
        self.b_off = self._btn(row2, "NR 전부 끄기", lambda: self.on_toggle(False))
        self.b_on = self._btn(row2, "NR 전부 켜기", lambda: self.on_toggle(True))
        self.b_check = self._btn(row2, "전체 검사", self.on_verify)

        self.help = tk.Label(self.frame, text="실행 중에도 마우스 사용 가능 (Resolve 창 위 작업만 피해주세요)\n"
                                              "OpenFX 패널과 노드 에디터의 NR 노드가 화면에 보여야 합니다",
                             bg=BG, fg="#5E5E66", font=(FONT, 8), justify="left", anchor="w")
        self.help.pack(fill="x", pady=(10, 0))

        for wdg in (self.frame, top, self.title, self.status, self.info, self.timing, self.help, row, row2):
            wdg.bind("<ButtonPress-1>", self._drag_start)
            wdg.bind("<B1-Motion>", self._drag_move)
            wdg.bind("<ButtonRelease-1>", lambda e: self._save())

        self._set(self.b_start, True, accent=True)
        self._set(self.b_pause, False)
        self._set(self.b_stop, False)
        self._set(self.b_off, True)
        self._set(self.b_on, True)
        self._set(self.b_check, True)

        r.update_idletasks()
        self._place()
        r.after(50, self._after_show)
        r.after(100, self._poll)
        self._total = 0
        self._t_start = 0.0
        if resume:
            r = read_resume()
            if r:
                o = r.get("options", {})
                self.only_new.set(o.get("only_new", True))
                self.add_missing.set(o.get("add_missing", True))
                self.smart.set(o.get("smart", True))
                self.runner.resume = r
                self.status.configure(text=f"다빈치 재시작 후 이어서 진행 ({r.get('reason', '')})")
                r_ = self.root
                r_.after(800, self.on_start)

    # ------------------------------------------------------------ 위젯
    def _btn(self, parent, text, cmd):
        b = tk.Label(parent, text=text, bg=BTN, fg=FG, font=(FONT, 9), width=9, pady=5, cursor="hand2")
        b.pack(side="left", padx=(0, 6), expand=True, fill="x")
        b.bind("<Button-1>", lambda e: self.enabled.get(b) and cmd())
        return b

    def _set(self, b, on, accent=False):
        self.enabled[b] = on
        b.configure(bg=(BTN_ON if accent else BTN) if on else BTN_OFF, fg=FG if on else "#55555C")

    def _after_show(self):
        try:
            h = win.root_hwnd(self.root.winfo_id())
            self.runner.overlay_hwnd = h
            win.exclude_from_capture(h)
        except Exception:  # noqa: BLE001
            pass

    def _drag_start(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _drag_move(self, e):
        if self._drag:
            self.root.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _load(self) -> dict:
        try:
            with open(_settings_path(), encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return {}

    def _place(self):
        s = self._load()
        if "x" in s and "y" in s:
            self.root.geometry(f"+{int(s['x'])}+{int(s['y'])}")
            return
        w = self.root.winfo_reqwidth()
        self.root.geometry(f"+{self.root.winfo_screenwidth() - w - 40}+40")

    def _save(self):
        try:
            with open(_settings_path(), "w", encoding="utf-8") as f:
                json.dump({"x": self.root.winfo_x(), "y": self.root.winfo_y(),
                           "only_new": bool(self.only_new.get()),
                           "add_missing": bool(self.add_missing.get()),
                           "smart": bool(self.smart.get())}, f)
        except Exception:  # noqa: BLE001
            pass

    def _bg(self, color):
        for wdg in (self.root, self.frame, self.title, self.status, self.info, self.timing, self.help,
                    self.close_btn, self.title.master, self.b_start.master, self.b_off.master, self.chk, self.chk2, self.chk3):
            wdg.configure(bg=color)
        self.chk.configure(activebackground=color)
        self.chk2.configure(activebackground=color)
        self.chk3.configure(activebackground=color)

    def _draw_bar(self, frac):
        self.bar.delete("all")
        w = self.bar.winfo_width()
        self.bar.create_rectangle(0, 0, int(w * max(0.0, min(1.0, frac))), 5, fill="#3FA9FF", width=0)

    # ------------------------------------------------------------ 버튼
    def on_start(self):
        import time
        self._bg(BG)
        self._t_start = time.time()
        self.status.configure(text="Resolve 연결 중…")
        self.b_pause.configure(text="일시정지")
        self._set(self.b_start, False)
        self._set(self.b_pause, True)
        self._set(self.b_stop, True)
        self.timing.configure(text="")
        self._set(self.b_check, False)
        self._set(self.b_off, False)
        self._set(self.b_on, False)
        self._draw_bar(0)
        self.runner.only_new = bool(self.only_new.get())
        self.runner.add_missing = bool(self.add_missing.get())
        self.runner.smart = bool(self.smart.get())
        self.runner.start()
        self._tick()

    def on_toggle(self, enabled: bool):
        self._bg(BG)
        self.info.configure(text="")
        for b in (self.b_start, self.b_off, self.b_on, self.b_check):
            self._set(b, False)
        self._draw_bar(0)
        self.status.configure(text="Resolve 연결 중…")
        self.runner.toggle_nr(enabled)

    def on_verify(self):
        self._bg(BG)
        self.info.configure(text="")
        self.timing.configure(text="")
        for b in (self.b_start, self.b_off, self.b_on, self.b_check):
            self._set(b, False)
        self._set(self.b_stop, True)
        self._draw_bar(0)
        self.status.configure(text="전체 검사 · 첫 클립부터 NR 노드의 프로파일 적용 여부 확인")
        import time
        self._t_start = time.time()
        self.runner.verify_all()

    def on_pause(self):
        self.runner.pause = not self.runner.pause
        self.b_pause.configure(text="재개" if self.runner.pause else "일시정지")
        if self.runner.pause:
            self.status.configure(text="현재 클립 끝나면 일시정지")

    def on_stop(self):
        self.status.configure(text="중지 중…")
        self.runner.request_stop()

    def quit(self):
        self._save()
        self.runner.request_stop()
        self.root.destroy()

    # ------------------------------------------------------------ 진행
    def _tick(self):
        import time
        if not self.runner.running():
            return
        el = int(time.time() - self._t_start)
        n = self.runner.done
        avg = f"{el / n:.1f}s/클립" if n else "-"
        self.info.configure(text=f"경과 {el // 60:02d}:{el % 60:02d}  ·  평균 {avg}  ·  완료 {n}  건너뜀 {self.runner.skipped}")
        self.root.after(1000, self._tick)

    def _poll(self):
        try:
            while True:
                kind, d = self.q.get_nowait()
                if kind == "status":
                    self.status.configure(text=d["text"])
                elif kind == "progress":
                    self._total = d.get("total") or 0
                    if self._total:
                        self._draw_bar((d["clip"] - 1) / self._total)
                elif kind == "done":
                    self._finish(d)
                elif kind == "relaunch":
                    self._relaunch()
                elif kind == "timing":
                    self.timing.configure(text="클립당 평균  " + "  ·  ".join(
                        f"{k} {v:.1f}s" for k, v in d["avg"].items()))
                elif kind == "toggled":
                    self._set(self.b_start, True, accent=True)
                    self._set(self.b_off, True)
                    self._set(self.b_on, True)
                    self._set(self.b_check, True)
                    self._draw_bar(1 if d["ok"] else 0)
                    self.status.configure(text=d["msg"].replace("\n", " "))
                    if not d["ok"]:
                        self._bg(BG_ALERT)
                        self.notice("Neat Auto Profile", d["msg"])
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def _finish(self, d):
        self._set(self.b_start, True, accent=True)
        self._set(self.b_off, True)
        self._set(self.b_on, True)
        self._set(self.b_check, True)
        self._set(self.b_pause, False)
        self._set(self.b_stop, False)
        el = int(d["elapsed"])
        tm = f"{el // 60:02d}:{el % 60:02d}"
        if d["result"] == "verified":
            self._draw_bar(1)
            self.status.configure(text=d["msg"].split("\n")[0])
            if "적용 안 됨 0개" not in d["msg"]:
                self.notice("Neat Auto Profile · 검사 결과", d["msg"])
            return
        if d["result"] == "end":
            self._draw_bar(1)
            self.status.configure(text=f"완료 · {d['done']}개 처리 · {d['skipped']}개 건너뜀 · {tm}")
            win.beep("done")
        elif d["result"] == "stop":
            self.status.configure(text=f"중지됨 · {d['done']}개 완료 · {tm}")
        else:
            self._bg(BG_ALERT)
            self.status.configure(text="⚠ 멈춤: " + d["msg"].replace("\n", " "))
            self.notice("Neat Auto Profile · 멈춤", f"{d['msg']}\n\n(이번 실행에서 {d['done']}개 완료)")

    def _relaunch(self):
        """다빈치를 다시 켠 뒤 앱도 새로 실행해서 이어간다 (이전 다빈치 연결이 남지 않게)."""
        import os
        import subprocess
        import sys
        self._save()
        self.status.configure(text="다빈치 재시작됨 · 앱을 다시 실행해서 이어갑니다")
        self.root.update()
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--resume"]
        else:
            cmd = [sys.executable, "-m", "neatauto", "--resume"]
        subprocess.Popen(cmd, cwd=app_dir(), close_fds=True,
                         creationflags=0x00000008 | 0x00000200 if sys.platform == "win32" else 0)
        self.root.after(300, lambda: os._exit(0))

    def notice(self, title, text):
        """소리 없는 알림 창 (Windows 경고창은 경고음이 나서 직접 만든다)."""
        w = tk.Toplevel(self.root)
        w.title(title)
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        tk.Label(w, text="⚠  " + title, bg=BG, fg="#FF8A8A", font=(FONT, 10, "bold"), anchor="w").pack(
            fill="x", padx=18, pady=(14, 6))
        tk.Label(w, text=text, bg=BG, fg=FG, font=(FONT, 9), justify="left", anchor="w",
                 wraplength=int(520 * self.root.winfo_fpixels("1i") / 96)).pack(fill="x", padx=18)
        b = tk.Label(w, text="확인", bg=BTN_ON, fg="#FFFFFF", font=(FONT, 9), width=10, pady=5, cursor="hand2")
        b.pack(pady=14)
        b.bind("<Button-1>", lambda e: w.destroy())
        w.bind("<Return>", lambda e: w.destroy())
        w.update_idletasks()
        x = self.root.winfo_screenwidth() // 2 - w.winfo_width() // 2
        y = self.root.winfo_screenheight() // 2 - w.winfo_height() // 2
        w.geometry(f"+{x}+{y}")
        w.focus_force()

    def run(self):
        self.root.mainloop()
