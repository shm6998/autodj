# PyInstaller spec: one-file, windowed AutoDJ.exe
# Build: pyinstaller packaging/AutoDJ.spec --noconfirm
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

root = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = collect_data_files("sounddevice") + collect_data_files("soundfile")
binaries = collect_dynamic_libs("sounddevice") + collect_dynamic_libs("soundfile")

a = Analysis(
    [os.path.join(root, "autodj_app.py")],
    pathex=[root],
    binaries=binaries,
    datas=datas,
    hiddenimports=["websockets.sync.client", "scipy.signal", "_sounddevice_data", "_soundfile_data"],
    excludes=["matplotlib", "pandas", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="AutoDJ",
    console=False,
    upx=False,
    icon=None,
)
