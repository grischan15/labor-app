# PyInstaller spec: one folder "Labor-App" with Labor-App.exe, no console window.
# Build with packaging/bauen.ps1 (runs from apps/labor-app).
import os

from PyInstaller.utils.hooks import collect_all, collect_data_files

datas, binaries, hiddenimports = [], [], []
for paket in ("rapidocr", "onnxruntime", "pypdfium2", "pypdfium2_raw", "pdfminer", "pdfplumber", "docx"):
    d, b, h = collect_all(paket)
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("labor_app")  # templates, static files, text templates
hiddenimports += ["labor_app.web.app", "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
                  "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on"]

a = Analysis(
    ["start_frozen.py"],
    pathex=["../src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "reportlab", "httpx"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Labor-App", console=False, upx=False,
          icon=os.environ.get("LABOR_ICON") or "labor-app.ico")
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="Labor-App")
