"""
Carteras de los FCI desde la CNV (ficha de cada fondo, "Composición Semanal Cartera", art. 34 Cap. XI).

La CAFCI muestra las mismas carteras (mismos activos y porcentajes), pero con unas dos semanas más de atraso.
La CNV además guarda todas las semanas anteriores (?fecha=AAAA-MM-DD), así que se puede armar la serie semanal.

Genera:
- data/cnv_mapa.json          qué fondo de la CNV corresponde a cada fondo de la CAFCI (por nombre, validado con el
                              patrimonio: el total que informa la CNV tiene que coincidir con el de la planilla diaria).
- data/carteras_cnv.json      la última cartera de cada fondo (y la de la semana anterior), que scripts/fci.py usa en
                              data/carteras.json en lugar de la de la CAFCI cuando es más nueva.
- data/historico/carteras/cnv/AAAA-MM-DD.json.gz
                              una foto por semana (viernes) con la cartera y el patrimonio de cada fondo.

La página de la CNV es lenta (20 a 80 segundos por ficha): se trabaja de a tandas, con un presupuesto de tiempo por
corrida. Primero lo nuevo (semana publicada), después se completa la historia hacia atrás.

Uso:  python scripts/cnv_carteras.py [--presupuesto MINUTOS]
"""
import gzip
import json
import os
import re
import sys
import threading
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from html import unescape

import requests

ART = timezone(timedelta(hours=-3))
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(RAIZ, "data")
SEMANAS = os.path.join(DATA, "historico", "carteras", "cnv")
CNV = "https://www.cnv.gov.ar/SitioWeb/FondosComunesInversion"
UA = {"User-Agent": "Mozilla/5.0 (compatible; FCI/1.0; +https://mercadocontado.com.ar/)"}

HISTORIA_DESDE = "2026-10-02"   # primer viernes que se reconstruye hacia atrás
COBERTURA = 0.97                # la historia se arma con los fondos más grandes hasta cubrir este % del patrimonio
HILOS = 3                       # pedidos simultáneos a la CNV (es lenta; no conviene apretarla más)
TOLERANCIA = 0.03               # diferencia máxima de patrimonio CNV vs CAFCI para aceptar que es el mismo fondo
SONDAS = 5                      # fondos grandes que se miran en cada corrida para saber si ya hay semana nueva


def ahora():
    return datetime.now(ART)


def leer(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return defecto


def guardar(ruta, doc):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, ruta)


def leer_gz(ruta, defecto):
    try:
        with gzip.open(ruta, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError, EOFError):
        return defecto


def guardar_gz(ruta, doc):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, ruta)


# ------------------------------------------------------------------ pedidos a la CNV
_local = threading.local()


def sesion():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(UA)
    return _local.s


def get(url, intentos=3):
    ultimo = None
    for i in range(intentos):
        try:
            try:
                r = sesion().get(url, timeout=(20, 150))
            except requests.exceptions.SSLError:
                requests.packages.urllib3.disable_warnings()
                r = sesion().get(url, timeout=(20, 150), verify=False)
            if r.status_code == 200:
                return r.text
            ultimo = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            ultimo = str(e)[:120]
        time.sleep(5 * (i + 1))
    raise RuntimeError(ultimo)


def texto(h):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def numero(t):
    t = t.strip()
    if not t or not re.fullmatch(r"-?[\d.]+(,\d+)?", t):
        return None
    return float(t.replace(".", "").replace(",", "."))


def ficha(cnv_id, fecha=None):
    """Cartera de un fondo en la CNV. Sin fecha, la última publicada; con fecha (AAAA-MM-DD), la vigente a ese día.
    Devuelve {fecha, nombre, gerente, moneda, pn, items: [[nombre, %]]} o None si la ficha no tiene cartera."""
    url = f"{CNV}/DetallesFCI/{cnv_id}" + (f"?fecha={fecha}&compo=true" if fecha else "")
    h = get(url)
    i = h.find('id="1b"')
    if i < 0:
        return None
    sec = h[i:]
    fin = sec.find("Porcentajes calculados")
    sec = sec[:fin] if fin > 0 else sec[:200000]
    filas = [[texto(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
             for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", sec, re.S)]
    meta = {f[0]: f[1] for f in filas if len(f) == 2}
    m = re.match(r"(\d\d)/(\d\d)/(\d\d)$", meta.get("Cartera al (*)", ""))
    if not m:
        return None
    out = {"fecha": f"20{m.group(3)}-{m.group(2)}-{m.group(1)}", "nombre": meta.get("Fondo"), "gerente": meta.get("Gerente"),
           "moneda": None, "pn": None, "items": []}
    # tabla de composición: filas de grupo (en negrita, con el total en la 3ª columna) y filas de activo (% en la 2ª)
    grupo, items = None, []

    def cerrar():
        # lo que el grupo informa en total y no detalla (ej. "Disponibilidades" de los money market) va como una línea
        if grupo and grupo["total"]:
            resto = round(grupo["total"] - grupo["suma"], 2)
            if resto >= 0.05:   # (si los activos suman más que el total del grupo, es por pasivos: no se agrega nada)
                n = grupo["nombre"]
                n = "Disponibilidades" if n.lower().startswith("disponibilidades") else \
                    "Resto de Activos" if re.match(r"(otros activos|pasivos)", n, re.I) else f"Resto de Activos ({n})"
                items.append([n, resto])

    for f in filas:
        if len(f) != 3 or f[0].startswith("Detalle"):
            continue
        nom, p, tot = f
        if re.fullmatch(r"\((.+)\)", nom) and numero(p) is not None:    # "(Peso Argentina) | 8.743.893.082.213,09"
            out["moneda"], out["pn"] = nom[1:-1], numero(p)
            continue
        if not nom:
            continue
        if numero(p) is not None:                                        # activo
            items.append([nom, numero(p)])
            if grupo:
                grupo["suma"] += numero(p)
        else:                                                            # grupo
            cerrar()
            grupo = {"nombre": nom, "total": numero(tot), "suma": 0.0}
    cerrar()
    out["items"] = [[n, round(p, 2)] for n, p in items if p]
    return out


def lista_cnv():
    """Fondos que lista la CNV en su buscador: [(id, nombre)]."""
    h = get(CNV)
    i = h.find('name="Lfc"')
    sel = h[i:h.find("</select>", i)]
    return [(int(v), texto(n)) for v, n in re.findall(r'<option value="(\d+)">(.*?)</option>', sel, re.S)]


# ------------------------------------------------------------------ correspondencia CAFCI ↔ CNV
STOP = {"de", "del", "la", "el", "y", "en", "para", "abierto", "fcia", "fcic", "ley", "n", "clase"}


def norm(s):
    s = unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^sf\d+\s*-\s*", "", s)                 # "SF07-Super Ahorro $"
    s = re.sub(r"\s+ex\s+.*$", "", s)                   # "Alpha Pesos Ex 1784 INVERSION PESOS"
    s = re.sub(r"fondo comun de inversion(es)?( abierto)?|f\s*\.\s*c\s*\.\s*i\s*\.?|\bfci\b", " ", s)
    s = re.sub(r"u\$s|us\$|\busd\b", " dolares ", s).replace("$", " pesos ")
    s = re.sub(r"\bdolar\b", "dolares", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s)).strip()


def tokens(s):
    return {w for w in norm(s).split() if w not in STOP}


def fondos_cafci():
    """{id de fondo CAFCI: {nombre, gerente, pn (en pesos), moneda}} con los fondos que hoy tienen patrimonio."""
    F = leer(os.path.join(DATA, "fondos.json"), {})
    C = leer(os.path.join(DATA, "carteras.json"), {})
    ca = C.get("clase_a_fondo") or {}
    k = F.get("claves") or []
    out = {}
    for r in F.get("filas") or []:
        fid = ca.get(str(r[k.index("id")]))
        if not fid:
            continue
        o = out.setdefault(str(fid), {"nombre": r[k.index("fondo")], "gerente": r[k.index("gerente")], "pn": 0, "moneda": r[k.index("moneda")]})
        o["pn"] += r[k.index("pn_pesos")] or 0
    return out


def armar_mapa(mapa, cafci):
    """Completa la correspondencia para los fondos que todavía no la tienen: primero nombre igual (normalizado);
    si no, mismos términos en el nombre. La validación con el patrimonio se hace al leer la primera ficha."""
    faltan = [fid for fid in cafci if fid not in mapa["fondos"]]
    if not faltan and mapa.get("lista"):
        return
    lista = lista_cnv()
    mapa["lista"] = len(lista)
    por_nombre = {}
    for i, n in lista:
        por_nombre.setdefault(norm(n), []).append(i)
    tomados = {v["cnv"] for v in mapa["fondos"].values() if v.get("cnv") and v.get("valido") is not False}
    toks = [(i, n, tokens(n)) for i, n in lista]
    nuevos = 0
    for fid in sorted(faltan, key=lambda f: -cafci[f]["pn"]):
        nom = cafci[fid]["nombre"]
        c = por_nombre.get(norm(nom), [])
        cand, metodo = (c[0], "nombre") if len(c) == 1 and c[0] not in tomados else (None, None)
        if not cand:
            t = tokens(nom)
            iguales = [i for i, n, u in toks if u == t and i not in tomados]
            if t and len(iguales) == 1:
                cand, metodo = iguales[0], "terminos"
        mapa["fondos"][fid] = {"cnv": cand, "metodo": metodo, "valido": None, "nombre": nom}
        if cand:
            tomados.add(cand)
            nuevos += 1
    print(f"CNV: {nuevos} fondos nuevos relacionados por nombre ({len(lista)} en el buscador de la CNV)")


_fotos = {}


def pn_cafci(nombre, fecha):
    """Patrimonio (en la moneda del fondo) que informó la planilla diaria de la CAFCI para ese fondo, ese día o el
    día hábil anterior más cercano. None si no hay foto."""
    d = date.fromisoformat(fecha)
    for _ in range(6):
        f = d.isoformat()
        if f not in _fotos:
            _fotos[f] = leer_gz(os.path.join(DATA, "historico", f[:4], f"{f}.json.gz"), None)
        foto = _fotos[f]
        if foto:
            k = foto["claves"]
            filas = [r for r in foto["filas"] if foto["fondos"][r[k.index("fondo")]] == nombre]
            if filas:
                return sum(r[k.index("pn")] or 0 for r in filas)
        d -= timedelta(days=1)
    return None


def validar(entrada, nombre_cafci, f):
    """Compara el patrimonio de la ficha de la CNV con el de la planilla de la CAFCI del mismo día."""
    if entrada.get("valido") is not None or not f or not f.get("pn"):
        return
    p = pn_cafci(nombre_cafci, f["fecha"])
    if p is None:
        return
    dif = abs(f["pn"] / p - 1) if p else 1
    entrada["valido"] = dif <= TOLERANCIA
    entrada["dif_pn"] = round(dif * 100, 2)
    if not entrada["valido"]:
        print(f"CNV: '{nombre_cafci}' ≠ '{f.get('nombre')}' (patrimonio {dif * 100:.1f}% distinto); se descarta la relación")


# ------------------------------------------------------------------ semanas
def viernes(d):
    return d - timedelta(days=(d.weekday() - 4) % 7)


def ruta_semana(s):
    return os.path.join(SEMANAS, f"{s}.json.gz")


def main():
    t0 = time.time()
    presupuesto = 300 * 60
    if "--presupuesto" in sys.argv:
        presupuesto = float(sys.argv[sys.argv.index("--presupuesto") + 1]) * 60
    queda = lambda: presupuesto - (time.time() - t0)

    cafci = fondos_cafci()
    if not cafci:
        print("CNV: falta data/fondos.json")
        return
    mapa = leer(os.path.join(DATA, "cnv_mapa.json"), {"fondos": {}})
    est = leer(os.path.join(DATA, "carteras_cnv.json"), {"fondos": {}})
    try:
        armar_mapa(mapa, cafci)
    except Exception as e:
        print(f"CNV: no se pudo leer el buscador ({e})")
    hoy = ahora().date().isoformat()
    usables = lambda: [fid for fid in sorted(cafci, key=lambda f: -cafci[f]["pn"])
                       if (mapa["fondos"].get(fid) or {}).get("cnv") and mapa["fondos"][fid].get("valido") is not False]
    lock = threading.Lock()
    leidas = [0]

    def leer_ultima(fid):
        m = mapa["fondos"][fid]
        try:
            f = ficha(m["cnv"])
        except Exception as e:
            print(f"CNV {cafci[fid]['nombre']}: {e}")
            return
        with lock:
            leidas[0] += 1
            validar(m, cafci[fid]["nombre"], f)
            e = est["fondos"].get(fid) or {}
            e["visto"] = hoy
            if f and f["items"] and m.get("valido") is not False:
                if e.get("fecha") and e["fecha"] < f["fecha"] and e.get("items"):
                    e["prev"] = {"fecha": e["fecha"], "items": e["items"]}
                e.update({"cnv": m["cnv"], "fecha": f["fecha"], "items": f["items"], "pn": f["pn"], "moneda": f["moneda"]})
                semana_guardar(viernes(date.fromisoformat(f["fecha"])).isoformat(), fid, f)
            est["fondos"][fid] = e

    pendientes_semana = {}

    def semana_guardar(s, fid, f):
        doc = pendientes_semana.get(s) or leer_gz(ruta_semana(s), {"semana": s, "fondos": {}})
        doc["fondos"][fid] = {"fecha": f["fecha"], "pn": f["pn"], "moneda": f["moneda"], "items": f["items"]}
        pendientes_semana[s] = doc

    def correr(tareas, fn):
        """Hasta HILOS pedidos a la vez; no larga ninguno nuevo cuando se está por acabar el presupuesto."""
        it, activos = iter(tareas), set()
        with ThreadPoolExecutor(HILOS) as ex:
            while True:
                while len(activos) < HILOS and queda() > 180:
                    t = next(it, None)
                    if t is None:
                        break
                    activos.add(ex.submit(fn, *t) if isinstance(t, tuple) else ex.submit(fn, t))
                if not activos:
                    break
                _, activos = wait(activos, return_when=FIRST_COMPLETED)

    # 1) sondas: ¿hay semana nueva? (los fondos más grandes, una vez por día)
    lista = usables()
    sondas = [fid for fid in lista[:SONDAS] if (est["fondos"].get(fid) or {}).get("visto") != hoy]
    correr(sondas, leer_ultima)
    fechas = [(est["fondos"].get(fid) or {}).get("fecha") or "" for fid in usables()[:SONDAS]]
    semana = max([est.get("semana", "")] + fechas)
    if semana != est.get("semana"):
        print(f"CNV: carteras publicadas hasta el {semana}")
    est["semana"] = semana

    # 2) los fondos que todavía no tienen esa semana (o nunca se leyeron), de mayor a menor
    lista = usables()
    atras = [fid for fid in lista if (est["fondos"].get(fid) or {}).get("fecha", "") < semana
             and (est["fondos"].get(fid) or {}).get("visto") != hoy]
    correr(atras, leer_ultima)

    # 3) historia hacia atrás: cada viernes desde HISTORIA_DESDE, con los fondos grandes (hasta COBERTURA del patrimonio)
    total = sum(cafci[f]["pn"] for f in cafci) or 1
    grandes, acum = [], 0
    for fid in sorted(cafci, key=lambda f: -cafci[f]["pn"]):
        if acum / total >= COBERTURA:
            break
        acum += cafci[fid]["pn"]
        if fid in lista:
            grandes.append(fid)
    hist = est.setdefault("historia", {"sin": {}})
    semanas_obj = []
    if semana:
        s = viernes(date.fromisoformat(semana)) - timedelta(days=7)
        while s.isoformat() >= HISTORIA_DESDE:
            semanas_obj.append(s.isoformat())
            s -= timedelta(days=7)

    def leer_semana(s, fid):
        try:
            f = ficha(mapa["fondos"][fid]["cnv"], s)
        except Exception as e:
            print(f"CNV {cafci[fid]['nombre']} {s}: {e}")
            return
        with lock:
            leidas[0] += 1
            if f and f["items"] and viernes(date.fromisoformat(f["fecha"])).isoformat() == s:
                semana_guardar(s, fid, f)
            else:   # ese viernes el fondo no tenía cartera (todavía no existía, o no la presentó): no se vuelve a pedir
                hist["sin"].setdefault(s, []).append(fid)

    tareas = []
    for s in semanas_obj:
        ya = set((pendientes_semana.get(s) or leer_gz(ruta_semana(s), {"fondos": {}}))["fondos"]) | set(hist["sin"].get(s, []))
        tareas += [(s, fid) for fid in grandes if fid not in ya]
    if tareas:
        print(f"CNV: historia, faltan {len(tareas)} carteras semanales ({len(semanas_obj)} semanas × {len(grandes)} fondos)")
    correr(tareas, leer_semana)

    for s, doc in pendientes_semana.items():
        guardar_gz(ruta_semana(s), doc)
    # la cartera "anterior" de cada fondo sale de la foto semanal previa más cercana (si no la tenía ya)
    for fid, e in est["fondos"].items():
        if e.get("fecha") and not (e.get("prev") and e["prev"]["fecha"] < e["fecha"]):
            s = viernes(date.fromisoformat(e["fecha"])) - timedelta(days=7)
            for _ in range(4):
                doc = pendientes_semana.get(s.isoformat()) or leer_gz(ruta_semana(s.isoformat()), None)
                if doc and fid in doc["fondos"]:
                    e["prev"] = {"fecha": doc["fondos"][fid]["fecha"], "items": doc["fondos"][fid]["items"]}
                    break
                s -= timedelta(days=7)
    est["actualizado"] = ahora().isoformat(timespec="seconds")
    mapa["actualizado"] = est["actualizado"]
    guardar(os.path.join(DATA, "cnv_mapa.json"), mapa)
    guardar(os.path.join(DATA, "carteras_cnv.json"), est)
    con = [fid for fid in usables() if (est["fondos"].get(fid) or {}).get("fecha") == semana]
    cub = sum(cafci[f]["pn"] for f in con) / total * 100
    falta_hist = sum(1 for s, fid in tareas if fid not in (pendientes_semana.get(s) or {}).get("fondos", {})
                     and fid not in hist["sin"].get(s, []))
    print(f"CNV: {leidas[0]} fichas leídas en {(time.time() - t0) / 60:.0f} min. Semana {semana}: {len(con)} fondos "
          f"({cub:.1f}% del patrimonio). Historia: faltan {max(0, falta_hist)} carteras.")


if __name__ == "__main__":
    main()
