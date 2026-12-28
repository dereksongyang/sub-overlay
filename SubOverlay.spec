# PyInstaller: portable folder. SubOverlay.exe starts it; dependencies and OCR models are in lib/.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

a = Analysis(
    ["app.py"],
    datas=collect_data_files("rapidocr"),
    hiddenimports=collect_submodules("rapidocr"),
    excludes=["tkinter", "PIL.ImageTk", "pytest"],
)
# only the PP-OCRv6 small models (and the tiny classifier the engine loads at start)
a.datas = [d for d in a.datas if not d[0].endswith(".onnx") or "v6_det_small" in d[0]
           or "v6_rec_small" in d[0] or "cls" in d[0]]
# software OpenGL, AVIF codec and the video decoder are not needed
a.binaries = [b for b in a.binaries if not any(s in b[0] for s in ("opencv_videoio_ffmpeg", "opengl32sw", "_avif"))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="SubOverlay", console=False, upx=False,
          icon="assets/icon.ico", contents_directory="lib")
COLLECT(exe, a.binaries, a.datas, name="SubOverlay", upx=False)
