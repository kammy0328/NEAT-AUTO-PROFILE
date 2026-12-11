# -*- mode: python ; coding: utf-8 -*-
# pyinstaller packaging/neatauto.spec  →  dist/NeatAutoProfile.exe (파이썬 없이 실행되는 단일 파일)
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "packaging", "entry.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "neatauto", "templates"), "templates")],
    hiddenimports=[],
    excludes=["matplotlib", "scipy", "pandas", "PIL", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="NeatAutoProfile",
    console=False,
    upx=False,
)
