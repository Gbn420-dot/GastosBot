# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: un solo .exe sin consola (GastosBotExcel.exe). Se ejecuta desde cualquier carpeta:
#   pyinstaller --noconfirm --clean --distpath windows/dist --workpath windows/build windows/excel_builder.spec
import os
import sys

RAIZ = os.path.abspath(os.path.join(SPECPATH, ".."))          # SPECPATH lo define PyInstaller
ICONO = os.path.join(RAIZ, "windows", "gastosbot.ico")
VERSION = os.path.join(RAIZ, "windows", "version_info.txt")
EN_WINDOWS = sys.platform == "win32"

a = Analysis(
    [os.path.join(RAIZ, "excel_tool", "excel_builder.py")],
    pathex=[os.path.join(RAIZ, "excel_tool")],
    binaries=[],
    datas=[(ICONO, ".")],                                      # ícono de la ventana (ruta_recursos)
    hiddenimports=["xlsxwriter", "tkinter", "tkinter.filedialog", "tkinter.messagebox"],
    hookspath=[], runtime_hooks=[],
    excludes=["numpy", "pandas", "scipy", "matplotlib", "PIL", "openpyxl", "pytest", "IPython", "unittest", "pydoc",
              "xmlrpc", "sqlalchemy", "flask"],            # nada de la app web ni de las pruebas va en el .exe
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="GastosBotExcel",
    debug=False, bootloader_ignore_signals=False, strip=False,
    upx=False,                                                 # UPX dispara falsos positivos de antivirus
    console=False,                                             # sin caja de consola
    icon=ICONO if EN_WINDOWS else None,
    version=VERSION if EN_WINDOWS else None,
    disable_windowed_traceback=False, argv_emulation=False,
)
