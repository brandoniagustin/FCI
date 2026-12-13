"""
FCI: planilla diaria de la CAFCI (Cámara Argentina de Fondos Comunes de Inversión).

Baja la planilla (xlsx) y genera:
- data/fondos.json   todas las clases con patrimonio: rendimientos, patrimonio, suscripciones netas, etc.
- data/historia.json patrimonio total de la industria por tipo de fondo, un punto por día de datos.

Uso:  python scripts/fci.py
"""
import io
import json
import os
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from html import unescape

import requests

ART = timezone(timedelta(hours=-3))
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(RAIZ, "data")
URL = "https://api.pub.cafci.org.ar/pb_get"
UA = {"User-Agent": "Mozilla/5.0 (compatible; FCI/1.0; +https://brandoniagustin.github.io/)",
      "Referer": "https://www.cafci.org.ar/"}

# columnas de la planilla
COLS = {"A": "nombre", "B": "moneda", "C": "region", "D": "horizonte", "E": "fecha", "F": "vcp", "G": "vcp_ant",
        "H": "var_d", "I": "vcp_pesos", "J": "var_m", "K": "var_a", "L": "var_12", "M": "cuotas", "N": "cuotas_ant",
        "O": "pn", "P": "pn_ant", "R": "depositaria", "T": "calificacion", "U": "id", "X": "gerente",
        "AE": "hon_sg", "AF": "hon_sd", "AL": "plazo", "AR": "minimo"}
MONEDA = {"ARS": "ARS", "USD": "USD", "USB": "USD billete"}
FIN = re.compile(r"^Fondos L[ií]quidos, con rescate", re.I)   # de acá en adelante son anexos


def ahora():
    return datetime.now(ART)


def leer(nombre, defecto):
    try:
        with open(os.path.join(DATA, nombre), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return defecto


def guardar(nombre, doc):
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, nombre), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))


def num(v):
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def fecha_corta(s):
    """'11/12/26' -> date"""
    m = re.match(r"(\d\d)/(\d\d)/(\d\d)$", s or "")
    return date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None


def filas_xlsx(contenido):
    """Devuelve las filas de la primera hoja como dicts {columna: valor} (texto)."""
    z = zipfile.ZipFile(io.BytesIO(contenido))
    hoja = next(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))
    xml = z.read(hoja).decode("utf-8")
    compartidos = []
    if "xl/sharedStrings.xml" in z.namelist():
        ss = z.read("xl/sharedStrings.xml").decode("utf-8")
        compartidos = [unescape(re.sub(r"<[^>]+>", "", si)) for si in re.findall(r"<si>(.*?)</si>", ss, re.S)]
    for fila in re.finditer(r"<row [^>]*>(.*?)</row>", xml, re.S):
        d = {}
        for c in re.finditer(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', fila.group(1), re.S):
            col, attrs, cuerpo = c.group(1), c.group(2), c.group(3) or ""
            m = re.search(r"<v>(.*?)</v>", cuerpo, re.S) or re.search(r"<t[^>]*>(.*?)</t>", cuerpo, re.S)
            v = unescape(m.group(1)) if m else ""
            if 't="s"' in attrs and v.isdigit() and int(v) < len(compartidos):
                v = compartidos[int(v)]
            d[col] = v
        yield d


def procesar(contenido):
    fechas, fondos, seccion = {}, [], None
    for r in filas_xlsx(contenido):
        if r.get("B") == "Moneda":                           # fila con las fechas de referencia
            fechas = {"anterior": r.get("G"), "mes": r.get("J"), "anio": r.get("K"), "doce": r.get("L")}
            continue
        llenas = [k for k, v in r.items() if v.strip()]
        if llenas == ["A"]:
            if FIN.match(r["A"].strip()):
                break
            if fechas:                                       # encabezado de sección: "Renta Fija Peso Argentina"
                seccion = r["A"].strip()
            continue
        if not seccion or not fecha_corta(r.get("E")):
            continue
        x = {k: r.get(c, "").strip() for c, k in COLS.items()}
        vcp, vcp_p = num(x["vcp"]), num(x["vcp_pesos"])
        fx = vcp_p / vcp if vcp and vcp_p else 1.0           # USD -> pesos según la propia planilla
        pn, pn_ant = num(x["pn"]) or 0.0, num(x["pn_ant"])
        cuotas, cuotas_ant = num(x["cuotas"]), num(x["cuotas_ant"])
        flujo = (cuotas - cuotas_ant) / 1000 * vcp_p if cuotas is not None and cuotas_ant is not None and vcp_p else None
        m = re.match(r"(.*?)\s*-\s*(Clase\s+\S+)\s*$", x["nombre"].replace("\t", " "))
        tipo = re.sub(r"\s+(Peso Argentina|D[oó]lar Estadounidense( Billete)?)$", "", seccion)
        f = fecha_corta(x["fecha"])
        fondos.append({
            "id": int(num(x["id"]) or 0), "nombre": re.sub(r"\s+", " ", x["nombre"]).strip(),
            "fondo": (m.group(1) if m else x["nombre"]).strip(), "clase": m.group(2).replace("Clase ", "") if m else "",
            "tipo": tipo, "moneda": MONEDA.get(x["moneda"], x["moneda"]), "region": x["region"], "horizonte": x["horizonte"],
            "fecha": f.isoformat(), "vcp": vcp, "var_d": num(x["var_d"]), "var_m": num(x["var_m"]),
            "var_a": num(x["var_a"]), "var_12": num(x["var_12"]),
            "pn": round(pn, 2), "pn_pesos": round(pn * fx), "pn_ant_pesos": round(pn_ant * fx) if pn_ant is not None else None,
            "flujo": round(flujo) if flujo is not None else None,
            "gerente": x["gerente"], "depositaria": x["depositaria"], "calificacion": x["calificacion"] or None,
            "honorarios": round((num(x["hon_sg"]) or 0) + (num(x["hon_sd"]) or 0), 4),
            "plazo": int(num(x["plazo"])) if num(x["plazo"]) is not None else None, "minimo": num(x["minimo"]),
        })
    return fechas, fondos


def main():
    r = requests.get(URL, params={"d": int(datetime.now().timestamp() * 1000)}, headers=UA, timeout=(15, 120))
    r.raise_for_status()
    if r.content[:2] != b"PK":
        raise SystemExit(f"La CAFCI no devolvió una planilla (content-type {r.headers.get('content-type')})")
    fechas, fondos = procesar(r.content)
    if not fondos:
        raise SystemExit("La planilla vino sin fondos")
    # fecha de los datos: la más repetida (algunos fondos informan con atraso)
    cuenta = {}
    for f in fondos:
        cuenta[f["fecha"]] = cuenta.get(f["fecha"], 0) + 1
    fecha = max(cuenta, key=cuenta.get)
    ant = fecha_corta(fechas.get("anterior"))
    mes = fecha_corta(fechas.get("mes"))
    meta = {"fecha": fecha, "anterior": ant.isoformat() if ant else None, "mes": mes.isoformat() if mes else None,
            "anio": (fecha_corta(fechas.get("anio")) or date(1, 1, 1)).isoformat(),
            "doce": (fecha_corta(fechas.get("doce")) or date(1, 1, 1)).isoformat(),
            "actualizado": ahora().isoformat(timespec="seconds")}
    # fondos.json: solo clases con patrimonio, en columnas para que pese menos
    activos = [f for f in fondos if f["pn"] > 0]
    claves = list(activos[0].keys())
    filas = [[f[k] for k in claves] for f in activos]
    previo = leer("fondos.json", {})
    if previo.get("fecha") == fecha and previo.get("filas") == json.loads(json.dumps(filas)):
        print(f"FCI {fecha}: la planilla no cambió")
        return
    guardar("fondos.json", {**meta, "claves": claves, "filas": filas})
    # historia.json: un punto por fecha de datos
    al_dia = fondos        # todos: los que informan con atraso entran con su último patrimonio
    por_tipo = {}
    for f in al_dia:
        t = por_tipo.setdefault(f["tipo"], {"pn": 0, "pn_ant": 0, "flujo": 0, "n": 0})
        t["pn"] += f["pn_pesos"]
        t["pn_ant"] += f["pn_ant_pesos"] if f["pn_ant_pesos"] is not None else f["pn_pesos"]
        t["flujo"] += f["flujo"] or 0
        t["n"] += 1 if f["pn"] > 0 else 0
    pm = {}
    for f in al_dia:
        pm[f["moneda"]] = pm.get(f["moneda"], 0) + f["pn_pesos"]
    punto = {"fecha": fecha, "anterior": meta["anterior"],
             "total": sum(t["pn"] for t in por_tipo.values()), "total_ant": sum(t["pn_ant"] for t in por_tipo.values()),
             "flujo": sum(t["flujo"] for t in por_tipo.values()),
             "por_tipo": {k: {kk: round(vv) for kk, vv in v.items()} for k, v in por_tipo.items()},
             "por_moneda": {k: round(v) for k, v in pm.items()}}
    punto["total"], punto["total_ant"], punto["flujo"] = round(punto["total"]), round(punto["total_ant"]), round(punto["flujo"])
    hist = leer("historia.json", {"puntos": []})
    hist["puntos"] = sorted([p for p in hist["puntos"] if p["fecha"] != fecha] + [punto], key=lambda p: p["fecha"])[-800:]
    hist["actualizado"] = meta["actualizado"]
    guardar("historia.json", hist)
    print(f"FCI {fecha}: {len(activos)} clases con patrimonio, industria $ {punto['total'] / 1e12:,.2f} billones, "
          f"suscripciones netas $ {punto['flujo'] / 1e9:,.1f} mil M")


if __name__ == "__main__":
    main()
