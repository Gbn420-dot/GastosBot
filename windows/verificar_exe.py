"""Prueba de humo de GastosBotExcel.exe (o de cualquier ejecutable equivalente).

Uso:  python windows/verificar_exe.py ruta\\GastosBotExcel.exe
Genera un Excel con el CSV de ejemplo y lo compara celda por celda con el generado desde el código fuente;
luego comprueba que un CSV dañado termina con código 1 y sin dejar un .xlsx a medias. Código de salida 0 = todo bien."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "excel_tool"))
import excel_builder as XB  # noqa: E402
import openpyxl  # noqa: E402


def celdas(ruta):
    wb = openpyxl.load_workbook(ruta, data_only=True)
    return {ws.title: [[c.value for c in fila] for fila in ws.iter_rows()] for ws in wb.worksheets}


def main(exe):
    exe = str(Path(exe).resolve())
    csv = RAIZ / "windows" / "ejemplo" / "respaldo_ejemplo.csv"
    env = dict(os.environ, GASTOSBOT_SIN_AVISOS="1")             # el .exe no debe abrir ventanas en CI
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        r = subprocess.run([exe, str(csv), "-o", str(d / "exe.xlsx"), "--titulo", "Prueba"], env=env, timeout=180)
        if r.returncode != 0 or not (d / "exe.xlsx").exists():
            print(f"FALLO: el .exe terminó con código {r.returncode} y no creó el Excel"); return 1
        XB.generar(str(csv), d / "ref.xlsx", "Prueba")
        a, b = celdas(d / "exe.xlsx"), celdas(d / "ref.xlsx")
        if list(a) != list(b):
            print("FALLO: las hojas del .exe no coinciden con las del código fuente:", list(a), list(b)); return 1
        for hoja in a:
            if a[hoja] != b[hoja]:
                print(f"FALLO: la hoja {hoja} difiere entre el .exe y el código fuente"); return 1
        malo = d / "malo.csv"; malo.write_text("esto no es un respaldo", encoding="utf-8")
        r = subprocess.run([exe, str(malo), "-o", str(d / "malo.xlsx")], env=env, timeout=120)
        if r.returncode != 1 or (d / "malo.xlsx").exists():
            print(f"FALLO: un CSV inválido debía terminar con código 1 y sin archivo (código {r.returncode})"); return 1
        r = subprocess.run([exe, str(d / "no_existe.csv")], env=env, timeout=120)
        if r.returncode != 1:
            print("FALLO: un archivo inexistente debía terminar con código 1"); return 1
    print(f"OK: {exe} genera el mismo Excel que el código fuente ({len(a)} hojas) y rechaza entradas inválidas.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__); sys.exit(2)
    sys.exit(main(sys.argv[1]))
