"""
FCI: planilla diaria de la CAFCI (Cámara Argentina de Fondos Comunes de Inversión).

Baja la planilla (xlsx) y genera:
- data/fondos.json   todas las clases con patrimonio: rendimientos, patrimonio, suscripciones netas, etc.
- data/carteras.json composición de cartera de cada fondo (ficha de la CAFCI), clasificada por tipo de activo.
- data/benchmarks.json rendimiento de referencias de mercado (CER, Badlar, TAMAR, plazo fijo, dólares, Merval) en los
                     mismos períodos que la planilla, y el benchmark que declara cada fondo.
- data/historia.json patrimonio total de la industria por tipo de fondo, un punto por día de datos, con los
                     flujos del día: suscripciones netas (cuotapartes de hoy menos las de ayer, a valor de cuotaparte),
                     separadas en clases con ingresos y clases con rescates, y el efecto rendimiento.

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


# ---------- Foto diaria: un archivo por fecha con cada clase, más los totales por gestora y depositaria ----------
def guardar_foto(meta, activos):
    """data/historico/AAAA/AAAA-MM-DD.json.gz: patrimonio, cuotaparte y flujo de cada clase ese día.
    Los nombres van en tablas aparte (fondos, gestoras, depositarias) y cada clase los referencia por número."""
    import gzip
    fecha = meta["fecha"]
    tablas = {"fondos": [], "gerentes": [], "depositarias": [], "tipos": []}
    idx = {k: {} for k in tablas}

    def i(tabla, valor):
        d = idx[tabla]
        if valor not in d:
            d[valor] = len(tablas[tabla])
            tablas[tabla].append(valor)
        return d[valor]

    # desde el 25/12/2026 también se guardan los rendimientos del mes, del año y de 12 meses que publica la CAFCI,
    # así los rankings históricos tienen el de 12 meses aunque el registro de cuotapartes no llegue tan atrás
    claves = ["id", "fondo", "clase", "tipo", "moneda", "gerente", "depositaria", "fecha", "vcp", "var_d",
              "pn", "pn_pesos", "pn_ant_pesos", "flujo", "var_m", "var_a", "var_12"]
    filas = [[f["id"], i("fondos", f["fondo"]), f["clase"], i("tipos", f["tipo"]), f["moneda"], i("gerentes", f["gerente"]),
              i("depositarias", f["depositaria"]), f["fecha"], f["vcp"], f["var_d"], f["pn"], f["pn_pesos"], f["pn_ant_pesos"], f["flujo"],
              f.get("var_m"), f.get("var_a"), f.get("var_12")]
             for f in activos]
    doc = {**meta, "nota": "fondos, tipos, gerentes y depositarias son índices a las tablas", "claves": claves, **tablas, "filas": filas}
    carpeta = os.path.join(DATA, "historico", fecha[:4])
    os.makedirs(carpeta, exist_ok=True)
    with gzip.open(os.path.join(carpeta, f"{fecha}.json.gz"), "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    # agregados por gestora y depositaria: chico y sin comprimir, para poder graficar la evolución
    ag = {"gerentes": {}, "depositarias": {}}
    for f in activos:
        for campo, dest in (("gerente", "gerentes"), ("depositaria", "depositarias")):
            e = ag[dest].setdefault(f[campo] or "Sin informar", [0, 0, 0, 0])
            e[0] += f["pn_pesos"]
            e[1] += f["flujo"] or 0
            e[2] += 1
            if f["moneda"] == "ARS":
                e[3] += f["flujo"] or 0
    agr = leer("historico/agregados.json", {"puntos": []})
    agr["claves"] = ["pn_pesos", "flujo", "clases", "flujo_en_fondos_pesos"]
    punto = {"fecha": fecha, **{k: {n: [round(x) for x in v] for n, v in d.items()} for k, d in ag.items()}}
    agr["puntos"] = sorted([q for q in agr["puntos"] if q["fecha"] != fecha] + [punto], key=lambda q: q["fecha"])
    agr["actualizado"] = meta["actualizado"]
    guardar("historico/agregados.json", agr)
    print(f"Foto {fecha}: {len(filas)} clases guardadas")


def guardar_carteras_del_mes():
    """Una copia de las carteras por mes (data/historico/carteras/AAAA-MM.json.gz). Se guarda en la última corrida
    de cada mes que las tenga: el archivo del mes se pisa hasta que el mes termina."""
    import gzip
    c = leer("carteras.json", None)
    if not c or not c.get("fondos"):
        return
    mes = ahora().strftime("%Y-%m")
    carpeta = os.path.join(DATA, "historico", "carteras")
    os.makedirs(carpeta, exist_ok=True)
    with gzip.open(os.path.join(carpeta, f"{mes}.json.gz"), "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump(c, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"Carteras del mes {mes}: {len(c['fondos'])} fondos")


CNV_LISTA = "https://www.cnv.gov.ar/SitioWeb/FondosComunesInversion/CuotaPartes"


MESES_CORTOS = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "sept": 9, "set": 9,
                "oct": 10, "nov": 11, "dic": 12}


def cnv_sesion():
    s = requests.Session()
    s.headers.update(UA)
    return s


def cnv_get(s, url, **kw):
    try:
        return s.get(url, timeout=(15, 60), **kw)
    except requests.exceptions.SSLError:
        requests.packages.urllib3.disable_warnings()
        return s.get(url, timeout=(15, 60), verify=False, **kw)


def cnv_lista(s):
    """Presentaciones de la planilla diaria en la CNV, de la más nueva a la más vieja: [(fecha AAAA-MM-DD, url)].
    Para un mismo día puede haber dos (la de la tarde y la revisada del día siguiente): primero viene la más nueva."""
    html = cnv_get(s, CNV_LISTA).text
    out = []
    for url, d, mes, a in re.findall(r'href="(https://aif2\.cnv\.gov\.ar/Presentations/publicview/[0-9A-Fa-f-]{36})"[^>]*>\s*(\d{1,2})\s+([a-zA-Z]+)\.?\s+(\d{4})', html):
        m = MESES_CORTOS.get(mes.lower()[:4]) or MESES_CORTOS.get(mes.lower()[:3])
        if m:
            out.append((f"{int(a):04d}-{m:02d}-{int(d):02d}", url))
    return out


def cnv_bajar(s, url):
    pres = cnv_get(s, url).text
    g = re.search(r'guid\\?"\s*:\s*\\?"([0-9a-fA-F-]{36})', pres)
    if not g:
        return None
    guid = g.group(1)
    k = cnv_get(s, f"https://aif2.cnv.gov.ar/api/ValetKeyProvider/GetPublicValetKey/{guid}?operation=DownloadBlob").json()
    try:
        r = s.post(f"https://blob.cnv.gov.ar/BlobWebService.svc/DownloadBlob/{guid}", data={"ValetKey": k["valetKeyData"]}, timeout=(15, 120))
    except requests.exceptions.SSLError:
        r = s.post(f"https://blob.cnv.gov.ar/BlobWebService.svc/DownloadBlob/{guid}", data={"ValetKey": k["valetKeyData"]}, timeout=(15, 120), verify=False)
    return r.content if r.ok and r.content[:2] == b"PK" else None


def planilla_cnv():
    """La CAFCI también presenta su planilla diaria en la CNV (AIF), y al día hábil siguiente sube una versión revisada
    con los fondos que informaron tarde. Devuelve los bytes del xlsx más reciente publicado, o None."""
    s = cnv_sesion()
    lista = cnv_lista(s)
    return cnv_bajar(s, lista[0][1]) if lista else None


DESDE_HISTORIA = "2026-01-01"
VERSION_HISTORIA = 3   # subirla hace que se vuelvan a cargar todos los días (con las correcciones nuevas)


def rellenar_historia(presupuesto=360):
    """Completa el historial diario hacia atrás (desde DESDE_HISTORIA) con las planillas que la CAFCI dejó en la CNV.
    Usa la última versión publicada de cada día. Va de a tandas: cada corrida suma los días que entran en el presupuesto."""
    import time
    t0 = time.time()
    def sano(q):   # un día cargado con una versión vieja o con algún total negativo se vuelve a cargar
        return q.get("v", 0) >= VERSION_HISTORIA and all(v >= 0 for v in (q.get("por_moneda") or {}).values()) and all(t.get("pn", 0) >= 0 for t in (q.get("por_tipo") or {}).values())
    hechos = {q["fecha"] for q in leer("historia.json", {"puntos": []}).get("puntos", []) if sano(q)}
    s = cnv_sesion()
    vistos, pend = set(), []
    for fecha, url in cnv_lista(s):
        if fecha in vistos or fecha < DESDE_HISTORIA:
            continue
        vistos.add(fecha)
        if fecha not in hechos:
            pend.append((fecha, url))
    nuevos = 0
    for fecha, url in sorted(pend):
        if time.time() - t0 > presupuesto:
            break
        try:
            x = cnv_bajar(s, url)
            if not x:
                continue
            fechas, fondos = procesar(x)
            if fondos and fecha_de(fondos) == fecha:
                registrar_dia(fechas, fondos, actual=False)
                nuevos += 1
        except Exception as e:
            print(f"Historia {fecha}: {e}")
        time.sleep(1)
    print(f"Historia: {nuevos} días agregados, faltan {max(len(pend) - nuevos, 0)}")


def leer_fotos(desde):
    """Las fotos diarias desde una fecha (AAAA-MM-DD), como [(fecha, [filas como dict])], de la más vieja a la más nueva."""
    import glob, gzip
    out = []
    for ruta in sorted(glob.glob(os.path.join(DATA, "historico", "[0-9]" * 4, "*.json.gz"))):
        fecha = os.path.basename(ruta)[:10]
        if fecha < desde:
            continue
        try:
            with gzip.open(ruta, "rt", encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        T = {k: d.get(k) or [] for k in ("fondos", "tipos", "gerentes", "depositarias")}
        filas = []
        for x in d["filas"]:
            f = dict(zip(d["claves"], x))
            for k, t in (("fondo", "fondos"), ("tipo", "tipos"), ("gerente", "gerentes"), ("depositaria", "depositarias")):
                if isinstance(f.get(k), int) and f[k] < len(T[t]):
                    f[k] = T[t][f[k]]
            filas.append(f)
        out.append((fecha, filas))
    return out


def armar_mm_y_nuevos():
    """data/mm.json: los fondos money market con TNA a 1, 7 y 30 días, volatilidad de la TNA diaria (90 días) y flujo
    de 30 días. data/nuevos.json: las clases que aparecieron por primera vez en la planilla en los últimos 120 días."""
    import statistics
    hoy = ahora().date()
    fotos = leer_fotos(DESDE_HISTORIA)
    if len(fotos) < 2:
        return
    ultima = fotos[-1][0]
    # ---- money market
    desde90 = (date.fromisoformat(ultima) - timedelta(days=100)).isoformat()
    serie, flujo30, pn, meta, pn_mon = {}, {}, {}, {}, {}
    d30 = (date.fromisoformat(ultima) - timedelta(days=30)).isoformat()
    for fecha, filas in fotos:
        if fecha < desde90:
            continue
        for f in filas:
            if f.get("tipo") != "Mercado de Dinero":
                continue
            k = (f["fondo"], "USD" if f["moneda"] != "ARS" else "ARS")
            serie.setdefault(f["id"], {})[f["fecha"]] = f["vcp"]
            if fecha > d30:
                flujo30[k] = flujo30.get(k, 0) + (f.get("flujo") or 0)
            if fecha == ultima:
                pn.setdefault(k, {})[f["id"]] = f["pn_pesos"]
                pn_mon[k] = pn_mon.get(k, 0) + (f.get("pn") or 0)
                meta[k] = {"gerente": f["gerente"], "moneda": f["moneda"]}

    def tna(s, fin, dias):
        fechas = sorted(x for x in s if s[x])
        if not fechas:
            return None
        hasta = fechas[-1]
        lim = (date.fromisoformat(hasta) - timedelta(days=dias)).isoformat()
        prev = [x for x in fechas if x <= lim] if dias > 1 else fechas[:-1]
        if not prev:
            return None
        ini = prev[-1]
        dd = (date.fromisoformat(hasta) - date.fromisoformat(ini)).days
        return round((s[hasta] / s[ini] - 1) * 365 / dd * 100, 2) if dd > 0 and s[ini] else None

    lista = []
    for k, clases in pn.items():
        cid = max(clases, key=clases.get)            # la clase más grande del fondo
        s = serie.get(cid, {})
        fechas = sorted(x for x in s if s[x])
        diarias = []
        for a, b in zip(fechas, fechas[1:]):
            dd = (date.fromisoformat(b) - date.fromisoformat(a)).days
            if dd > 0 and s[a]:
                diarias.append((s[b] / s[a] - 1) * 365 / dd * 100)
        diarias = [x for x in diarias if abs(x) < 500]   # saltos imposibles = error de carga
        lista.append({"fondo": k[0], "moneda": meta[k]["moneda"], "gerente": meta[k]["gerente"], "clase_id": cid,
                      "pn_pesos": round(sum(clases.values())), "pn": round(pn_mon.get(k, 0), 2), "clases": len(clases),
                      "tna_1d": tna(s, ultima, 1), "tna_7d": tna(s, ultima, 7), "tna_30d": tna(s, ultima, 30),
                      "vol": round(statistics.pstdev(diarias), 2) if len(diarias) >= 10 else None,
                      "flujo_30d": round(flujo30.get(k, 0)), "al": fechas[-1] if fechas else None})
    lista.sort(key=lambda x: -x["pn_pesos"])
    guardar("mm.json", {"fecha": ultima, "actualizado": ahora().isoformat(timespec="minutes"), "fondos": lista})
    print(f"Money market: {len(lista)} fondos")
    # ---- clases nuevas
    visto, fondos_vistos, nuevas = {}, set(), {}
    for i, (fecha, filas) in enumerate(fotos):
        for f in filas:
            if f["id"] not in visto:
                visto[f["id"]] = fecha
                if i > 0:
                    nuevas[f["id"]] = {"id": f["id"], "fondo": f["fondo"], "clase": f["clase"], "tipo": f["tipo"],
                                       "moneda": f["moneda"], "gerente": f["gerente"], "desde": fecha,
                                       "fondo_nuevo": f["fondo"] not in fondos_vistos, "flujo": 0}
            if f["id"] in nuevas:
                n = nuevas[f["id"]]
                n["flujo"] += f.get("flujo") or 0
                n["pn_pesos"] = f["pn_pesos"]
        fondos_vistos.update(f["fondo"] for f in filas)
    hoy_ids = {f["id"] for f in fotos[-1][1]}
    lim = (date.fromisoformat(ultima) - timedelta(days=120)).isoformat()
    L = sorted((dict(n, flujo=round(n["flujo"]), activa=n["id"] in hoy_ids) for n in nuevas.values() if n["desde"] >= lim),
               key=lambda n: (n["desde"], n.get("pn_pesos") or 0), reverse=True)
    guardar("nuevos.json", {"fecha": ultima, "desde_fotos": fotos[0][0], "actualizado": ahora().isoformat(timespec="minutes"), "clases": L})
    print(f"Clases nuevas (120 días): {len(L)}")


def fecha_de(fondos):
    cuenta = {}
    for f in fondos:
        cuenta[f["fecha"]] = cuenta.get(f["fecha"], 0) + 1
    return max(cuenta, key=cuenta.get)


def combinar(a, b):
    """Une dos planillas del mismo día clase por clase: queda la fila con el dato más nuevo (ante empate, la de b)."""
    m = {f["id"]: f for f in a}
    for f in b:
        if f["id"] not in m or f["fecha"] >= m[f["id"]]["fecha"]:
            m[f["id"]] = f
    return list(m.values())


def main():
    r = requests.get(URL, params={"d": int(datetime.now().timestamp() * 1000)}, headers=UA, timeout=(15, 120))
    r.raise_for_status()
    if r.content[:2] != b"PK":
        raise SystemExit(f"La CAFCI no devolvió una planilla (content-type {r.headers.get('content-type')})")
    fechas, fondos = procesar(r.content)
    if not fondos:
        raise SystemExit("La planilla vino sin fondos")
    fecha = fecha_de(fondos)
    # planilla revisada de la CNV: completa los fondos que en la de la CAFCI todavía figuran con el día anterior
    try:
        x = planilla_cnv()
        if x:
            fechas_c, fondos_c = procesar(x)
            fecha_c = fecha_de(fondos_c) if fondos_c else None
            atrasadas = sum(1 for f in fondos if f["pn"] > 0 and f["fecha"] < fecha)
            if fecha_c == fecha:
                fondos = combinar(fondos, fondos_c)
                print(f"CNV {fecha_c}: combinada ({atrasadas} clases atrasadas en la CAFCI → "
                      f"{sum(1 for f in fondos if f['pn'] > 0 and f['fecha'] < fecha)})")
            elif fecha_c and fecha_c < fecha:
                registrar_dia(fechas_c, fondos_c, actual=False)
                print(f"CNV {fecha_c}: día anterior revisado")
            elif fecha_c and fecha_c > fecha:
                fechas, fondos, fecha = fechas_c, fondos_c, fecha_c
                print(f"CNV {fecha_c}: más nueva que la CAFCI, se usa esa")
        else:
            print("CNV: sin planilla")
    except Exception as e:
        print(f"CNV: {e}")
    registrar_dia(fechas, fondos, actual=True)


def sin_variacion(filas, fecha):
    """Cuántas clases con patrimonio de esa fecha vienen sin rendimiento del día (y sobre cuántas)."""
    L = [f for f in filas if f.get("fecha") == fecha and (f.get("pn") or 0) > 0]
    return sum(1 for f in L if f.get("var_d") is None), len(L)


def versiones_previas(fecha):
    """fondos.json actual y, si hace falta, las versiones de hoy del historial del repo (API pública de GitHub),
    de la más nueva a la más vieja, como dict id -> fila, solo las que son de esa misma fecha."""
    docs = [leer("fondos.json", {})]
    repo = os.environ.get("GITHUB_REPOSITORY")
    if repo:
        try:
            hdr = dict(UA, **({"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]} if os.environ.get("GITHUB_TOKEN") else {}))
            commits = requests.get(f"https://api.github.com/repos/{repo}/commits", params={"path": "data/fondos.json", "per_page": 8},
                                   headers=hdr, timeout=30).json()
            for c in commits if isinstance(commits, list) else []:
                try:
                    docs.append(requests.get(f"https://raw.githubusercontent.com/{repo}/{c['sha']}/data/fondos.json", timeout=60).json())
                except Exception:
                    pass
        except Exception as e:
            print(f"Versiones previas: {e}")
    for d in docs:
        if d.get("fecha") == fecha and d.get("claves") and d.get("filas"):
            yield {r["id"]: r for r in (dict(zip(d["claves"], x)) for x in d["filas"])}


def completar_planilla(fondos, fecha):
    """A veces la CAFCI publica la planilla del día nuevo con pocas clases cargadas y el resto con el dato de ayer pero
    SIN rendimientos ni patrimonio anterior (pasó el 24/12/2026). Si a más de la mitad de las clases de la fecha les
    falta la variación, se completan con la mejor versión anterior de esa misma fecha (la de la corrida previa)."""
    falta, total = sin_variacion(fondos, fecha)
    if not total or falta <= total / 2:
        return fondos
    for prev in versiones_previas(fecha):
        f0, t0 = sin_variacion(prev.values(), fecha)
        if t0 and f0 > t0 / 2:      # esa versión también vino incompleta: probar con una más vieja
            continue
        puestas = 0
        for f in fondos:
            o = prev.get(f["id"])
            if f["fecha"] == fecha and f.get("var_d") is None and o and o.get("fecha") == fecha and o.get("var_d") is not None:
                f.update(o); puestas += 1
        ids = {f["id"] for f in fondos}
        nuevas = [dict(o) for k, o in prev.items() if k not in ids and o.get("fecha") == fecha]   # clases que la planilla incompleta ni trajo
        fondos = fondos + nuevas
        print(f"Planilla incompleta ({falta} de {total} clases sin rendimiento): {puestas} completadas y {len(nuevas)} recuperadas de la versión anterior")
        return fondos
    print(f"Planilla incompleta ({falta} de {total} clases sin rendimiento) y sin versión anterior completa para {fecha}")
    return fondos


def registrar_dia(fechas, fondos, actual=True):
    """actual=True: escribe fondos.json, la foto y el punto del historial. actual=False (revisión de un día anterior):
    solo la foto y el punto del historial de esa fecha."""
    if actual:
        fondos = completar_planilla(fondos, fecha_de(fondos))
    unicas = {}
    for f in fondos:   # algunas planillas repiten filas de la misma clase: queda una sola (la de fecha más nueva)
        if f["id"] not in unicas or f["fecha"] >= unicas[f["id"]]["fecha"]:
            unicas[f["id"]] = f
    if len(unicas) < len(fondos):
        print(f"Descartadas {len(fondos) - len(unicas)} filas repetidas")
        fondos = list(unicas.values())
    malas = [f for f in fondos if f["pn_pesos"] < 0 or (f.get("pn_ant_pesos") or 0) < 0]
    if malas:   # la planilla trae a veces clases con patrimonio negativo (error de carga de la gestora): se descartan ese día
        print(f"Descartadas {len(malas)} clases con patrimonio negativo: " + ", ".join(f["nombre"] for f in malas[:5]))
        fondos = [f for f in fondos if f not in malas]
    raras = []   # "día anterior" mal cargado: el patrimonio de ayer no cierra con el de hoy (p. ej. 13/07, Renta Mixta)
    for f in fondos:
        pa, pn, fl = f.get("pn_ant_pesos"), f["pn_pesos"], f.get("flujo")
        if (pa and pa > 4 * max(pn, 1) and pa - pn > 5e10 and abs(f.get("var_d") or 0) < 20) or \
           (fl is not None and abs(fl) > 2 * max(pa or 0, pn, 1) and abs(fl) > 5e9):
            raras.append(f["nombre"]); f["pn_ant_pesos"], f["flujo"] = pn, 0
    if raras:
        print(f"Sin flujo por datos inconsistentes del día anterior: {len(raras)} clases: " + ", ".join(raras[:5]))
    fecha = fecha_de(fondos)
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
    try:
        guardar_foto(meta, activos)
    except Exception as e:
        print(f"Foto diaria: {e}")
    if actual:
        previo = leer("fondos.json", {})
        if previo.get("fecha") == fecha and previo.get("filas") == json.loads(json.dumps(filas)):
            print(f"FCI {fecha}: la planilla no cambió")
            return
        guardar("fondos.json", {**meta, "claves": claves, "filas": filas})
    # historia.json: un punto por fecha de datos
    al_dia = fondos        # todos: los que informan con atraso entran con su último patrimonio
    por_tipo = {}
    for f in al_dia:
        t = por_tipo.setdefault(f["tipo"], {"pn": 0, "pn_ant": 0, "flujo": 0, "entradas": 0, "salidas": 0, "n": 0})
        t["pn"] += f["pn_pesos"]
        t["pn_ant"] += f["pn_ant_pesos"] if f["pn_ant_pesos"] is not None else f["pn_pesos"]
        t["flujo"] += f["flujo"] or 0
        # la planilla trae cuotapartes netas por clase: si subieron, la clase tuvo más suscripciones que rescates
        if (f["flujo"] or 0) > 0:
            t["entradas"] += f["flujo"]
        else:
            t["salidas"] += f["flujo"] or 0
        t["n"] += 1 if f["pn"] > 0 else 0
    pm = {}
    for f in al_dia:
        pm[f["moneda"]] = pm.get(f["moneda"], 0) + f["pn_pesos"]
    # suscripciones y rescates por tipo de fondo y moneda, en pesos y en la moneda del fondo.
    # Cada clase se convierte con su propio tipo de cambio (el que informa en la planilla de la CAFCI: patrimonio en pesos / patrimonio).
    tcs = {}
    for f in al_dia:
        if f["moneda"] != "ARS" and f["pn"] > 0:
            tcs.setdefault(f["moneda"], []).append(f["pn_pesos"] / f["pn"])
    tc_med = {m: sorted(v)[len(v) // 2] for m, v in tcs.items()}
    flujo_tm, tc_uso = {}, {}
    for f in al_dia:
        m = f["moneda"]
        fx = 1 if m == "ARS" else (f["pn_pesos"] / f["pn"] if f["pn"] > 0 else tc_med.get(m, 1))
        v = f["flujo"] or 0
        e = flujo_tm.setdefault(f["tipo"], {}).setdefault(m, {"entradas": 0, "salidas": 0, "flujo": 0, "entradas_mon": 0, "salidas_mon": 0, "flujo_mon": 0})
        lado = "entradas" if v > 0 else "salidas"
        e[lado] += v
        e[lado + "_mon"] += v / fx
        e["flujo"] += v
        e["flujo_mon"] += v / fx
        if m != "ARS" and f["pn"] > 0:
            k = f"{fx:.2f}"
            u = tc_uso.setdefault(m, {}).setdefault(k, {"pn": 0, "clases": 0})
            u["pn"] += f["pn"]
            u["clases"] += 1
    flujo_tm = {t: {m: {k: round(v) for k, v in e.items()} for m, e in d.items()} for t, d in flujo_tm.items()}
    tc_uso = {m: {k: {"pn": round(u["pn"]), "clases": u["clases"]} for k, u in d.items()} for m, d in tc_uso.items()}
    punto = {"v": VERSION_HISTORIA, "fecha": fecha, "anterior": meta["anterior"],
             "total": sum(t["pn"] for t in por_tipo.values()), "total_ant": sum(t["pn_ant"] for t in por_tipo.values()),
             "flujo": sum(t["flujo"] for t in por_tipo.values()),
             "entradas": round(sum(t["entradas"] for t in por_tipo.values())),
             "salidas": round(sum(t["salidas"] for t in por_tipo.values())),
             "por_tipo": {k: {kk: round(vv) for kk, vv in v.items()} for k, v in por_tipo.items()},
             "por_moneda": {k: round(v) for k, v in pm.items()}, "flujo_tm": flujo_tm, "tc_uso": tc_uso}
    punto["total"], punto["total_ant"], punto["flujo"] = round(punto["total"]), round(punto["total_ant"]), round(punto["flujo"])
    hist = leer("historia.json", {"puntos": []})
    hist["puntos"] = sorted([p for p in hist["puntos"] if p["fecha"] != fecha] + [punto], key=lambda p: p["fecha"])[-800:]
    hist["actualizado"] = meta["actualizado"]
    guardar("historia.json", hist)
    print(f"FCI {fecha}: {len(activos)} clases con patrimonio, industria $ {punto['total'] / 1e12:,.2f} billones, "
          f"suscripciones netas $ {punto['flujo'] / 1e9:,.1f} mil M")



# ------------------------------------------------------------------ carteras
EST = "https://estadisticas.cafci.org.ar"
POR_VUELTA, VIGENCIA_DIAS, PRESUPUESTO, PAUSA = 150, 6, 9 * 60, 3.5   # la CAFCI bloquea si se le pide muy rápido
REGLAS = [  # (categoría, patrón) en orden: gana la primera que coincide
    ("Resto y otros", r"^(Resto de Activos|Otros Activos)"),
    ("Plazo fijo", r"^(Pzo Fi|Plazo fijo)"),
    ("Cuentas a la vista", r"^(Cta Cte|Caja de Ahorro|Cuenta|Disponibilidades)"),
    ("Cauciones", r"^Cauci[oó]n"),
    ("Cheques y pagarés", r"^(Cheque|Pagar[eé]|FCE|Factura)"),
    ("Fideicomisos financieros", r"^FF |Fideicomiso"),
    ("Otros FCI", r"^FCI "),
    ("CEDEARs", r"^Cedear"),
    ("Obligaciones negociables", r"^ON |Obligaci[oó]n"),
    ("Bonos del Tesoro de EE.UU.", r"US Treasury|T-?Bill"),
    ("Deuda del exterior", r"^B[CR] |Bono Estado|Treasury Note"),
    ("Provinciales y municipales", r"Prov(incia)?\b|Pcia|Mendoza|C[oó]rdoba|Neuqu[eé]n|Chubut|Santa Fe|Entre R[ií]os|Salta|Jujuy|CABA|Ciudad de B"),
    ("BOPREAL", r"Bopreal"),
    ("Duales", r"Dual|\bTT[MDJS]\d|\bTXM[A-Z]\d|\bTMVE"),
    ("Tasa fija (Lecap/Boncap)", r"Lecap|Boncap|\bTY\d{2}P\b|\b[ST]\d{2}[EFMAYJLGSOND]\d\b"),
    ("CER", r"Boncer|Lecer|\bCER\b|\bTZX|\bX\d{2}[EFMAYJLGSOND]\d\b|\bTX\d"),
    ("Dólar linked", r"Lelink|Linked|\bD\d{2}[EFMAYJLGSOND]\d\b|\bTZV"),
    ("TAMAR", r"Tamar|\bTM[A-Z]\d{2}\b|\bM\d{2}[EFMAYJLGSOND]\d\b"),
    ("Soberanos en dólares", r"Bonos? Rep Argentina|Bonar|Global|\b(AL|GD|AE|AN|AO)\d{2}\b"),
    ("Futuros y opciones", r"^Fut |Futuro|Opci[oó]n"),
    ("Otros títulos públicos", r"Tesoro Nac|Letra del Tesoro|Bono Nac"),
]
REGLAS = [(c, re.compile(p, re.I)) for c, p in REGLAS]



# ticker de BYMA para los nombres que usa la CAFCI (acciones locales, CEDEARs y bonos sin ticker en el nombre)
ACCIONES = [
    ("GGAL", r"Galicia"), ("BMA", r"Macro"), ("YPFD", r"^YPF\b"), ("PAMP", r"^Pampa"), ("CEPU", r"Central Puerto"),
    ("TGSU2", r"Gas del Sur"), ("TGNO4", r"Gas del Norte"), ("TXAR", r"Ternium|Siderar"), ("BYMA", r"^BYMA\b|Bolsas y Mercados"),
    ("BBAR", r"BBVA|Franc[eé]s"), ("TRAN", r"Transener"), ("TECO2", r"Telecom"), ("ECOG", r"Ecogas"), ("SUPV", r"Supervielle"),
    ("LOMA", r"Loma Negra"), ("ALUA", r"Aluar"), ("CRES", r"Cresud"), ("EDN", r"Edenor"), ("COME", r"Comercial del Plata"),
    ("VALO", r"Valores"), ("IRSA", r"^IRSA"), ("METR", r"Metrogas"), ("MIRG", r"Mirgor"), ("HARG", r"Holcim"),
    ("CVH", r"Cablevisi[oó]n"), ("CGPA2", r"Camuzzi"), ("AGRO", r"Agrometal"), ("BHIP", r"Hipotecario"), ("BPAT", r"Patagonia"),
    ("DGCU2", r"Gas Cuyana"), ("LEDE", r"Ledesma"), ("MOLI", r"Molinos R[ií]o"), ("MOLA", r"Molinos Agro"), ("SEMI", r"Semino"),
    ("CECO2", r"Costanera"), ("CAPX", r"Capex"), ("GBAN", r"Gas Natural Ban|Naturgy"), ("AUSO", r"Autopistas del Sol"),
    ("BOLT", r"Boldt"), ("CADO", r"Casado"), ("FERR", r"Ferrum"), ("GAMI", r"B-?Gaming"), ("INVJ", r"Juramento"),
    ("LONG", r"Longvie"), ("MORI", r"Morixe"), ("OEST", r"Concesionario del Oeste"), ("RIGO", r"Rigolleau"), ("CTIO", r"Consultatio"),
    ("DYCA", r"Dycasa"), ("GARO", r"Garovaglio"), ("HAVA", r"Havanna"), ("INTR", r"Introductora"), ("POLL", r"Polledo"),
    ("CARC", r"Carboclor"), ("GRIM", r"Grimoldi"), ("A3", r"^A3\b"), ("VIST", r"^Vista"), ("SAMI", r"San Miguel"), ("FIPL", r"Fiplasto"),
]
CEDEARS = [
    ("AMZN", r"Amazon"), ("AAPL", r"Apple"), ("META", r"Facebook|Meta\b"), ("GOOGL", r"Google|Alphabet"), ("MSFT", r"Microsoft"),
    ("TSLA", r"Tesla"), ("NVDA", r"Nvidia"), ("TSM", r"Taiwan Semicond"), ("MELI", r"Mercado Libre"), ("VIST", r"Vista"),
    ("NU", r"\bNU\b"), ("QQQ", r"QQQ"), ("SPY", r"SPDR S&?P 500|\bSPY\b"), ("GLD", r"Gold Trust|\bGLD\b"), ("EWZ", r"MSCI Brazil|\bEWZ\b"),
    ("XLU", r"Utilities Select"), ("XLE", r"Energy Select"), ("XLF", r"Financial Select"), ("EEM", r"Emerging Markets|\bEEM\b"),
    ("DIA", r"\bDow\b|\bDIA\b"), ("IWM", r"Russell|\bIWM\b"), ("BRKB", r"Berkshire"), ("KO", r"Coca[- ]?Cola"), ("WMT", r"Walmart"),
    ("PBR", r"Petrobras"), ("VALE", r"\bVale\b"), ("V", r"\bVisa\b"), ("MA", r"Mastercard"), ("JPM", r"JP ?Morgan"), ("DIS", r"Disney"),
    ("NFLX", r"Netflix"), ("XOM", r"Exxon"), ("CVX", r"Chevron"), ("GOLD", r"Barrick"), ("GLOB", r"Globant"), ("DESP", r"Despegar"),
    ("BIOX", r"Bioceres"), ("PYPL", r"Pay ?[Pp]al"), ("PFE", r"Pfizer"), ("JNJ", r"Johnson"), ("INTC", r"Intel\b"), ("AMD", r"\bAMD\b|Advanced Micro"),
    ("AVGO", r"Broadcom"), ("BABA", r"Alibaba"), ("ARKK", r"\bARK\b"), ("SPOT", r"Spotify"), ("UBER", r"Uber"), ("COIN", r"Coinbase"),
    ("MSTR", r"MicroStrategy|Strategy Inc"), ("IBIT", r"Bitcoin"), ("NKE", r"Nike"), ("MCD", r"McDonald"), ("PEP", r"Pepsi"),
    ("ORCL", r"Oracle"), ("CRM", r"Salesforce"), ("ADBE", r"Adobe"), ("QCOM", r"Qualcomm"), ("BAC", r"Bank of America"), ("C", r"Citigroup"),
    ("GS", r"Goldman"), ("HMY", r"Harmony"), ("AU", r"AngloGold"), ("NEM", r"Newmont"), ("ERJ", r"Embraer"), ("ITUB", r"Ita[uú]"),
]
ACCIONES = [(t, re.compile(p, re.I)) for t, p in ACCIONES]
CEDEARS = [(t, re.compile(p, re.I)) for t, p in CEDEARS]
TK = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{4,6}\b")


def ticker(nombre, cat):
    n = nombre.strip()
    if cat == "CEDEARs":
        for t, rx in CEDEARS:
            if rx.search(n):
                return t
        return None
    if cat == "Acciones y otros":
        for t, rx in ACCIONES:
            if rx.search(n):
                return t
        return None
    if cat in ("Plazo fijo", "Cuentas a la vista", "Cauciones", "Cheques y pagarés", "Resto y otros", "Otros FCI", "Fideicomisos financieros"):
        return None
    if cat == "Obligaciones negociables":
        conocidos = {c["s"][:4] for c in _catalogo_on()}
        on = [t for t in re.findall(r"\b[A-Z0-9]{4}[OPDL]\b", n)   # tickers de ON en el nombre: TLCDO, BYY2O, ZPC4O…
              if not conocidos or t[:4] in conocidos or any(ch.isdigit() for ch in t)]
        return on[-1] if on else ticker_on(n)
    tks = TK.findall(n)                 # el ticker suele venir al final del nombre: TZXM7, S29E7, AE38, TLCDO…
    if tks:
        return tks[-1]
    m = re.search(r"(Rep(ública)? Argentina|Global)\D*(20)?(29|30|35|38|41|46)\b", n, re.I)
    if m:   # sin ticker en el nombre no se sabe si es ley local (AL) o ley Nueva York (GD): se buscan los dos
        return "AE38/GD38" if m.group(4) == "38" else f"AL{m.group(4)}/GD{m.group(4)}"
    m = re.search(r"Bonar\D*(20)?(27|28|29|30|35|38|41)\b", n, re.I)
    if m:
        return ("AO" if m.group(2) in ("27", "28") else "AL") + m.group(2)
    return None

# ---------- Tickers de ON a partir del nombre (emisor + clase), con el catálogo de BYMA ----------
BYMA = "https://open.bymadata.com.ar/vanoms-be-core/rest/api/bymadata/free/"
ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
SOBRA = {"on", "pyme", "pymes", "gar", "garantizada", "garantizadas", "bi", "sa", "s", "a", "y", "de", "del", "la", "el",
         "saic", "saci", "sau", "srl", "sca", "cia", "ltda", "sociedad", "anonima", "sucursal", "arg", "argentina", "the", "co"}
ALIAS_EMISOR = {"frances": "bbva", "rio": "santander", "luz": "energia electrica", "pae": "pan american", "tgs": "transportadora gas sur",
                "cgc": "compania general combustibles", "icbc": "industrial commercial bank china", "gemsa": "generacion mediterranea",
                "ctr": "central termica roca", "pcr": "petroquimica comodoro rivadavia", "oldelval": "oleoductos valle", "nbd": "nuevo banco",
                "bco": "banco", "tarj": "tarjeta", "transp": "transportadora", "prov": "provincia", "cia": "compania", "fciera": "financiera",
                "financ": "financiera", "finac": "financiera", "comp": "compania", "gas": "", "oil": "", "regs": "", "reg": "", "cdad": "ciudad"}
GENERICOS = {"banco", "compania", "financiera", "tarjeta", "transportadora", "empresa", "grupo", "nuevo", "energia", "provincia",
             "industrial", "argentino", "argentina", "central", "generacion", "petrolera", "nacional", "servicios", "inversiones"}


def romano(t):
    if t.isdigit():
        return int(t)
    if len(t) == 1 and t in "ABDEFGH":     # clases con letra (Clase G, Clase H)
        return t
    t = t.upper()
    if t.isdigit():
        return int(t)
    if not t or any(c not in ROMANOS for c in t):
        return None
    tot = 0
    for i, c in enumerate(t):
        v = ROMANOS[c]
        tot += -v if i + 1 < len(t) and ROMANOS[t[i + 1]] > v else v
    return tot


def _sin_tildes(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


def _tokens(t):
    return [w for w in re.findall(r"[a-z0-9]+", _sin_tildes(t).replace("&", " ")) if w not in SOBRA and not w.isdigit() and len(w) >= 2]


def _numeros(texto):
    """Clase y serie: 'C4', 'Cl 47', 'Clase XIX', 'S 31', 'Serie I Clase B', 'S30 C46'."""
    t = " " + texto + " "
    cl = re.search(r"\b(?i:C|Cl|Clase|Clas)\.?\s*([0-9]+|[IVXLC]+|[A-H])\b", t)
    se = re.search(r"\b(?i:S|Ser|Serie)\.?\s*([0-9]+|[IVXLC]+)\b", t)
    return (romano(cl.group(1)) if cl else None), (romano(se.group(1)) if se else None)


_CAT_ON = None


def _catalogo_on():
    global _CAT_ON
    if _CAT_ON is None:
        _CAT_ON = []
        for base, x in leer("ons_byma.json", {}).get("especies", {}).items():
            if not x.get("e"):
                continue
            cl, se = _numeros(x.get("d", ""))
            _CAT_ON.append({"s": x["s"], "tok": set(_tokens(x["e"])), "cl": cl, "se": se, "anio": (x.get("v") or "")[:4]})
    return _CAT_ON


def ticker_on(nombre):
    cat = _catalogo_on()
    if not cat:
        return None
    texto = re.sub(r"^\s*ON\s+", "", nombre, flags=re.I)
    m = re.search(r"\s(?i:C|Cl|Clase|S|Ser|Serie)\.?\s*([0-9]+|[IVXLC]+|[A-H])\b", " " + texto)
    emisor = (" " + texto)[:m.start()] if m else re.sub(r"\b(19|20)\d{2}\b.*", "", texto)
    toks = []
    for w in _tokens(emisor):
        a = ALIAS_EMISOR.get(w, w)
        toks += a.split()
    toks = list(dict.fromkeys(toks))
    clave = [w for w in toks if w not in GENERICOS]
    if not toks:
        return None
    cl, se = _numeros(texto)
    anio = re.search(r"\b(20\d{2})\b", texto)

    if not clave:
        return None

    def coincide(w, et):
        return any(e.startswith(w) or (len(e) >= 6 and w.startswith(e)) for e in et)

    mejores, mejor = [], 0
    for c in cat:
        if not coincide(clave[0], c["tok"]):         # la primera palabra distintiva (la marca) tiene que coincidir sí o sí
            continue
        if cl is not None or se is not None:
            n = cl if cl is not None else se
            if not (n == c["cl"] or (c["cl"] is None and n == c["se"])):
                continue
            if cl is not None and se is not None and c["se"] is not None and c["cl"] is not None and se != c["se"]:
                continue
        elif anio:
            if c["anio"] != anio.group(1):
                continue
        else:
            continue
        sc = sum(coincide(w, c["tok"]) for w in clave) / len(clave) + 0.2 * sum(coincide(w, c["tok"]) for w in toks if w in GENERICOS) \
            - 0.01 * len(c["tok"] - set(toks))
        if sc > mejor + 1e-9:
            mejores, mejor = [c["s"]], sc
        elif abs(sc - mejor) < 1e-9:
            mejores.append(c["s"])
    if mejor < 0.5 or not mejores:
        return None
    if cl is None and se is None and len({t[:3] for t in mejores}) > 1 and len(set(mejores)) > 1:
        return None                                    # por año solo, si hay más de una ON del emisor, no se adivina
    pref = {"O": 0, "P": 1, "L": 2, "D": 3, "C": 4}
    return sorted(set(mejores), key=lambda t: (pref.get(t[-1], 5), len(t), t))[0]


def actualizar_catalogo_on(presupuesto=240):
    """Catálogo de ON de BYMA (emisor, clase, vencimiento por ticker). Se completa de a poco: las especies ya vistas no se vuelven a pedir."""
    import time
    t0 = time.time()
    doc = leer("ons_byma.json", {"especies": {}})
    esp = doc.setdefault("especies", {})
    h = {**UA, "Content-Type": "application/json", "Origin": "https://open.bymadata.com.ar"}

    def post(ruta, cuerpo):
        try:
            return requests.post(BYMA + ruta, json=cuerpo, headers=h, timeout=(10, 40))
        except requests.exceptions.SSLError:
            requests.packages.urllib3.disable_warnings()
            return requests.post(BYMA + ruta, json=cuerpo, headers=h, timeout=(10, 40), verify=False)

    j = post("negociable-obligations", {"excludeZeroPxAndQty": False, "T1": True, "T0": False}).json()
    lista = j if isinstance(j, list) else j.get("data", [])
    bases = {}
    for x in lista:
        sym = x["symbol"].split(".")[0]
        bases.setdefault(sym[:4], set()).add(sym)
    orden = {"O": 0, "P": 1, "L": 2, "D": 3, "C": 4}
    hoy = date.today().isoformat()
    limite = (date.today() - timedelta(days=7)).isoformat()
    nuevos = 0
    for b, syms in bases.items():
        if time.time() - t0 > presupuesto:
            break
        previo = esp.get(b)
        if previo and (previo.get("e") or previo.get("visto", "") > limite):   # sin ficha: se reintenta a la semana
            continue
        prueba = sorted(syms, key=lambda s: (orden.get(s[-1], 5), s))[:4]
        reg = {"s": prueba[0], "e": "", "visto": hoy}
        for sym in prueba:
            r = post("bnown/fichatecnica/especies/general", {"symbol": sym})
            if r.status_code != 200:
                time.sleep(5)
                continue
            d = (r.json().get("data") or [{}])[0]
            if d.get("emisor"):
                reg = {"s": prueba[0], "e": d["emisor"].replace("\xa0", " "), "d": d.get("denominacion", ""),
                       "v": (d.get("fechaVencimiento") or "")[:10], "m": d.get("moneda", ""), "t": d.get("tipoEspecie", "")}
                break
            time.sleep(0.3)
        esp[b] = reg
        nuevos += 1
    doc["actualizado"] = ahora().isoformat(timespec="seconds")
    guardar("ons_byma.json", doc)
    print(f"Catálogo ON BYMA: {len(esp)} especies ({nuevos} nuevas)")


BANCOS = [  # abreviaturas que usan las gestoras -> nombre del banco (gana la primera que coincide)
    ("Ciudad", r"C(iu)?dad|BCBA"), ("Córdoba", r"C[oó]rdoba|Prov\.? ?Co|Bancor"), ("Provincia", r"Prov|Bapro"),
    ("Nación", r"Naci[oó]n"), ("Santander", r"Santander|Sant\b"), ("Galicia", r"Galicia"), ("Patagonia", r"Patag"),
    ("Supervielle", r"Supervi"), ("BBVA", r"BBVA|Franc[eé]s"), ("Comafi", r"Comaf"), ("Industrial", r"Indus"), ("ICBC", r"ICBC"),
    ("Mariva", r"Mariva"), ("Sol", r"\bSol\b"), ("BST", r"Serv|BST|Transacc"), ("CMF", r"CMF"), ("Hipotecario", r"Hipot"),
    ("Valores", r"Valo"), ("Credicoop", r"Credicoop"), ("Macro", r"Macro"), ("Coinag", r"Coinag"), ("Santa Fe", r"Santa Fe"),
    ("Piano", r"Piano"), ("BACS", r"BACS"), ("Wilobank", r"Wilo"), ("Saenz", r"Saenz|S[aá]enz"), ("Chaco", r"Chaco"),
    ("Entre Ríos", r"E\.? ?R[ií]os|Entre R"), ("Bibank", r"Bibank"), ("Bica", r"Bica"), ("Bice", r"Bice"), ("Brubank", r"Brubank"),
    ("Ualá", r"Ual[aá]"), ("Formosa", r"Formosa"), ("San Juan", r"San Ju"), ("VOII", r"VOII"), ("Meridian", r"Meridian"),
    ("Citibank", r"Citi"), ("JP Morgan", r"Morgan"), ("Bank of America", r"Bank Amer"), ("Bank of New York", r"New York"),
    ("Euroclear", r"Euroclear"), ("Del Sol", r"Del Sol"),
]
BANCOS = [(n, re.compile(p, re.I)) for n, p in BANCOS]
DEPO = re.compile(r"^(Pzo Fi|Cta Cte|Caja de Ahorro)\s*(UVA \$|U\$S|U\$|USD|\$)?\s*\.?\s*(Rem\b)?\s*(.*)$", re.I)


def canonico(nombre):
    """Unifica nombres que son el mismo activo:
    - cauciones colocadoras informadas como 'Merval' o 'BYMA' (es el mismo mercado);
    - plazos fijos y cuentas, con el nombre del banco completo ('Cta Cte $ Rem Bco Cdad BA' -> 'Cuenta remunerada $ Banco Ciudad')."""
    m = re.match(r"Cauci[oó]n Colocadora\s*(U\$S|U\$|USD|\$)", nombre, re.I)
    if m:
        return "Caución colocadora " + ("US$" if "U" in m.group(1).upper() else "$")
    m = DEPO.match(nombre.strip())
    if m:
        resto = m.group(4)
        banco = next((n for n, rx in BANCOS if rx.search(resto)), None)
        if banco:
            mon = (m.group(2) or "$").upper()
            mon = "UVA" if mon.startswith("UVA") else "US$" if mon.startswith("U") else "$"
            tipo = "Plazo fijo" if m.group(1).lower().startswith("pzo") else "Cuenta remunerada" if m.group(3) else "Cuenta a la vista"
            return f"{tipo} {mon} Banco {banco}"
    return nombre


def unificar(items):
    """Suma en una sola línea los activos que quedaron con el mismo nombre."""
    out = {}
    for n, p, c, t in items:
        if n in out:
            out[n][1] = round(out[n][1] + p, 2)
        else:
            out[n] = [n, p, c, t]
    resto = [i for i in out.values() if i[2] == "Resto y otros"]
    return sorted([i for i in out.values() if i[2] != "Resto y otros"], key=lambda i: -i[1]) + resto

def categoria(nombre):
    for c, rx in REGLAS:
        if rx.search(nombre):
            return c
    return "Acciones y otros"


def sembrar_anteriores(doc):
    """Para los fondos que todavía no tienen la cartera de la semana anterior, la busca en las versiones viejas de
    data/carteras.json que quedaron en el historial del repo (API pública de GitHub). Se hace una sola vez."""
    if doc.get("sembrado"):
        return
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return
    falta = {k for k, v in doc["fondos"].items() if v.get("fecha") and v.get("items") and not v.get("prev")}
    hdr = dict(UA, **({"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]} if os.environ.get("GITHUB_TOKEN") else {}))
    commits = requests.get(f"https://api.github.com/repos/{repo}/commits", params={"path": "data/carteras.json", "per_page": 100},
                           headers=hdr, timeout=30).json()
    vistos, puestos = set(), 0
    for c in commits if isinstance(commits, list) else []:
        if not falta:
            break
        dia = c["commit"]["author"]["date"][:10]
        if dia in vistos:   # una versión por día alcanza
            continue
        vistos.add(dia)
        try:
            viejo = requests.get(f"https://raw.githubusercontent.com/{repo}/{c['sha']}/data/carteras.json", timeout=60).json()
        except Exception as e:
            print(f"Carteras anteriores {dia}: {e}")
            continue
        for k in list(falta):
            v, o = doc["fondos"][k], (viejo.get("fondos") or {}).get(k) or {}
            if o.get("fecha") and o.get("items") and o["fecha"] < v["fecha"]:
                v["prev"] = {"fecha": o["fecha"], "items": o["items"]}
                falta.discard(k); puestos += 1
    doc["sembrado"] = True
    print(f"Carteras anteriores: {puestos} fondos con la semana anterior sacada del historial del repo")


def guardar_semana(doc):
    """Una foto por semana de CAFCI (data/historico/carteras/semanas/AAAA-MM-DD.json.gz), para comparar más atrás."""
    import gzip
    if not doc.get("semana"):
        return
    carpeta = os.path.join(DATA, "historico", "carteras", "semanas")
    os.makedirs(carpeta, exist_ok=True)
    foto = {"semana": doc["semana"], "fondos": {k: {"fecha": v.get("fecha"), "items": v.get("items")} for k, v in doc["fondos"].items() if v.get("items")}}
    with gzip.open(os.path.join(carpeta, f"{doc['semana']}.json.gz"), "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump(foto, fh, ensure_ascii=False, separators=(",", ":"))


TOPE_CARTERA = 150   # % del patrimonio: arriba de esto la fuente cargó mal la cartera (montos en lugar de %)


def marcar_suma(v):
    """Los % son sobre el patrimonio neto: con deudas de corto plazo (cauciones tomadoras, rescates a pagar) suman algo más
    de 100%. Se guarda la suma cuando pasa de 100% y se marca como inconsistente la cartera que supera el tope."""
    s = sum((x[1] or 0) for x in v.get("items") or [])
    v.pop("suma", None)
    v.pop("inconsistente", None)
    if s > 100.5:
        v["suma"] = round(s, 1)
    if s > TOPE_CARTERA:
        v["inconsistente"] = True


def aplicar_cnv(doc, objetivo, hoy):
    """Pasa a data/carteras.json las carteras de la CNV (data/carteras_cnv.json) que son más nuevas que las de la CAFCI.
    Devuelve los fondos que quedaron con cartera de la CNV (a esos no hace falta leerles la ficha de la CAFCI)."""
    cnv = leer("carteras_cnv.json", {})
    mapa = (leer("cnv_mapa.json", {}) or {}).get("fondos") or {}
    usados = set()
    for fid, v in (cnv.get("fondos") or {}).items():
        if not v.get("fecha") or not v.get("items") or int(fid) not in objetivo or (mapa.get(fid) or {}).get("valido") is False:
            continue
        cur = doc["fondos"].get(fid) or {}
        if not cur.get("fecha") or v["fecha"] >= cur["fecha"]:
            nuevo = {"visto": cur.get("visto") or hoy.isoformat(), "fecha": v["fecha"], "items": v["items"], "fuente": "CNV"}
            prev = v.get("prev") or ({"fecha": cur["fecha"], "items": cur["items"]} if cur.get("items") and cur.get("fecha") else None)
            if prev and prev["fecha"] < v["fecha"]:
                nuevo["prev"] = prev
            doc["fondos"][fid] = nuevo
            usados.add(fid)
    if cnv.get("semana"):
        doc["semana_cnv"] = cnv["semana"]
    if usados:
        print(f"Carteras CNV: {len(usados)} fondos con la cartera de la CNV (hasta el {cnv.get('semana')})")
    return usados


def actualizar_carteras():
    import time
    t0 = time.time()
    fondos = leer("fondos.json", {})
    if not fondos.get("filas"):
        return
    k = fondos["claves"]
    clases_activas = {int(r[k.index("id")]) for r in fondos["filas"]}
    pn_clase = {int(r[k.index("id")]): r[k.index("pn_pesos")] or 0 for r in fondos["filas"]}
    cat = requests.get(EST + "/consulta-de-fondos.json", headers=UA, timeout=(15, 120)).json()
    clase_a_fondo = {}
    for f in cat.get("fondos", []):
        for c in f.get("clases", []):
            clase_a_fondo[int(c["id"])] = int(f["id"])
    objetivo = sorted({clase_a_fondo[c] for c in clases_activas if c in clase_a_fondo})
    doc = leer("carteras.json", {"fondos": {}})
    if not doc.get("fecha_cartera"):
        # hasta el 25/12/2026 se guardaba la fecha de la cuotaparte en lugar de la de la cartera: se vuelven a leer todas
        # las fichas, se descartan las carteras "anteriores" (estaban mal fechadas) y las fotos semanales viejas
        for v in doc["fondos"].values():
            v.pop("prev", None)
            v["visto"] = "2000-01-01"
        doc["semana"] = ""
        doc["sembrado"] = True
        doc["fecha_cartera"] = True
        carpeta = os.path.join(DATA, "historico", "carteras", "semanas")
        for x in (os.listdir(carpeta) if os.path.isdir(carpeta) else []):
            os.remove(os.path.join(carpeta, x))
        print("Carteras: se corrige la fecha (cuotaparte → cartera); se vuelven a leer todas las fichas")
    doc["clase_a_fondo"] = {str(c): clase_a_fondo[c] for c in clases_activas if c in clase_a_fondo}
    hoy = ahora().date()
    viejos = lambda fid: doc["fondos"].get(str(fid), {}).get("visto", "2000-01-01")
    pend = [fid for fid in objetivo if viejos(fid) <= (hoy - timedelta(days=VIGENCIA_DIAS)).isoformat()]
    pn_fondo = {}
    for c, pn in pn_clase.items():
        if c in clase_a_fondo:
            pn_fondo[clase_a_fondo[c]] = pn_fondo.get(clase_a_fondo[c], 0) + pn
    hechos, cortado = 0, False

    def leer_ficha(fid):
        nonlocal hechos, cortado
        try:
            r = requests.get(f"{EST}/fondos/{fid}", headers=UA, timeout=(10, 30))
        except Exception as e:
            print(f"Cartera {fid}: {e}")
            return
        if r.status_code in (403, 429):
            print(f"Carteras: la CAFCI cortó por exceso de pedidos (HTTP {r.status_code}); sigue en la próxima corrida")
            cortado = True
            return
        h = r.text
        m = re.search(r'data-pie-chart-items-value="([^"]*)"', h)
        # la ficha tiene dos "Valores al": el de la cuotaparte (diario) y, debajo de "Composición de Cartera", el de la cartera,
        # que la CAFCI publica con varias semanas de atraso. La fecha que importa es la segunda.
        fe = re.search(r"Composici[oó]n de Cartera.{0,400}?Valores al (\d\d)/(\d\d)/(\d{4})", h, re.S)
        items = json.loads(unescape(m.group(1))) if m else []
        nueva = f"{fe.group(3)}-{fe.group(2)}-{fe.group(1)}" if fe else None
        ant = doc["fondos"].get(str(fid)) or {}
        if ant.get("fecha") and nueva and nueva < ant["fecha"]:   # ya tiene una más nueva (de la CNV): no se pisa
            ant["visto"] = hoy.isoformat()
            hechos += 1
            time.sleep(PAUSA)
            return
        prev = ant.get("prev")
        if ant.get("fecha") and nueva and ant["fecha"] < nueva and ant.get("items"):
            prev = {"fecha": ant["fecha"], "items": ant["items"]}   # cartera nueva: la anterior queda para comparar
        doc["fondos"][str(fid)] = {
            "visto": hoy.isoformat(),
            "fecha": nueva,
            "items": [[re.sub(r"\s+", " ", x["nombre"]).strip(), x["porcentaje"]] for x in items if x.get("porcentaje") is not None],
        }
        if prev:
            doc["fondos"][str(fid)]["prev"] = prev
        hechos += 1
        time.sleep(PAUSA)

    # carteras de la CNV (scripts/cnv_carteras.py): son las mismas que publica la CAFCI, pero con dos semanas menos de atraso
    try:
        con_cnv = aplicar_cnv(doc, set(objetivo), hoy)
    except Exception as e:
        print(f"Carteras CNV: {e}")
        con_cnv = set()
    pend = [fid for fid in pend if str(fid) not in con_cnv]
    objetivo_cafci = [fid for fid in objetivo if str(fid) not in con_cnv]

    # la CAFCI publica las carteras una vez por semana: una vez por día se miran los 5 fondos más grandes
    # y, si aparece una semana nueva, se vuelven a leer todos los que quedaron con la anterior
    fecha_de = lambda fid: doc["fondos"].get(str(fid), {}).get("fecha") or ""
    sondas = sorted(objetivo_cafci, key=lambda fid: -pn_fondo.get(fid, 0))[:5]
    for fid in sondas:
        if viejos(fid) < hoy.isoformat() and not cortado:
            leer_ficha(fid)
    semana = max([doc.get("semana", "")] + [fecha_de(fid) for fid in sondas])   # semana de la CAFCI (la de la CNV va en semana_cnv)
    if semana != doc.get("semana"):
        print(f"Carteras: la CAFCI ya publicó las del {semana}")
    doc["semana"] = semana
    hace3 = (date.fromisoformat(semana) - timedelta(days=21)).isoformat() if semana else ""
    atrasados = [fid for fid in objetivo_cafci if hace3 <= fecha_de(fid) < semana and viejos(fid) < hoy.isoformat()]   # los que no actualizan nunca, no
    pend = list(dict.fromkeys(sorted(set(pend) - set(sondas), key=lambda fid: (viejos(fid), -pn_fondo.get(fid, 0)))
                              + sorted(atrasados, key=lambda fid: -pn_fondo.get(fid, 0))))
    for fid in pend[:POR_VUELTA]:
        if time.time() - t0 > PRESUPUESTO or cortado:
            break
        leer_ficha(fid)
    try:
        sembrar_anteriores(doc)
    except Exception as e:
        print(f"Carteras anteriores: {e}")
    # categoría y ticker se recalculan siempre (así los cambios de reglas alcanzan a lo ya bajado)
    norm = lambda its: unificar([[canonico(n), p, categoria(n), ticker(n, categoria(n))] for n, p, *_ in its])
    for v in doc["fondos"].values():
        v["items"] = norm(v["items"])
        if v.get("prev"):
            v["prev"]["items"] = norm(v["prev"]["items"])
        marcar_suma(v)
        if v.get("prev"):
            marcar_suma(v["prev"])
    # se descartan fondos que ya no tienen clases con patrimonio
    doc["fondos"] = {k2: v for k2, v in doc["fondos"].items() if int(k2) in set(objetivo)}
    doc["actualizado"] = ahora().isoformat(timespec="seconds")
    guardar("carteras.json", doc)
    guardar_semana(doc)
    con = sum(1 for v in doc["fondos"].values() if v["items"])
    print(f"Carteras: {hechos} fichas leídas en esta vuelta, {con} de {len(objetivo)} fondos con cartera, faltan {max(0, len(pend) - hechos)}")



# ------------------------------------------------------------------ benchmarks (referencias de mercado)
BCRA = "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/{id}?desde={desde}&hasta={hasta}&limit=3000"
PAGINAS = "https://brandoniagustin.github.io"
REFERENCIAS = [  # id, nombre, fuente, serie, tipo (indice: variación del valor; tasa: TNA capitalizada a diario)
    ("cer", "Inflación (CER)", "bcra", 30, "indice"),
    ("badlar", "Badlar bancos privados", "bcra", 7, "tasa"),
    ("tamar", "TAMAR bancos privados", "bcra", 44, "tasa"),
    ("pf30", "Plazo fijo 30 días", "bcra", 12, "tasa"),
    ("a3500", "Dólar oficial (A3500)", "pag", "a3500", "indice"),
    ("mep", "Dólar MEP", "pag", "mep", "indice"),
    ("ccl", "Dólar CCL", "pag", "ccl", "indice"),
    ("merval", "Merval", "pag", "merval", "indice"),
    ("rofex20", "Rofex 20", "pag", "rofex20", "indice"),
]
# benchmark declarado en la CAFCI -> referencia propia (los que no se pueden replicar quedan sin comparación)
BENCH_REF = {"Badlar": "badlar", "S&P Merval": "merval", "S&P Mar": "merval", "Merval 25": "merval", "S&P Mer 25": "merval",
             "A3500": "a3500", "Rofex 20": "rofex20"}


def _get_json(url):
    try:
        r = requests.get(url, headers=UA, timeout=(10, 60))
    except requests.exceptions.SSLError:
        requests.packages.urllib3.disable_warnings()
        r = requests.get(url, headers=UA, timeout=(10, 60), verify=False)
    r.raise_for_status()
    return r


def serie_pag(nombre):
    """Series de las otras páginas del sitio: [(fecha iso, valor)]"""
    if nombre == "a3500":
        return [(x["fecha"], x["a3500"]) for x in _get_json(f"{PAGINAS}/Spot-Futuros/data/a3500_diario.json").json() if x.get("a3500")]
    if nombre in ("mep", "ccl"):
        out = []
        for x in _get_json(f"{PAGINAS}/dolar-mep-ccl/data/series.json").json():
            d = x.get("al30d" if nombre == "mep" else "al30c")
            if x.get("al30") and d:
                out.append((x["fecha"], x["al30"] / d))
        return out
    txt = _get_json(f"{PAGINAS}/Merval-Rofex20/indices/data/{nombre}_historico.csv").text.strip().splitlines()
    out = []
    for linea in txt[1:]:
        c = linea.split(",")
        try:
            out.append((c[0], float(c[4])))
        except (IndexError, ValueError):
            pass
    return out


def valor_al(serie, f):
    """Último valor con fecha <= f (serie ordenada)."""
    v = None
    for d, x in serie:
        if d <= f:
            v = x
        else:
            break
    return v


def rend_indice(serie, base, fin):
    a, b = valor_al(serie, base), valor_al(serie, fin)
    return round((b / a - 1) * 100, 4) if a and b else None


def rend_tasa(serie, base, fin):
    """Capitaliza a diario la TNA vigente cada día corrido entre base (excluida) y fin."""
    if not serie or serie[0][0] > base:
        return None
    d0, d1 = date.fromisoformat(base), date.fromisoformat(fin)
    acum, d = 1.0, d0
    while d < d1:
        tna = valor_al(serie, d.isoformat())
        if tna is None:
            return None
        acum *= 1 + tna / 100 / 365
        d += timedelta(days=1)
    return round((acum - 1) * 100, 4)


def actualizar_benchmarks():
    meta = leer("fondos.json", {})
    if not meta.get("fecha"):
        return
    fin = meta["fecha"]
    bases = {"var_d": meta.get("anterior"), "var_m": meta.get("mes"), "var_a": meta.get("anio"), "var_12": meta.get("doce")}
    desde = (min(b for b in bases.values() if b) if any(bases.values()) else fin)
    desde = (date.fromisoformat(desde) - timedelta(days=15)).isoformat()
    refs = []
    for rid, nombre, fuente, serie_id, tipo in REFERENCIAS:
        try:
            if fuente == "bcra":
                det = _get_json(BCRA.format(id=serie_id, desde=desde, hasta=fin)).json()["results"][0]["detalle"]
                serie = sorted((x["fecha"], x["valor"]) for x in det)
            else:
                serie = sorted(serie_pag(serie_id))
        except Exception as e:
            print(f"Benchmark {rid}: {e}")
            continue
        fn = rend_indice if tipo == "indice" else rend_tasa
        per = {k: (fn(serie, b, fin) if b else None) for k, b in bases.items()}
        refs.append({"id": rid, "nombre": nombre, "tipo": tipo, "per": per,
                     "ultimo": serie[-1] if serie else None})
    # benchmark que declara cada fondo en la CAFCI
    bench = {}
    try:
        cat = _get_json(EST + "/consulta-de-fondos.json").json()
        for f in cat.get("fondos", []):
            b = (f.get("benchmark") or {}).get("nombre")
            if b and b not in ("No Registrado",):
                bench[str(f["id"])] = b
    except Exception as e:
        print(f"Benchmarks declarados: {e}")
    doc = {"fecha": fin, "bases": bases, "referencias": refs, "bench_fondo": bench, "bench_ref": BENCH_REF,
           "actualizado": ahora().isoformat(timespec="seconds")}
    previo = leer("benchmarks.json", {})
    if {k: v for k, v in previo.items() if k != "actualizado"} != json.loads(json.dumps({k: v for k, v in doc.items() if k != "actualizado"})):
        guardar("benchmarks.json", doc)
    print(f"Benchmarks: {len(refs)} referencias, {len(bench)} fondos con benchmark declarado")

if __name__ == "__main__":
    main()
    try:
        rellenar_historia()
    except Exception as e:
        print(f"Historia: {e}")
    try:
        armar_mm_y_nuevos()
    except Exception as e:
        print(f"Money market / nuevos: {e}")
    try:
        actualizar_benchmarks()
    except Exception as e:
        print(f"Benchmarks: {e}")
    try:
        actualizar_catalogo_on()
    except Exception as e:
        print(f"Catálogo ON: {e}")
    try:
        actualizar_carteras()
    except Exception as e:
        print(f"Carteras: {e}")
    try:
        guardar_carteras_del_mes()
    except Exception as e:
        print(f"Carteras del mes: {e}")
