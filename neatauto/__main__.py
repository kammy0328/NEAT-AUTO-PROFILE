from __future__ import annotations

import logging
import os
import sys

_mutex = None


def _single_instance() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    global _mutex
    _mutex = k.CreateMutexW(None, False, "NeatAutoProfile_single_instance")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def main():
    from . import __version__, win
    from .runner import app_dir

    win.set_dpi_aware()
    logging.basicConfig(
        filename=os.path.join(app_dir(), "NeatAutoProfile_log.txt"), encoding="utf-8",
        level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("neatauto").info("==== 실행 v%s ====", __version__)
    if not _single_instance():
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo("Neat Auto Profile", "이미 실행 중입니다.")
        return
    from .overlay import Overlay
    Overlay().run()


if __name__ == "__main__":
    main()
