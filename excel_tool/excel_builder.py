"""GastosBot · Generador de Excel a partir del respaldo CSV.

Uso:
    python excel_builder.py respaldo.csv [-o salida.xlsx] [--titulo "Mi negocio"]
    python excel_builder.py                 (sin argumentos: abre la ventana)

Lee el respaldo completo (⚙️ → Descargar respaldo) o el CSV mensual antiguo y crea un .xlsx con:
Dashboard (KPIs y gráficos), Resumen, Facturas, Abonos, una hoja por mes con movimientos y una hoja
Datos (base de las fórmulas). No usa la red ni la base de datos. Solo depende de xlsxwriter."""
import argparse
import csv
import io
import os
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import xlsxwriter

VERSION = "1.0.0"
CONGELADO = bool(getattr(sys, "frozen", False))     # True dentro del .exe de PyInstaller
SIN_CONSOLA = sys.stdout is None or sys.stderr is None   # .exe "windowed" o pythonw: no hay consola donde escribir
MAX_BYTES = 50 * 1024 * 1024
MAX_FILAS = 500_000
MARCA = "GASTOSBOT"
PELIGRO = ("=", "+", "-", "@", "\t", "\r")
SECC = {"META": 2, "CATEGORIA": 7, "MOVIMIENTO": 10, "TASA": 2, "LIMITE": 2, "FACTURA": 12, "ABONO": 7,
        "ATAJO": 2, "PREFERENCIA": 2}
ORDEN = ["CATEGORIA", "MOVIMIENTO", "TASA", "LIMITE", "FACTURA", "ABONO", "ATAJO", "PREFERENCIA"]
CAB_MENSUAL = ["Fecha", "Tipo", "Categoria", "Descripcion", "Monto_Bs", "Tasa_Aplicada", "Monto_USD", "Ruta"]
MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
MESES_LARGO = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
               "Noviembre", "Diciembre"]
TIPOS = ("gasto", "ingreso", "deposito")
ETIQUETA = {"gasto": "Gasto", "ingreso": "Ingreso", "deposito": "Depósito"}


class ExcelError(ValueError):
    """Error explicable al usuario (archivo inválido, no se puede escribir, etc.)."""


# ------------------------------------------------------------------ entorno: .exe sin consola y rutas
def ruta_recursos(*partes):
    """Carpeta de recursos: dentro del .exe (PyInstaller descomprime en _MEIPASS) o junto al script."""
    base = getattr(sys, "_MEIPASS", None) if CONGELADO else None
    return os.path.join(base or os.path.dirname(os.path.abspath(__file__)), *partes)


def _preparar_salida():
    """Sin consola, sys.stdout/sys.stderr son None y cualquier print() reventaría el programa."""
    for nombre in ("stdout", "stderr"):
        if getattr(sys, nombre) is None:
            setattr(sys, nombre, open(os.devnull, "w", encoding="utf-8"))


def _avisar(mensaje, error=False):
    """Informa al usuario: ventana si no hay consola, texto si la hay. GASTOSBOT_SIN_AVISOS=1 lo silencia (pruebas)."""
    if os.environ.get("GASTOSBOT_SIN_AVISOS"):
        return
    if SIN_CONSOLA:
        try:
            import tkinter as tk
            from tkinter import messagebox
            raiz = tk.Tk(); raiz.withdraw()
            (messagebox.showerror if error else messagebox.showinfo)("GastosBot Excel", mensaje)
            raiz.destroy()
        except Exception:                            # sin tkinter ni consola no hay forma de avisar
            pass
    else:
        print(("ERROR: " if error else "") + mensaje, file=sys.stderr if error else sys.stdout)


# ------------------------------------------------------------------ lectura del CSV
def _desesc(v, legado=False):
    if v[:1] == "'" and (not legado or v[1:2] in PELIGRO):
        return v[1:]
    return v


def _decodificar(datos):
    if isinstance(datos, str):
        return datos.lstrip("\ufeff")
    if len(datos) > MAX_BYTES:
        raise ExcelError("El archivo es demasiado grande.")
    try:
        return datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        return datos.decode("cp1252", errors="replace")


def _fila_err(n, msg):
    raise ExcelError(f"Fila {n}: {msg}" if n else msg)


def _dec(v, n, campo, positivo=False, no_negativo=False):
    try:
        d = Decimal(str(v).strip().replace(",", "."))
    except InvalidOperation:
        _fila_err(n, f"{campo} no es un número («{str(v)[:20]}»).")
    if not d.is_finite() or abs(d) >= Decimal("1e14"):
        _fila_err(n, f"{campo} fuera de rango.")
    if positivo and d <= 0:
        _fila_err(n, f"{campo} debe ser mayor que cero.")
    if no_negativo and d < 0:
        _fila_err(n, f"{campo} no puede ser negativo.")
    return d


def _fecha(v, n, campo="fecha"):
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError:
        _fila_err(n, f"{campo} inválida «{str(v)[:20]}» (se espera AAAA-MM-DD).")


def _filas_csv(texto):
    try:
        filas = [r for r in csv.reader(io.StringIO(texto, newline="")) if any(c.strip() for c in r)]
    except csv.Error as e:
        raise ExcelError(f"El archivo no es un CSV válido ({e}).")
    if len(filas) > MAX_FILAS:
        raise ExcelError("Demasiadas filas.")
    return filas


class Datos:
    """Contenido del CSV ya validado y listo para el Excel."""
    def __init__(self):
        self.saldo_inicial = Decimal(0)
        self.movs = []        # dicts: fecha, tipo, ruta(list), desc, bs, tasa, usd
        self.facturas = []    # dicts
        self.abonos = []      # dicts
        self.origen = "completo"
        self.omitidos_papelera = 0


def _ruta_de(cats, cid):
    out, visto = [], set()
    while cid is not None and cid in cats and cid not in visto:
        visto.add(cid)
        out.append(cats[cid])
        cid = cats[cid]["parent"]
    return list(reversed(out))


def leer_csv(origen):
    """origen: ruta, bytes o texto. Devuelve Datos o lanza ExcelError con un mensaje claro."""
    if isinstance(origen, (bytes, bytearray)):
        datos = bytes(origen)
    elif isinstance(origen, os.PathLike) or (isinstance(origen, str) and origen.strip() and len(origen) < 4096 and not any(ch in origen for ch in "\n\x00")):
        try:
            with open(origen, "rb") as f:
                datos = f.read(MAX_BYTES + 1)
        except OSError as e:
            raise ExcelError(f"No pude abrir el archivo: {e.strerror or e}.")
    else:
        datos = origen
    texto = _decodificar(datos)
    if len(texto) > MAX_BYTES:
        raise ExcelError("El archivo es demasiado grande.")
    filas = _filas_csv(texto)
    if not filas:
        raise ExcelError("El archivo está vacío.")
    p0 = filas[0][0].strip()
    if p0 in SECC or p0 == "FIN":
        return _leer_completo(filas)
    if [c.strip() for c in filas[0][:3]] == CAB_MENSUAL[:3]:
        return _leer_mensual(filas)
    raise ExcelError("No reconozco este archivo. Usa el respaldo de GastosBot (⚙️ → Descargar respaldo).")


def _leer_completo(filas):
    R = {k: [] for k in ORDEN}
    meta, fin = {}, None
    for n, f in enumerate(filas, 1):
        sec = f[0].strip()
        if fin is not None:
            _fila_err(n, "hay datos después de la fila FIN.")
        if sec == "FIN":
            fin = f[1:]
            continue
        if sec not in SECC:
            _fila_err(n, f"sección desconocida «{sec[:20]}».")
        cols = f[1:]
        k = SECC[sec]
        if len(cols) > k and all(not c.strip() for c in cols[k:]):
            cols = cols[:k]
        if len(cols) != k:
            _fila_err(n, f"{sec} debe tener {k} columnas y tiene {len(cols)}.")
        if sec == "META":
            meta[cols[0].strip()] = cols[1].strip()
        else:
            R[sec].append((n, cols))
    if fin is None:
        raise ExcelError("El archivo está incompleto: falta la fila FIN (¿se cortó la descarga?).")
    esperado = dict((c.partition("=")[0].strip(), c.partition("=")[2].strip()) for c in fin)
    for k in ORDEN:
        if esperado.get(k) != str(len(R[k])):
            raise ExcelError(f"El archivo está incompleto o fue modificado: {k} debería tener "
                             f"{esperado.get(k, '?')} filas y tiene {len(R[k])}.")
    if meta.get("formato") != "1":
        raise ExcelError("Versión de respaldo no soportada.")
    d = Datos()
    d.saldo_inicial = _dec(meta.get("saldo_inicial_usd", ""), 0, "saldo_inicial_usd")
    cats = {}
    for n, c in R["CATEGORIA"]:
        if not re.fullmatch(r"\d{1,9}", c[0].strip()):
            _fila_err(n, "id de categoría inválido.")
        cid = int(c[0])
        cats[cid] = {"nombre": _desesc(c[2]).strip() or "(sin nombre)", "parent": int(c[1]) if c[1].strip().isdigit() else None,
                     "local": c[4].strip() == "1"}
    movs_ids = {}
    for n, c in R["MOVIMIENTO"]:
        tipo = c[2].strip()
        if tipo not in TIPOS:
            _fila_err(n, f"tipo inválido «{tipo[:15]}».")
        cid = int(c[3]) if c[3].strip().isdigit() else None
        if cid not in cats:
            _fila_err(n, f"categoría {c[3][:10]} no existe.")
        if c[9].strip():                      # en papelera: no se reporta
            d.omitidos_papelera += 1
            continue
        nodos = _ruta_de(cats, cid)
        m = {"fecha": _fecha(c[1], n), "tipo": tipo, "ruta": [x["nombre"] for x in nodos],
             "local": next((x["nombre"] for x in nodos if x["local"]), ""), "desc": _desesc(c[4]),
             "bs": _dec(c[5], n, "monto_bs", True), "tasa": _dec(c[6], n, "tasa", no_negativo=True), "usd": _dec(c[7], n, "monto_usd", no_negativo=True)}
        d.movs.append(m)
        movs_ids[c[0]] = m
    facs = {}
    for n, c in R["FACTURA"]:
        if c[11].strip():
            d.omitidos_papelera += 1
            continue
        cid = int(c[8]) if c[8].strip().isdigit() else None
        f = {"id": c[0].strip(), "numero": _desesc(c[1]), "prov": _desesc(c[2]), "emision": _fecha(c[3], n, "fecha_emision"),
             "monto": _dec(c[4], n, "monto", True), "moneda": c[5].strip(), "dias": int(c[7]) if c[7].strip().isdigit() else None,
             "ruta": " > ".join(x["nombre"] for x in _ruta_de(cats, cid)), "nota": _desesc(c[9])}
        d.facturas.append(f)
        facs[f["id"]] = f
    for n, c in R["ABONO"]:
        f = facs.get(c[1].strip())
        if c[6].strip() or f is None:        # abono anulado o de factura en papelera
            continue
        d.abonos.append({"fid": f["id"], "numero": f["numero"], "fecha": _fecha(c[2], n), "monto": _dec(c[3], n, "monto", True),
                         "moneda": f["moneda"]})
    d.movs.sort(key=lambda m: m["fecha"])
    return d


def _leer_mensual(filas):
    d = Datos()
    d.origen = "mensual"
    for n, c in enumerate(filas[1:], 2):
        if len(c) != 8:
            _fila_err(n, f"debe tener 8 columnas y tiene {len(c)}.")
        tipo = c[1].strip()
        if tipo not in TIPOS:
            _fila_err(n, f"tipo inválido «{tipo[:15]}».")
        ruta = [p.strip() for p in _desesc(c[7], True).split(">") if p.strip()] or [_desesc(c[2], True).strip() or "(sin categoría)"]
        local = ruta[1] if ruta[0].upper() == "NEGOCIOS" and len(ruta) >= 3 else ""
        d.movs.append({"fecha": _fecha(c[0], n, "Fecha"), "tipo": tipo, "ruta": ruta, "local": local,
                       "desc": _desesc(c[3], True), "bs": _dec(c[4], n, "Monto_Bs", True),
                       "tasa": _dec(c[5], n, "Tasa_Aplicada", no_negativo=True), "usd": _dec(c[6], n, "Monto_USD", no_negativo=True)})
    d.movs.sort(key=lambda m: m["fecha"])
    return d


# ------------------------------------------------------------------ utilidades de libro
def nombre_hoja(base, usados):
    """Nombre válido para Excel: sin []:*?/\\, máx. 31 caracteres, sin comillas en los bordes, único (sin distinguir mayúsculas)."""
    n = re.sub(r"[\[\]:*?/\\\x00-\x1f]", " ", str(base or ""))
    n = re.sub(r"\s+", " ", n).strip().strip("'").strip() or "Hoja"
    if n.lower() == "history":
        n = "Historial"
    n = n[:31].rstrip().rstrip("'") or "Hoja"
    cand, i = n, 2
    while cand.lower() in usados:
        suf = f" ({i})"
        cand = n[:31 - len(suf)].rstrip() + suf
        i += 1
    usados.add(cand.lower())
    return cand


def _f2(x):
    return float(Decimal(x).quantize(Decimal("0.01")))


def _mes_key(f):
    return f"{f.year:04d}-{f.month:02d}"


def _meses_continuos(movs):
    if not movs:
        return []
    a, b = movs[0]["fecha"], movs[-1]["fecha"]
    out, y, m = [], a.year, a.month
    while (y, m) <= (b.year, b.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _etiqueta_mes(key):
    y, m = key.split("-")
    return f"{key} {MESES[int(m) - 1]}"


# ------------------------------------------------------------------ construcción
def construir(datos, salida, titulo="Reporte de gastos", hoy=None):
    """Escribe el .xlsx en `salida` (ruta). Devuelve un dict con lo generado."""
    hoy = hoy or date.today()
    movs = datos.movs
    wb = xlsxwriter.Workbook(str(salida), {"default_format_properties": {"font_name": "Arial", "font_size": 10},
                                           "strings_to_numbers": False, "strings_to_formulas": False,
                                           "strings_to_urls": False})
    wb.set_properties({"title": titulo[:100], "author": "GastosBot", "comments": f"Generado por GastosBot Excel {VERSION}"})
    F = _formatos(wb)
    usados = set()
    ws_dash = wb.add_worksheet(nombre_hoja("Dashboard", usados))
    ws_res = wb.add_worksheet(nombre_hoja("Resumen", usados))
    ws_fac = wb.add_worksheet(nombre_hoja("Facturas", usados))
    ws_abo = wb.add_worksheet(nombre_hoja("Abonos", usados))
    meses_con_datos = sorted({_mes_key(m["fecha"]) for m in movs})
    hojas_mes = {k: wb.add_worksheet(nombre_hoja(_etiqueta_mes(k), usados)) for k in meses_con_datos}
    ws_dat = wb.add_worksheet(nombre_hoja("Datos", usados))

    n = _hoja_datos(wb, ws_dat, movs, F)
    agg = _agregados(datos, hoy)
    _hojas_mensuales(hojas_mes, movs, F)
    _hoja_facturas(wb, ws_fac, ws_abo, datos, F, hoy)
    filas_res = _hoja_resumen(wb, ws_res, agg, F)
    _hoja_dashboard(wb, ws_dash, ws_res, agg, filas_res, datos, titulo, hoy, F)
    ws_dash.activate()
    for ws in hojas_mes.values():
        ws.set_tab_color("#94A3B8")
    ws_dat.set_tab_color("#CBD5E1")
    try:
        wb.close()
    except (OSError, xlsxwriter.exceptions.XlsxWriterException) as e:
        raise ExcelError(f"No pude guardar el archivo (¿está abierto en Excel?): {e}")
    return {"movimientos": n, "meses": len(meses_con_datos), "hojas": len(usados), "facturas": len(datos.facturas),
            "papelera_omitida": datos.omitidos_papelera}


def _formatos(wb):
    base = {"font_name": "Arial", "font_size": 10}
    def fm(**kw):
        return wb.add_format({**base, **kw})
    verde, gris, borde = "#0F766E", "#64748B", "#CBD5E1"
    return {
        "titulo": fm(bold=True, font_size=18, font_color=verde), "sub": fm(font_color=gris, italic=True),
        "h": fm(bold=True, font_color="#FFFFFF", bg_color=verde, border=1, border_color=borde, align="center", valign="vcenter", text_wrap=True),
        "txt": fm(border=1, border_color=borde), "txtw": fm(border=1, border_color=borde, text_wrap=True, valign="top"),
        "fecha": fm(num_format="dd/mm/yyyy", border=1, border_color=borde, align="center"),
        "usd": fm(num_format='$#,##0.00;[Red]-$#,##0.00;"-"', border=1, border_color=borde),
        "bs": fm(num_format='#,##0.00;[Red]-#,##0.00;"-"', border=1, border_color=borde),
        "tasa": fm(num_format="#,##0.0000", border=1, border_color=borde),
        "int": fm(num_format="#,##0", border=1, border_color=borde, align="center"),
        "pct": fm(num_format="0.0%", border=1, border_color=borde, align="center"),
        "tot_t": fm(bold=True, bg_color="#E2E8F0", border=1, border_color=borde),
        "tot_usd": fm(bold=True, bg_color="#E2E8F0", border=1, border_color=borde, num_format='$#,##0.00;[Red]-$#,##0.00;"-"'),
        "kpi_l": fm(font_color=gris, font_size=9, bg_color="#F1F5F9", top=1, left=1, right=1, border_color=borde, align="center", valign="vcenter"),
        "kpi_usd": fm(bold=True, font_size=16, font_color=verde, bg_color="#F1F5F9", bottom=1, left=1, right=1, border_color=borde, align="center", valign="vcenter", num_format="$#,##0.00"),
        "kpi_int": fm(bold=True, font_size=16, font_color=verde, bg_color="#F1F5F9", bottom=1, left=1, right=1, border_color=borde, align="center", valign="vcenter", num_format="#,##0"),
        "kpi_txt": fm(bold=True, font_size=11, font_color=verde, bg_color="#F1F5F9", bottom=1, left=1, right=1, border_color=borde, align="center", valign="vcenter", text_wrap=True),
        "entrada": fm(font_color="#0000FF", bg_color="#FEF9C3", border=1, border_color=borde, num_format="$#,##0.00"),
        "nota": fm(font_color=gris, italic=True, font_size=9, text_wrap=True, valign="top"),
        "sec": fm(bold=True, font_size=12, font_color=verde),
    }


def _hoja_datos(wb, ws, movs, F):
    cab = ["Fecha", "Mes", "Tipo", "Categoría", "Ruta", "Raíz", "Local", "Descripción", "Monto Bs", "Tasa", "Monto USD"]
    for c, t in enumerate(cab):
        ws.write_string(0, c, t, F["h"])
    for i, m in enumerate(movs, 1):
        ws.write_datetime(i, 0, datetime.combine(m["fecha"], datetime.min.time()), F["fecha"])
        ws.write_string(i, 1, _mes_key(m["fecha"]), F["txt"])
        ws.write_string(i, 2, m["tipo"], F["txt"])
        ws.write_string(i, 3, m["ruta"][-1], F["txt"])
        ws.write_string(i, 4, " > ".join(m["ruta"]), F["txt"])
        ws.write_string(i, 5, m["ruta"][0], F["txt"])
        ws.write_string(i, 6, m.get("local", ""), F["txt"])
        ws.write_string(i, 7, m["desc"] or "", F["txt"])
        ws.write_number(i, 8, _f2(m["bs"]), F["bs"])
        ws.write_number(i, 9, float(m["tasa"]), F["tasa"])
        ws.write_number(i, 10, _f2(m["usd"]), F["usd"])
    ultimo = max(len(movs), 1) + 1                # con 0 movimientos queda una fila vacía para que los rangos existan
    for nombre, col in (("d_mes", "B"), ("d_tipo", "C"), ("d_ruta", "E"), ("d_raiz", "F"), ("d_local", "G"), ("d_usd", "K"), ("d_bs", "I")):
        wb.define_name(nombre, f"=Datos!${col}$2:${col}${ultimo}")
    ws.autofilter(0, 0, max(len(movs), 1), len(cab) - 1)
    ws.freeze_panes(1, 0)
    for c, w in enumerate([12, 9, 10, 22, 36, 14, 18, 36, 14, 11, 14]):
        ws.set_column(c, c, w)
    return len(movs)


def _hojas_mensuales(hojas, movs, F):
    por_mes = defaultdict(list)
    for m in movs:
        por_mes[_mes_key(m["fecha"])].append(m)
    for key, ws in hojas.items():
        filas = por_mes[key]
        y, mm = key.split("-")
        ws.write_string(0, 0, f"{MESES_LARGO[int(mm) - 1]} {y}", F["titulo"])
        ws.write_string(1, 0, f"{len(filas)} movimientos · montos en USD salvo la columna Bs", F["sub"])
        cab = ["Fecha", "Tipo", "Categoría", "Ruta", "Descripción", "Monto Bs", "Tasa", "Monto USD"]
        for c, t in enumerate(cab):
            ws.write_string(3, c, t, F["h"])
        for i, m in enumerate(filas, 4):
            ws.write_datetime(i, 0, datetime.combine(m["fecha"], datetime.min.time()), F["fecha"])
            ws.write_string(i, 1, ETIQUETA[m["tipo"]], F["txt"])
            ws.write_string(i, 2, m["ruta"][-1], F["txt"])
            ws.write_string(i, 3, " > ".join(m["ruta"]), F["txt"])
            ws.write_string(i, 4, m["desc"] or "", F["txt"])
            ws.write_number(i, 5, _f2(m["bs"]), F["bs"])
            ws.write_number(i, 6, float(m["tasa"]), F["tasa"])
            ws.write_number(i, 7, _f2(m["usd"]), F["usd"])
        ini, fin = 5, 4 + len(filas)                       # filas de Excel (1-based) de los datos
        r = fin + 1
        suma = {t: sum((x["usd"] for x in filas if x["tipo"] == t), Decimal(0)) for t in TIPOS}
        for k, (t, nombre) in enumerate((("gasto", "Total gastos"), ("ingreso", "Total ingresos"), ("deposito", "Total depósitos"))):
            ws.write_string(r + k, 6, nombre, F["tot_t"])
            ws.write_formula(r + k, 7, f'=SUMIFS($H${ini}:$H${fin},$B${ini}:$B${fin},"{ETIQUETA[t]}")', F["tot_usd"], _f2(suma[t]))
        ws.write_string(r + 3, 6, "Neto del mes", F["tot_t"])
        ws.write_formula(r + 3, 7, f"=H{r + 2}+H{r + 3}-H{r + 1}", F["tot_usd"], _f2(suma["ingreso"] + suma["deposito"] - suma["gasto"]))
        ws.autofilter(3, 0, fin - 1, len(cab) - 1)
        ws.freeze_panes(4, 0)
        for c, w in enumerate([12, 11, 22, 36, 36, 14, 11, 14]):
            ws.set_column(c, c, w)


def _agregados(datos, hoy):
    movs = datos.movs
    def suma(pred):
        return sum((m["usd"] for m in movs if pred(m)), Decimal(0))
    a = {"gas": suma(lambda m: m["tipo"] == "gasto"), "ing": suma(lambda m: m["tipo"] == "ingreso"),
         "dep": suma(lambda m: m["tipo"] == "deposito")}
    meses = []
    for k in _meses_continuos(movs):
        fm = [m for m in movs if _mes_key(m["fecha"]) == k]
        g = sum((m["usd"] for m in fm if m["tipo"] == "gasto"), Decimal(0))
        i = sum((m["usd"] for m in fm if m["tipo"] == "ingreso"), Decimal(0))
        d = sum((m["usd"] for m in fm if m["tipo"] == "deposito"), Decimal(0))
        meses.append({"key": k, "gas": g, "ing": i, "dep": d, "n": len(fm)})
    a["meses"] = meses
    cat = defaultdict(lambda: [Decimal(0), 0])
    for m in movs:
        if m["tipo"] == "gasto":
            r = cat[" > ".join(m["ruta"])]
            r[0] += m["usd"]; r[1] += 1
    a["cats"] = sorted(((k, v[0], v[1]) for k, v in cat.items()), key=lambda x: (-x[1], x[0]))
    raiz = {}
    for m in movs:
        r = raiz.setdefault(m["ruta"][0], [Decimal(0), Decimal(0)])
        if m["tipo"] == "gasto":
            r[0] += m["usd"]
        else:
            r[1] += m["usd"]
    a["raices"] = sorted(raiz.items(), key=lambda x: x[0])
    loc = {}
    for m in movs:
        if m.get("local"):
            r = loc.setdefault(m["local"], [Decimal(0), Decimal(0)])
            if m["tipo"] == "gasto":
                r[0] += m["usd"]
            else:
                r[1] += m["usd"]
    a["locales"] = sorted(loc.items(), key=lambda x: (-x[1][0], x[0]))
    return a


def _hoja_resumen(wb, ws, a, F):
    """Devuelve las filas (Excel, 1-based) de cada tabla para que el Dashboard las referencie."""
    ws.write_string(0, 0, "Resumen", F["titulo"])
    ws.write_string(1, 0, "Todas las cifras son fórmulas sobre la hoja Datos (USD).", F["sub"])
    pos = {}
    r = 3
    ws.write_string(r, 0, "Por mes", F["sec"]); r += 1
    for c, t in enumerate(["Mes", "Gastos", "Ingresos", "Depósitos", "Neto", "Movimientos"]):
        ws.write_string(r, c, t, F["h"])
    r += 1
    pos["mes_ini"] = r + 1
    for m in a["meses"]:
        x = r + 1
        ws.write_string(r, 0, m["key"], F["txt"])
        for c, (t, key) in enumerate((("gasto", "gas"), ("ingreso", "ing"), ("deposito", "dep")), 1):
            ws.write_formula(r, c, f'=SUMPRODUCT((d_mes=$A{x})*(d_tipo="{t}")*d_usd)', F["usd"], _f2(m[key]))
        ws.write_formula(r, 4, f"=C{x}+D{x}-B{x}", F["usd"], _f2(m["ing"] + m["dep"] - m["gas"]))
        ws.write_formula(r, 5, f"=SUMPRODUCT(--(d_mes=$A{x}))", F["int"], m["n"])
        r += 1
    pos["mes_fin"] = max(r, pos["mes_ini"])
    if not a["meses"]:
        ws.write_string(r, 0, "Sin movimientos", F["sub"]); r += 1
    r += 1
    ws.write_string(r, 0, "Gastos por categoría", F["sec"]); r += 1
    for c, t in enumerate(["Categoría (ruta)", "Gastos", "% del gasto", "Movimientos"]):
        ws.write_string(r, c, t, F["h"])
    r += 1
    pos["cat_ini"] = r + 1
    total = a["gas"]
    for ruta, usd, n in a["cats"]:
        x = r + 1
        ws.write_string(r, 0, ruta, F["txt"])
        ws.write_formula(r, 1, f'=SUMPRODUCT((d_ruta=$A{x})*(d_tipo="gasto")*d_usd)', F["usd"], _f2(usd))
        ws.write_formula(r, 2, f"=IF(SUMIFS(d_usd,d_tipo,\"gasto\")=0,0,B{x}/SUMIFS(d_usd,d_tipo,\"gasto\"))", F["pct"], float(usd / total) if total else 0.0)
        ws.write_formula(r, 3, f'=SUMPRODUCT((d_ruta=$A{x})*(d_tipo="gasto"))', F["int"], n)
        r += 1
    pos["cat_fin"] = max(r, pos["cat_ini"])
    if not a["cats"]:
        ws.write_string(r, 0, "Sin gastos", F["sub"]); r += 1
    r += 1
    ws.write_string(r, 0, "Por raíz (PERSONAL / NEGOCIOS)", F["sec"]); r += 1
    for c, t in enumerate(["Raíz", "Gastos", "Ingresos y depósitos"]):
        ws.write_string(r, c, t, F["h"])
    r += 1
    pos["raiz_ini"] = r + 1
    for nombre, (g, i) in a["raices"]:
        x = r + 1
        ws.write_string(r, 0, nombre, F["txt"])
        ws.write_formula(r, 1, f'=SUMPRODUCT((d_raiz=$A{x})*(d_tipo="gasto")*d_usd)', F["usd"], _f2(g))
        ws.write_formula(r, 2, f'=SUMPRODUCT((d_raiz=$A{x})*(d_tipo<>"gasto")*(d_tipo<>"")*d_usd)', F["usd"], _f2(i))
        r += 1
    pos["raiz_fin"] = max(r, pos["raiz_ini"])
    if a["locales"]:
        r += 1
        ws.write_string(r, 0, "Por local", F["sec"]); r += 1
        for c, t in enumerate(["Local", "Gastos", "Ingresos y depósitos"]):
            ws.write_string(r, c, t, F["h"])
        r += 1
        for nombre, (g, i) in a["locales"]:
            x = r + 1
            ws.write_string(r, 0, nombre, F["txt"])
            ws.write_formula(r, 1, f'=SUMPRODUCT((d_local=$A{x})*(d_tipo="gasto")*d_usd)', F["usd"], _f2(g))
            ws.write_formula(r, 2, f'=SUMPRODUCT((d_local=$A{x})*(d_tipo<>"gasto")*(d_tipo<>"")*d_usd)', F["usd"], _f2(i))
            r += 1
    ws.set_column(0, 0, 44); ws.set_column(1, 5, 16)
    ws.freeze_panes(3, 0)
    return pos


def _estado(f, pagado, hoy):
    falta = f["monto"] - pagado
    if falta <= 0:
        return "Pagada"
    if f["dias"] is not None and f["emision"].toordinal() + f["dias"] < hoy.toordinal():
        return "Vencida"
    return "Pendiente"


def _hoja_facturas(wb, ws, wa, datos, F, hoy):
    facs, abos = datos.facturas, datos.abonos
    ws.write_string(0, 0, "Facturas", F["titulo"])
    ws.write_string(1, 0, "Montos en la moneda de cada factura. Pagado = suma de la hoja Abonos. Estado se recalcula con la fecha de hoy.", F["sub"])
    cab = ["ID", "Número", "Proveedor", "Emisión", "Monto", "Moneda", "Días crédito", "Vence", "Pagado", "Faltante", "Estado", "Categoría", "Nota"]
    for c, t in enumerate(cab):
        ws.write_string(3, c, t, F["h"])
    pag = defaultdict(lambda: Decimal(0))
    for a in abos:
        pag[a["fid"]] += a["monto"]
    for i, f in enumerate(facs, 4):
        x = i + 1
        p = pag[f["id"]]
        ws.write_number(i, 0, int(f["id"]) if f["id"].isdigit() else 0, F["int"])
        ws.write_string(i, 1, f["numero"], F["txt"]); ws.write_string(i, 2, f["prov"], F["txt"])
        ws.write_datetime(i, 3, datetime.combine(f["emision"], datetime.min.time()), F["fecha"])
        ws.write_number(i, 4, _f2(f["monto"]), F["bs"]); ws.write_string(i, 5, f["moneda"].upper(), F["txt"])
        if f["dias"] is None:
            ws.write_blank(i, 6, None, F["int"])
        else:
            ws.write_number(i, 6, f["dias"], F["int"])
        venc = datetime.fromordinal(f["emision"].toordinal() + f["dias"]) if f["dias"] is not None else None
        ws.write_formula(i, 7, f'=IF(G{x}="","",D{x}+G{x})', F["fecha"], (venc - datetime(1899, 12, 30)).days if venc else "")
        ws.write_formula(i, 8, f"=SUMPRODUCT((a_fid=A{x})*a_monto)", F["bs"], _f2(p))
        ws.write_formula(i, 9, f"=MAX(E{x}-I{x},0)", F["bs"], _f2(max(f["monto"] - p, 0)))
        ws.write_formula(i, 10, f'=IF(J{x}<=0,"Pagada",IF(AND(H{x}<>"",H{x}<TODAY()),"Vencida","Pendiente"))', F["txt"], _estado(f, p, hoy))
        ws.write_string(i, 11, f["ruta"], F["txt"]); ws.write_string(i, 12, f["nota"] or "", F["txt"])
    ultimo = max(len(facs), 1) + 4
    wb.define_name("f_estado", f"=Facturas!$K$5:$K${ultimo}")
    if not facs:
        ws.write_string(4, 0, "Sin facturas", F["sub"])
    ws.freeze_panes(4, 0)
    ws.autofilter(3, 0, max(3 + len(facs), 4), len(cab) - 1)
    for c, w in enumerate([7, 14, 26, 12, 14, 9, 10, 12, 14, 14, 12, 30, 30]):
        ws.set_column(c, c, w)
    wa.write_string(0, 0, "Abonos", F["titulo"])
    for c, t in enumerate(["ID factura", "Número", "Fecha", "Monto", "Moneda"]):
        wa.write_string(2, c, t, F["h"])
    for i, a in enumerate(abos, 3):
        wa.write_number(i, 0, int(a["fid"]) if a["fid"].isdigit() else 0, F["int"])
        wa.write_string(i, 1, a["numero"], F["txt"])
        wa.write_datetime(i, 2, datetime.combine(a["fecha"], datetime.min.time()), F["fecha"])
        wa.write_number(i, 3, _f2(a["monto"]), F["bs"]); wa.write_string(i, 4, a["moneda"].upper(), F["txt"])
    ult = max(len(abos), 1) + 3
    wb.define_name("a_fid", f"=Abonos!$A$4:$A${ult}")
    wb.define_name("a_monto", f"=Abonos!$D$4:$D${ult}")
    wa.freeze_panes(3, 0)
    for c, w in enumerate([11, 16, 12, 14, 9]):
        wa.set_column(c, c, w)


def _hoja_dashboard(wb, ws, wr, a, pos, datos, titulo, hoy, F):
    movs = datos.movs
    ws.hide_gridlines(2)
    ws.set_landscape(); ws.fit_to_pages(1, 0); ws.set_paper(9)
    ws.set_column(0, 0, 2); ws.set_column(1, 8, 17)
    ws.merge_range(0, 1, 0, 8, titulo, F["titulo"])
    periodo = (f"{movs[0]['fecha']:%d/%m/%Y} – {movs[-1]['fecha']:%d/%m/%Y}" if movs else "sin movimientos")
    ws.merge_range(1, 1, 1, 8, f"Período: {periodo} · Generado el {hoy:%d/%m/%Y} · Montos en USD", F["sub"])
    ws.write_string(3, 1, "Saldo inicial (USD):", F["tot_t"])
    ws.write_number(3, 2, _f2(datos.saldo_inicial), F["entrada"])
    ws.write_string(3, 3, "← dato del respaldo (celda editable)", F["nota"])
    gas, ing, dep = a["gas"], a["ing"], a["dep"]
    saldo = datos.saldo_inicial + ing + dep - gas
    meses_act = sum(1 for m in a["meses"] if m["n"] > 0)
    prom = gas / meses_act if meses_act else Decimal(0)
    top_cat = a["cats"][0][0] if a["cats"] else "-"
    top_mes = max(a["meses"], key=lambda m: (m["gas"], m["key"]))["key"] if a["meses"] and gas > 0 else "-"
    pend = sum(1 for f in datos.facturas if _estado(f, sum((x["monto"] for x in datos.abonos if x["fid"] == f["id"]), Decimal(0)), hoy) != "Pagada")
    mi, mf, ci, cf = pos["mes_ini"], pos["mes_fin"], pos["cat_ini"], pos["cat_fin"]
    kpis = [
        ("Gastos totales", '=SUMIFS(d_usd,d_tipo,"gasto")', _f2(gas), "kpi_usd"),
        ("Ingresos", '=SUMIFS(d_usd,d_tipo,"ingreso")', _f2(ing), "kpi_usd"),
        ("Depósitos", '=SUMIFS(d_usd,d_tipo,"deposito")', _f2(dep), "kpi_usd"),
        ("Saldo estimado", '=$C$4+SUMIFS(d_usd,d_tipo,"ingreso")+SUMIFS(d_usd,d_tipo,"deposito")-SUMIFS(d_usd,d_tipo,"gasto")', _f2(saldo), "kpi_usd"),
        ("Movimientos", '=COUNTIF(d_tipo,"?*")', len(movs), "kpi_int"),
        ("Gasto promedio mensual", f'=IFERROR(SUMIFS(d_usd,d_tipo,"gasto")/COUNTIF(Resumen!$F${mi}:$F${mf},">0"),0)', _f2(prom), "kpi_usd"),
        ("Categoría con más gasto", f'=IF(SUM(Resumen!$B${ci}:$B${cf})=0,"-",INDEX(Resumen!$A${ci}:$A${cf},MATCH(MAX(Resumen!$B${ci}:$B${cf}),Resumen!$B${ci}:$B${cf},0)))', top_cat, "kpi_txt"),
        ("Mes con más gasto", f'=IF(SUM(Resumen!$B${mi}:$B${mf})=0,"-",INDEX(Resumen!$A${mi}:$A${mf},MATCH(MAX(Resumen!$B${mi}:$B${mf}),Resumen!$B${mi}:$B${mf},0)))', top_mes, "kpi_txt"),
    ]
    for k, (lab, formula, val, fmt) in enumerate(kpis):
        col = 1 + (k % 4) * 2
        fila = 5 + (k // 4) * 3
        ws.merge_range(fila, col, fila, col + 1, lab, F["kpi_l"])
        ws.merge_range(fila + 1, col, fila + 1, col + 1, "", F[fmt])
        ws.write_formula(fila + 1, col, formula, F[fmt], val)
        ws.set_row(fila + 1, 30)
    ws.merge_range(11, 1, 11, 2, "Facturas por pagar", F["kpi_l"])
    ws.merge_range(12, 1, 12, 2, "", F["kpi_int"])
    ws.write_formula(12, 1, '=COUNTIF(f_estado,"Pendiente")+COUNTIF(f_estado,"Vencida")', F["kpi_int"], pend)
    ws.set_row(12, 30)
    if not movs:
        ws.merge_range(14, 1, 14, 8, "No hay movimientos para graficar.", F["sub"])
        return
    ch = wb.add_chart({"type": "column"})
    for nombre, col, color in (("Gastos", 1, "#EF4444"), ("Ingresos", 2, "#10B981"), ("Depósitos", 3, "#3B82F6")):
        ch.add_series({"name": nombre, "categories": ["Resumen", mi - 1, 0, mf - 1, 0], "values": ["Resumen", mi - 1, col, mf - 1, col], "fill": {"color": color}})
    ch.set_title({"name": "Gastos, ingresos y depósitos por mes (USD)", "name_font": {"size": 11}})
    ch.set_legend({"position": "bottom"}); ch.set_size({"width": 560, "height": 300}); ch.set_chartarea({"border": {"color": "#CBD5E1"}})
    ws.insert_chart(14, 1, ch)
    top = min(10, len(a["cats"]))
    ch2 = wb.add_chart({"type": "bar"})
    if top:
        ch2.add_series({"name": "Gastos", "categories": ["Resumen", ci - 1, 0, ci - 2 + top, 0], "values": ["Resumen", ci - 1, 1, ci - 2 + top, 1], "fill": {"color": "#0F766E"}})
        ch2.set_title({"name": f"Top {top} categorías de gasto (USD)", "name_font": {"size": 11}})
        ch2.set_legend({"none": True}); ch2.set_y_axis({"reverse": True}); ch2.set_size({"width": 560, "height": 300}); ch2.set_chartarea({"border": {"color": "#CBD5E1"}})
        ws.insert_chart(14, 5, ch2)
    ri, rf = pos["raiz_ini"], pos["raiz_fin"]
    if any(g > 0 for _, (g, _i) in a["raices"]):
        ch3 = wb.add_chart({"type": "pie"})
        ch3.add_series({"name": "Gastos por raíz", "categories": ["Resumen", ri - 1, 0, rf - 1, 0], "values": ["Resumen", ri - 1, 1, rf - 1, 1],
                        "data_labels": {"percentage": True}})
        ch3.set_title({"name": "Gastos: reparto por raíz", "name_font": {"size": 11}})
        ch3.set_size({"width": 560, "height": 300}); ch3.set_legend({"position": "bottom"}); ch3.set_chartarea({"border": {"color": "#CBD5E1"}})
        ws.insert_chart(31, 1, ch3)
    ws.merge_range(31, 5, 36, 8, "Notas: las cifras de este panel son fórmulas sobre la hoja Datos. "
                   "Los movimientos borrados (papelera) no se incluyen. Para recalcular con otro saldo inicial edita la celda amarilla.", F["nota"])


# ------------------------------------------------------------------ línea de comandos y ventana
def generar(entrada, salida=None, titulo="Reporte de gastos", hoy=None):
    """Lee el CSV y escribe el .xlsx. Devuelve (ruta_salida, info)."""
    datos = leer_csv(entrada)
    if salida is None:
        base = os.path.splitext(str(entrada))[0] if isinstance(entrada, (str, os.PathLike)) and os.path.exists(str(entrada)) else "gastosbot"
        salida = base + ".xlsx"
    salida = str(salida)
    if not salida.lower().endswith(".xlsx"):
        salida += ".xlsx"
    info = construir(datos, salida, titulo, hoy)
    info["origen"] = datos.origen
    return salida, info


def _cli(argv):
    p = argparse.ArgumentParser(prog="excel_builder", description="Convierte el respaldo CSV de GastosBot en un Excel.")
    p.add_argument("csv", help="respaldo CSV (⚙️ → Descargar respaldo) o CSV mensual antiguo")
    p.add_argument("-o", "--salida", help="ruta del .xlsx (por defecto, junto al CSV)")
    p.add_argument("--titulo", default="Reporte de gastos", help="título del Dashboard (p. ej. el nombre del cliente)")
    p.add_argument("--version", action="version", version=f"GastosBot Excel {VERSION}")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        if e.code not in (0, None):
            _avisar("Uso: GastosBotExcel archivo.csv [-o salida.xlsx] [--titulo \"Nombre\"]", error=True)
        return int(e.code or 0) if isinstance(e.code, int) else 0
    try:
        ruta, info = generar(a.csv, a.salida, a.titulo)
    except ExcelError as e:
        _avisar(str(e), error=True)
        return 1
    except Exception as e:                           # un .exe nunca debe cerrarse en silencio
        _avisar(f"Error inesperado: {e}", error=True)
        return 1
    _avisar(f"Listo: {ruta} — {info['movimientos']} movimientos, {info['meses']} meses, {info['hojas']} hojas.")
    return 0


def _ventana():  # pragma: no cover - requiere pantalla
    import tkinter as tk
    from tkinter import filedialog, messagebox
    root = tk.Tk()
    root.title(f"GastosBot · Generador de Excel {VERSION}")
    root.geometry("520x230"); root.resizable(False, False)
    try:
        root.iconbitmap(ruta_recursos("gastosbot.ico"))     # solo Windows; si falta, ícono por defecto
    except Exception:
        pass
    ruta, titulo = tk.StringVar(), tk.StringVar(value="Reporte de gastos")
    tk.Label(root, text="Respaldo CSV:").grid(row=0, column=0, sticky="w", padx=12, pady=(16, 4))
    tk.Entry(root, textvariable=ruta, width=46).grid(row=1, column=0, padx=12, sticky="w")
    tk.Button(root, text="Buscar…", command=lambda: ruta.set(filedialog.askopenfilename(filetypes=[("CSV", "*.csv"), ("Todos", "*.*")]) or ruta.get())).grid(row=1, column=1)
    tk.Label(root, text="Título del Dashboard:").grid(row=2, column=0, sticky="w", padx=12, pady=(12, 4))
    tk.Entry(root, textvariable=titulo, width=46).grid(row=3, column=0, padx=12, sticky="w")

    def crear():
        if not ruta.get():
            messagebox.showwarning("GastosBot", "Elige primero el archivo CSV."); return
        destino = filedialog.asksaveasfilename(defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")], initialfile=os.path.splitext(os.path.basename(ruta.get()))[0] + ".xlsx")
        if not destino:
            return
        try:
            salida, info = generar(ruta.get(), destino, titulo.get().strip() or "Reporte de gastos")
        except ExcelError as e:
            messagebox.showerror("GastosBot", str(e)); return
        except Exception as e:                       # nunca cerrar la ventana sin avisar
            messagebox.showerror("GastosBot", f"Error inesperado: {e}"); return
        messagebox.showinfo("GastosBot", f"Excel creado:\n{salida}\n{info['movimientos']} movimientos en {info['meses']} meses.")
        try:
            os.startfile(salida)                    # solo Windows
        except (AttributeError, OSError):
            pass
    tk.Button(root, text="Crear Excel", width=18, command=crear).grid(row=4, column=0, pady=18, padx=12, sticky="w")
    root.mainloop()


def main(argv=None):
    _preparar_salida()
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        return _cli(argv)
    try:
        _ventana()
    except ImportError:
        _avisar("Esta instalación no tiene ventana (tkinter). Usa: excel_builder.py respaldo.csv", error=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
