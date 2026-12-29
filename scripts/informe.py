"""
Informe semanal de FCI: rotación de carteras de la industria + flujos y patrimonio de la semana.

Lee lo que ya guarda scripts/fci.py y escribe:
  data/informe/AAAA-MM-DD.json   los números del informe (los usa informe.html)
  informe/AAAA-MM-DD.pdf         el PDF para compartir
  informe/AAAA-MM-DD.jpg         la placa para redes (1080x1350)
  data/informe/indice.json       la lista de informes, cada uno "borrador" o "publicado"

Arriba van los flujos de la semana (lo más nuevo); después la rotación de carteras, con su fecha a la vista, y la tendencia
de las últimas semanas con las fotos semanales de la CNV (data/historico/carteras/cnv/).

Dos partes con fechas distintas:
  - Rotación de carteras: la CAFCI publica la composición de cartera con varias semanas de atraso (p. ej. el 24/12 muestra
    la del 27/11). Para cada fondo con la última cartera publicada se la compara con la anterior del mismo fondo; el cambio
    de peso de cada activo se pasa a pesos con el patrimonio del fondo. Así se mide qué compraron y vendieron, sin mezclarlo
    con suscripciones, rescates ni precios.
  - Flujos y patrimonio: la semana que terminó (planilla diaria de la CAFCI).

Uso:  python scripts/informe.py            genera (o regenera) el informe de la última semana como borrador
      python scripts/informe.py --publicar marca como publicado el último informe (y lo regenera)
      PUBLICAR_AUTO=1 python scripts/informe.py   genera y publica directamente
"""
import gzip
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(RAIZ, "data")
SALIDA = os.path.join(RAIZ, "informe")
URL = "https://mercadocontado.com.ar/FCI/informe.html"
TZ = timezone(timedelta(hours=-3))
RESTO = "Resto y otros"
LIQUIDEZ = {"Plazo fijo", "Cuentas a la vista", "Cauciones"}
CORTOS = {"Tasa fija (Lecap/Boncap)": "Lecap/Boncap", "Obligaciones negociables": "ONs", "Soberanos en dólares": "Soberanos USD",
          "Provinciales y municipales": "Provinciales", "Bonos del Tesoro de EE.UU.": "Treasuries", "Fideicomisos financieros": "Fideicomisos",
          "Cheques y pagarés": "Cheques/pagarés", "Cuentas a la vista": "Cuentas a la vista", "Futuros y opciones": "Futuros/opciones"}
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


LETRA_MES = {"E": 1, "F": 2, "M": 3, "A": 4, "Y": 5, "J": 6, "L": 7, "G": 8, "S": 9, "O": 10, "N": 11, "D": 12}


def vencimiento(t):
    """Fecha de vencimiento de las letras del Tesoro con ticker tipo S30N6, D29E7, X30N6, M10Y7, T15E7 (día, letra del mes, año)."""
    import re
    m = re.fullmatch(r"[A-Z](\d{2})([EFMAYJLGSOND])(\d)", t or "")
    if not m:
        return None
    try:
        return date(2020 + int(m.group(3)), LETRA_MES[m.group(2)], int(m.group(1)))
    except ValueError:
        return None


def leer(ruta, defecto=None):
    try:
        if ruta.endswith(".gz"):
            with gzip.open(ruta, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        with open(ruta, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return defecto


def escribir(ruta, doc):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))


def d(s):
    return date.fromisoformat(s[:10])


def fd(s):
    return f"{s[8:10]}/{s[5:7]}" if s else "—"


def fecha_larga(s):
    x = d(s)
    return f"{x.day} de {MESES[x.month - 1]}"


def corto(k):
    return CORTOS.get(k, k)


# ---------------------------------------------------------------- datos de base
def patrimonio_por_fondo(fondos_doc, clase_a_fondo):
    """Patrimonio en pesos de cada fondo (suma de sus clases) con su tipo, gestora y nombre."""
    K = fondos_doc["claves"]
    out = {}
    for fila in fondos_doc["filas"]:
        f = dict(zip(K, fila))
        fid = clase_a_fondo.get(str(f["id"]))
        if fid is None:
            continue
        e = out.setdefault(str(fid), {"pn": 0, "tipo": f["tipo"], "fondo": f["fondo"], "gerente": f["gerente"], "moneda": f["moneda"]})
        e["pn"] += f["pn_pesos"] or 0
    return out


def peso_cat(items):
    m = {}
    for n, p, k, *_ in items:
        m[k] = m.get(k, 0) + (p or 0)
    return m


def peso_act(items):
    m = {}
    for n, p, k, t in (list(x) + [None] * (4 - len(x)) for x in items):
        if k == RESTO:
            continue
        key = t or n
        z = m.setdefault(key, {"n": n, "k": k, "t": t, "p": 0})
        z["p"] += p or 0
    return m


TOPE_CARTERA = 150   # % del patrimonio: arriba de esto la fuente cargó mal la cartera (montos en lugar de %)


def rara(items):
    return sum((x[1] or 0) for x in items or []) > TOPE_CARTERA


def tendencia(semanas=8):
    """Peso de cada tipo de activo en la cartera de la industria, semana a semana (fotos semanales de la CNV, fondos en pesos)."""
    import glob
    try:
        import fci
        cat = fci.categoria
    except Exception as e:
        print(f"Tendencia: no se pudo cargar la clasificación de activos ({e})")
        return []
    out, docs = [], []
    for ruta in sorted(glob.glob(os.path.join(DATA, "historico", "carteras", "cnv", "*.json.gz")))[-semanas:]:
        doc = leer(ruta, {}) or {}
        if len(doc.get("fondos") or {}) >= 50:
            docs.append((ruta, doc))
    # los mismos fondos en todas las semanas: si cambia la muestra, los pesos se mueven sin que nadie compre ni venda
    comunes = set.intersection(*(set(doc["fondos"]) for _, doc in docs)) if docs else set()
    comunes -= {fid for _, doc in docs for fid, e in doc["fondos"].items() if rara(e.get("items"))}   # con datos mal cargados alguna semana
    for ruta, doc in docs:
        tot, m, n = 0, {}, 0
        for fid, e in doc["fondos"].items():
            if fid not in comunes:
                continue
            if "Peso" not in (e.get("moneda") or "") or not e.get("pn") or not e.get("items") or rara(e["items"]):
                continue
            n += 1
            tot += e["pn"]
            for nombre, p in e["items"]:
                k = cat(nombre)
                m[k] = m.get(k, 0) + e["pn"] * (p or 0) / 100
        if tot and n >= 50:
            out.append({"semana": doc.get("semana") or os.path.basename(ruta)[:10], "fondos": n, "pn": round(tot),
                        "pesos": {k: round(v / tot * 100, 2) for k, v in sorted(m.items(), key=lambda kv: -kv[1]) if k != RESTO}})
    return out


# ---------------------------------------------------------------- cálculo
def calcular():
    cart = leer(os.path.join(DATA, "carteras.json"), {})
    fondos_doc = leer(os.path.join(DATA, "fondos.json"), {})
    historia = (leer(os.path.join(DATA, "historia.json"), {}) or {}).get("puntos", [])
    if not cart.get("fondos") or not fondos_doc.get("filas"):
        raise SystemExit("Faltan data/carteras.json o data/fondos.json")
    PF = patrimonio_por_fondo(fondos_doc, cart["clase_a_fondo"])
    if not cart.get("fecha_cartera"):
        raise SystemExit("Las carteras todavía tienen la fecha vieja (de la cuotaparte): esperar a que fci.py las vuelva a leer")
    # fecha de la última cartera publicada: la de la CNV (dos semanas más nueva) si ya está, si no la de la CAFCI
    semana = max(cart.get("semana") or "", cart.get("semana_cnv") or "")
    if not semana:
        raise SystemExit("Todavía no hay fecha de cartera publicada")

    cat, act, tipos, fon = {}, {}, {}, []
    cub, n, previas = 0, 0, {}
    for fid, e in PF.items():
        c = cart["fondos"].get(fid)
        if not c or not c.get("items") or e["pn"] <= 0 or c.get("fecha") != semana or rara(c["items"]):
            continue
        antes = c.get("prev")
        if not antes or not antes.get("items") or rara(antes["items"]) or not antes.get("fecha") or antes["fecha"] >= c["fecha"] \
                or (d(c["fecha"]) - d(antes["fecha"])).days > 35:   # sin cartera anterior cercana para comparar
            continue
        previas[antes["fecha"]] = previas.get(antes["fecha"], 0) + e["pn"]
        n += 1
        cub += e["pn"]
        A, B = peso_cat(antes["items"]), peso_cat(c["items"])
        t = tipos.setdefault(e["tipo"], {"pn": 0, "n": 0, "cat": {}})
        t["pn"] += e["pn"]
        t["n"] += 1
        dc = {}
        for k in set(A) | set(B):
            z = cat.setdefault(k, {"a": 0, "b": 0})
            z["a"] += e["pn"] * A.get(k, 0) / 100
            z["b"] += e["pn"] * B.get(k, 0) / 100
            tz = t["cat"].setdefault(k, {"a": 0, "b": 0})
            tz["a"] += e["pn"] * A.get(k, 0) / 100
            tz["b"] += e["pn"] * B.get(k, 0) / 100
            if k != RESTO:
                dc[k] = B.get(k, 0) - A.get(k, 0)
        a, bb = peso_act(antes["items"]), peso_act(c["items"])
        for key in set(a) | set(bb):
            x = bb.get(key) or a.get(key)
            z = act.setdefault(key, {"n": x["n"], "k": x["k"], "t": x["t"], "a": 0, "b": 0, "suben": 0, "bajan": 0, "entran": 0, "salen": 0})
            pa, pb = (a.get(key) or {}).get("p", 0), (bb.get(key) or {}).get("p", 0)
            z["a"] += e["pn"] * pa / 100
            z["b"] += e["pn"] * pb / 100
            z["suben"] += pb > pa + 0.05
            z["bajan"] += pb < pa - 0.05
            z["entran"] += key not in a
            z["salen"] += key not in bb
        rot = sum(abs(v) for v in dc.values()) / 2
        mov = sorted(dc.items(), key=lambda kv: kv[1])
        fon.append({"fid": fid, "fondo": e["fondo"], "gerente": e["gerente"], "tipo": e["tipo"], "pn": e["pn"], "rot": round(rot, 1),
                    "sube": [[k, round(v, 1)] for k, v in mov[::-1] if v >= 1][:2], "baja": [[k, round(v, 1)] for k, v in mov if v <= -1][:2],
                    "desde": antes["fecha"], "hasta": c["fecha"]})
    if not n:
        raise SystemExit(f"Todavía no hay fondos con la cartera al {semana} y una anterior para comparar")
    base_fecha = max(previas, key=previas.get)   # la cartera anterior más común (ponderada por patrimonio)
    total_pub = sum(e["pn"] for fid, e in PF.items() if (cart["fondos"].get(fid) or {}).get("fecha") == semana)
    total_ind = sum(e["pn"] for e in PF.values())

    def tabla_cat(C, base_pn):
        L = [{"k": k, "a": z["a"] / base_pn * 100, "b": z["b"] / base_pn * 100, "pp": (z["b"] - z["a"]) / base_pn * 100,
              "d": z["b"] - z["a"]} for k, z in C.items() if k != RESTO]
        L.sort(key=lambda x: -x["b"])
        return [{k: (round(v, 2) if isinstance(v, float) and k != "d" else (round(v) if k == "d" else v)) for k, v in x.items()} for x in L]

    categorias = tabla_cat(cat, cub)
    por_tipo = []
    for tp, t in sorted(tipos.items(), key=lambda kv: -kv[1]["pn"]):
        if t["pn"] < 0.003 * cub:   # tipos chicos: no aportan al resumen
            continue
        L = tabla_cat(t["cat"], t["pn"])
        sube = sorted([x for x in L if x["pp"] >= 0.3], key=lambda x: -x["pp"])[:3]
        baja = sorted([x for x in L if x["pp"] <= -0.3], key=lambda x: x["pp"])[:3]
        por_tipo.append({"tipo": tp, "pn": round(t["pn"]), "n": t["n"], "sube": sube, "baja": baja,
                         "rot": round(sum(abs(x["pp"]) for x in L) / 2, 1), "cats": L[:8]})
    activos = [{"n": z["n"], "k": z["k"], "t": z["t"], "a": round(z["a"]), "b": round(z["b"]), "d": round(z["b"] - z["a"]),
                "suben": z["suben"], "bajan": z["bajan"], "entran": z["entran"], "salen": z["salen"]} for z in act.values()]
    for x in activos:   # letras que vencieron en la semana o antes: "vendidas" por vencimiento, no por decisión del fondo
        v = vencimiento(x["t"])
        x["vencio"] = v.isoformat() if v and v <= d(semana) else None   # venció entre una cartera y otra
    invers = [x for x in activos if x["k"] not in LIQUIDEZ]   # plazos fijos y cuentas no son "activos comprados": van en la parte de liquidez
    compras = sorted([x for x in invers if x["d"] > 0], key=lambda x: -x["d"])[:12]
    ventas = sorted([x for x in invers if x["d"] < 0], key=lambda x: x["d"])[:12]
    grandes = [f for f in fon if f["pn"] >= 0.002 * cub]
    rotadores = sorted(grandes, key=lambda f: -f["rot"] * min(f["pn"], 0.05 * cub))[:8]

    # flujos y patrimonio de la semana (historia.json, un punto por día de datos)
    fin = fondos_doc["fecha"]
    ini = (d(fin) - timedelta(days=7)).isoformat()
    P = [p for p in historia if ini < p["fecha"] <= fin]
    flujos = {"desde": P[0]["fecha"] if P else ini, "hasta": fin, "dias": len(P), "neto": round(sum(p.get("flujo") or 0 for p in P)),
              "entradas": round(sum(p.get("entradas") or 0 for p in P)), "salidas": round(sum(p.get("salidas") or 0 for p in P)), "por_tipo": []}
    if P:
        pt = {}
        for p in P:
            for k, v in (p.get("por_tipo") or {}).items():
                z = pt.setdefault(k, {"flujo": 0, "pn": 0, "pn_ini": None})
                z["flujo"] += v.get("flujo") or 0
                z["pn"] = v.get("pn") or z["pn"]
                if z["pn_ini"] is None:
                    z["pn_ini"] = v.get("pn_ant") or v.get("pn")
        flujos["por_tipo"] = sorted([{"tipo": k, "flujo": round(z["flujo"]), "pn": round(z["pn"]),
                                      "var": round((z["pn"] / z["pn_ini"] - 1) * 100, 2) if z["pn_ini"] else None}
                                     for k, z in pt.items()], key=lambda x: -x["pn"])
        flujos["pn_fin"] = round(P[-1]["total"])
        flujos["pn_ini"] = round(P[0].get("total_ant") or P[0]["total"])
        flujos["var"] = round((flujos["pn_fin"] / flujos["pn_ini"] - 1) * 100, 2) if flujos["pn_ini"] else None

    doc = {"fecha": fin, "cartera_al": semana, "cartera_vs": base_fecha, "semana": semana, "base": base_fecha,
           "carteras_desde": base_fecha, "carteras_hasta": semana, "publicadas": round(total_pub / total_ind * 100, 1) if total_ind else None,
           "generado": datetime.now(TZ).isoformat(timespec="minutes"), "fondos": n, "cubierto": round(cub),
           "total": round(total_ind), "cobertura": round(cub / total_ind * 100, 1) if total_ind else None,
           "categorias": categorias, "por_tipo": por_tipo, "compras": compras, "ventas": ventas, "rotadores": rotadores, "flujos": flujos}
    doc["atraso"] = (d(fin) - d(semana)).days   # días entre la última cartera publicada y el último dato de flujos
    doc["tendencia"] = tendencia()
    doc["titular"], doc["titular_carteras"], doc["resumen"] = textos(doc)
    return doc


# ---------------------------------------------------------------- textos
def plata(v, signo=False):
    s = "+" if signo and v > 0 else "−" if v < 0 else ""
    a = abs(v)
    if a >= 1e12:
        t = f"$ {a / 1e12:.2f} billones".replace(".", ",", 1)
    elif a >= 1e9:
        t = f"$ {a / 1e9:,.0f} mil M".replace(",", ".")
    else:
        t = f"$ {a / 1e6:,.0f} M".replace(",", ".")
    return s + t


def pp(v):
    dec = 2 if abs(v) < 0.1 else 1   # los cambios chicos con dos decimales, para que no queden en "0,0"
    return (("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.{dec}f}".replace(".", ",") + " pp")


def textos(D):
    # el titular mira los activos de inversión; la liquidez (plazos fijos, cuentas, cauciones) va aparte porque la mueven los money market
    C = [x for x in D["categorias"] if abs(x["pp"]) >= 0.05 and x["k"] not in LIQUIDEZ]
    sube = sorted([x for x in C if x["pp"] > 0], key=lambda x: -x["pp"])[:2]
    baja = sorted([x for x in C if x["pp"] < 0], key=lambda x: x["pp"])[:2]
    LQ = [x for x in D["categorias"] if x["k"] in LIQUIDEZ]
    liq_pp = sum(x["pp"] for x in LQ)
    y = lambda L: " y ".join(corto(x["k"]) for x in L)
    if sube and baja:
        tit_cart = f"Los FCI rotaron de {y(baja)} hacia {y(sube)}"
    elif sube:
        tit_cart = f"Los FCI sumaron {y(sube)}"
    elif baja:
        tit_cart = f"Los FCI desarmaron {y(baja)}"
    else:
        tit_cart = "Sin grandes cambios en las carteras de los FCI"
    # el titular del informe son los flujos de la semana (el dato más nuevo); la rotación lleva el suyo, con su fecha
    F = D["flujos"]
    if F.get("dias"):
        titular = (f"Los FCI sumaron {plata(F['neto'])} en suscripciones netas" if F["neto"] >= 0
                   else f"Los FCI tuvieron rescates netos por {plata(abs(F['neto']))}") + " en la semana"
    else:
        titular = tit_cart
    R = []
    if F.get("dias"):
        tipos = [t for t in F.get("por_tipo") or [] if abs(t["flujo"]) >= 0.05 * max(1, abs(F["neto"]))]
        ent = sorted([t for t in tipos if t["flujo"] > 0], key=lambda t: -t["flujo"])[:2]
        sal = sorted([t for t in tipos if t["flujo"] < 0], key=lambda t: t["flujo"])[:2]
        txt = (f"En la semana del {fd(F['desde'])} al {fd(F['hasta'])} la industria tuvo {('suscripciones netas' if F['neto'] >= 0 else 'rescates netos')} por {plata(abs(F['neto']))}"
               + (f" y el patrimonio {'subió' if (F.get('var') or 0) >= 0 else 'bajó'} " + f"{abs(F['var']):.2f}".replace(".", ",") + f"%, hasta {plata(F['pn_fin'])}" if F.get("var") is not None else "") + ".")
        if ent or sal:
            frase = "; ".join(([f"entraron {', '.join(f'{plata(t['flujo'])} a {t['tipo'].lower()}' for t in ent)}"] if ent else [])
                              + ([f"salieron {', '.join(f'{plata(abs(t['flujo']))} de {t['tipo'].lower()}' for t in sal)}"] if sal else []))
            txt += " " + frase[0].upper() + frase[1:] + "."
        R.append(txt)
    if sube or baja:
        partes = [f"{corto(x['k'])} {pp(x['pp'])} ({plata(x['d'], True)})" for x in sube + baja]
        R.append(f"Carteras: las últimas publicadas en la CNV son al {fd(D['cartera_al'])} ({D.get('atraso', 0)} días antes del último dato de flujos). "
                 f"Contra las del {fd(D['cartera_vs'])}, sin contar la liquidez, los cambios más grandes en la cartera de la industria fueron: " + ", ".join(partes) + ".")
    mov = sorted(LQ, key=lambda x: x["pp"])
    if mov and (abs(mov[0]["pp"]) >= 0.2 or abs(mov[-1]["pp"]) >= 0.2):
        R.append(f"En liquidez, el peso total {('subió' if liq_pp > 0.05 else 'bajó' if liq_pp < -0.05 else 'quedó estable')}"
                 + (f" ({pp(liq_pp)})" if abs(liq_pp) > 0.05 else "") + ": "
                 + ", ".join(f"{x['k'].lower()} {pp(x['pp'])}" for x in sorted(LQ, key=lambda x: x["pp"]) if abs(x["pp"]) >= 0.05) + ".")
    if D["compras"]:
        top = D["compras"][0]
        R.append(f"El activo más comprado fue {top['t'] or top['n']} ({corto(top['k'])}), con {plata(top['d'], True)} entre {top['suben']} fondos.")
    if D["ventas"]:
        top = next((x for x in D["ventas"] if not x.get("vencio")), None)
        venc = [x for x in D["ventas"][:8] if x.get("vencio")]
        if top:
            R.append(f"El más vendido fue {top['t'] or top['n']} ({corto(top['k'])}): {plata(top['d'], True)} entre {top['bajan']} fondos"
                     + (f"; además salieron de las carteras {', '.join(x['t'] for x in venc)} por vencimiento" if venc else "") + ".")
    T = D.get("tendencia") or []
    if len(T) >= 3:
        a0, a1 = T[0]["pesos"], T[-1]["pesos"]
        cambios = sorted(((k, a1.get(k, 0) - a0.get(k, 0)) for k in set(a0) | set(a1) if k not in LIQUIDEZ), key=lambda kv: -abs(kv[1]))
        cambios = [(k, v) for k, v in cambios if abs(v) >= 0.3][:3]
        if cambios:
            R.append(f"En las últimas {len(T)} carteras semanales ({fd(T[0]['semana'])} a {fd(T[-1]['semana'])}): "
                     + ", ".join(f"{corto(k)} pasó de " + f"{a0.get(k, 0):.1f}".replace(".", ",") + "% a " + f"{a1.get(k, 0):.1f}".replace(".", ",") + "%"
                                 for k, v in cambios) + " de la cartera de la industria.")
    return titular, tit_cart, R


# ---------------------------------------------------------------- salida
def indice_actualizar(fecha, publicar):
    ruta = os.path.join(DATA, "informe", "indice.json")
    idx = leer(ruta, {"informes": []})
    L = [x for x in idx["informes"] if x["fecha"] != fecha]
    previo = next((x for x in idx["informes"] if x["fecha"] == fecha), None)
    estado = "publicado" if publicar or (previo and previo["estado"] == "publicado") else "borrador"
    L.append({"fecha": fecha, "estado": estado})
    L.sort(key=lambda x: x["fecha"], reverse=True)
    escribir(ruta, {"actualizado": datetime.now(TZ).isoformat(timespec="minutes"), "informes": L})
    return estado


def main():
    publicar = "--publicar" in sys.argv or os.environ.get("PUBLICAR_AUTO") == "1"
    try:
        doc = calcular()
    except SystemExit as e:   # todavía no hay datos para armarlo: se avisa y la corrida termina bien
        print(f"Informe: no se genera esta semana. {e}")
        return
    doc["estado"] = indice_actualizar(doc["fecha"], publicar)
    escribir(os.path.join(DATA, "informe", f"{doc['fecha']}.json"), doc)
    try:
        import informe_archivos
        informe_archivos.pdf(doc, os.path.join(SALIDA, f"{doc['fecha']}.pdf"))
        informe_archivos.placa(doc, os.path.join(SALIDA, f"{doc['fecha']}.jpg"))
    except ImportError as e:
        print(f"Sin PDF/placa: {e}")
    print(f"Informe {doc['fecha']} ({doc['estado']}): {doc['titular']}")
    for r in doc["resumen"]:
        print("  " + r)


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    main()
