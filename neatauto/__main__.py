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
    k.CreateMutexW.restype = ctypes.c_void_p
    h = k.CreateMutexW(None, False, "NeatAutoProfile_single_instance")
    if ctypes.get_last_error() == 183:          # ERROR_ALREADY_EXISTS: 핸들을 닫아야 이전 앱이 끝나면 사라진다
        k.CloseHandle(ctypes.c_void_p(h))
        return False
    _mutex = h
    return True


def main():
    from . import __version__, win
    from .runner import app_dir

    # 빌드 확인용: exe 가 자기 자신을 다시 실행하고 바로 끝나도 새 프로세스가 정상으로 뜨는지
    if "--selftest-relaunch" in sys.argv:
        from .runner import spawn_self
        spawn_self(["--selftest-child", sys.argv[-1]])
        os._exit(0)
    if "--selftest-child" in sys.argv:
        import time
        time.sleep(3)                            # 부모가 끝나고 임시 폴더를 지운 뒤에도
        from . import analysis, overlay, runner, vision   # 모듈 · 템플릿을 읽을 수 있어야 함
        _ = (analysis.Job, overlay.Overlay, runner.Runner)
        vision.Templates().raw("nr")
        with open(sys.argv[-1], "w", encoding="utf-8") as f:
            f.write("ok")
        return

    win.set_dpi_aware()
    logging.basicConfig(
        filename=os.path.join(app_dir(), "NeatAutoProfile_log.txt"), encoding="utf-8",
        level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("neatauto").info("==== 실행 v%s ====", __version__)
    resume = "--resume" in sys.argv
    ok = _single_instance()
    if not ok and resume:                        # 이전 앱이 끝날 때까지 잠깐 기다린다
        import time
        for _ in range(40):
            time.sleep(0.5)
            if _single_instance():
                ok = True
                break
    if not ok:
        return                                   # 이미 실행 중 (소리 나는 알림 없이 종료)
    from .overlay import Overlay
    Overlay(resume=resume).run()


if __name__ == "__main__":
    main()
