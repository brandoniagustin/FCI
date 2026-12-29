"""PDF (A4, 2 páginas) y placa para redes (1080x1350) del informe semanal de FCI. Los llama scripts/informe.py."""
import os

from informe import CORTOS, LIQUIDEZ, URL, corto, fd, fecha_larga, plata, pp

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FUENTES = os.path.join(RAIZ, "assets", "fuentes")
CATC = {"Plazo fijo": "#5b9cf0", "Cuentas a la vista": "#3cc4c9", "Cauciones": "#4fb38a", "Cheques y pagarés": "#8fb339",
        "Fideicomisos financieros": "#a0785a", "Otros FCI": "#6b7a8c", "CEDEARs": "#ee7fac", "Obligaciones negociables": "#e08a3c",
        "Bonos del Tesoro de EE.UU.": "#9887ef", "Deuda del exterior": "#6a4ce2", "Provinciales y municipales": "#c97fb3", "BOPREAL": "#f2a600",
        "Duales": "#d6a84b", "Tasa fija (Lecap/Boncap)": "#257de0", "CER": "#2fbf71", "Dólar linked": "#f47230", "TAMAR": "#b07cf0",
        "Soberanos en dólares": "#00b894", "Futuros y opciones": "#ec4647", "Otros títulos públicos": "#878787", "Acciones y otros": "#e24d8b",
        "Resto y otros": "#3a4656"}


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def periodo(D):
    return f"del {fecha_larga(D['flujos']['desde'])} al {fecha_larga(D['flujos']['hasta'])}"


def carteras_txt(D):
    return f"Carteras al {fd(D['cartera_al'])} vs. {fd(D['cartera_vs'])}"


def activo_nombre(x, largo=34):
    n = x["t"] or x["n"]
    return n if len(n) <= largo else n[:largo - 1] + "…"


# ====================================================================== PDF
def pdf(D, ruta):
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    for n in ["Regular", "Medium", "SemiBold", "Bold", "Black"]:
        pdfmetrics.registerFont(TTFont(f"Fira-{n}", os.path.join(FUENTES, f"FiraSans-{n}.ttf")))
    pdfmetrics.registerFont(TTFont("Serif-It", os.path.join(FUENTES, "LiberationSerif-Italic.ttf")))
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    W, H = A4
    M = 40
    TXT, MUT, LINE, ROW, ACC, CEL = HexColor("#1b2129"), HexColor("#5d6878"), HexColor("#d9dee5"), HexColor("#eef1f5"), HexColor("#b7861b"), HexColor("#4a86c0")
    UP, DN = HexColor("#15803d"), HexColor("#c62f3a")
    c = canvas.Canvas(ruta, pagesize=A4)
    c.setTitle(f"Informe semanal de FCI · {fd(D['fecha'])}")
    c.setAuthor("Mercado Contado · @brandoniagustin")

    def txt(x, y, s, f="Fira-Regular", t=9, col=TXT, al="l"):
        c.setFont(f, t)
        c.setFillColor(col)
        (c.drawString if al == "l" else c.drawRightString if al == "r" else c.drawCentredString)(x, y, s)

    def envolver(s, f, t, ancho):
        out, linea = [], ""
        for w in s.split():
            prueba = (linea + " " + w).strip()
            if pdfmetrics.stringWidth(prueba, f, t) <= ancho:
                linea = prueba
            else:
                out.append(linea)
                linea = w
        return out + ([linea] if linea else [])

    def parrafo(x, y, s, f="Fira-Regular", t=9.5, col=TXT, ancho=None, inter=1.4):
        for linea in envolver(s, f, t, ancho or W - 2 * M):
            txt(x, y, linea, f, t, col)
            y -= t * inter
        return y

    def titulo_sec(y, s, sub=None):
        txt(M, y, s.upper(), "Fira-Bold", 9.5, ACC)
        baja = 0
        if sub:
            libre = W - 2 * M - pdfmetrics.stringWidth(s.upper(), "Fira-Bold", 9.5) - 14
            if pdfmetrics.stringWidth(sub, "Fira-Regular", 7.5) <= libre:
                txt(W - M, y, sub, "Fira-Regular", 7.5, MUT, "r")
            else:   # no entra al lado del título: va en su propio renglón, debajo
                baja = 11
                txt(M, y - baja, sub, "Fira-Regular", 7.5, MUT)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        c.line(M, y - 5 - baja, W - M, y - 5 - baja)
        return y - 18 - baja

    borrador = D.get("estado") != "publicado"

    def marca_borrador():
        # marca de agua cruzada mientras el informe no está publicado (para compartirlo para revisión)
        if not borrador:
            return
        c.saveState()
        c.setFillColor(HexColor("#c62f3a"))
        c.setFillAlpha(0.13)
        c.translate(W / 2, H / 2)
        c.rotate(52)
        c.setFont("Fira-Black", 110)
        c.drawCentredString(0, -38, "BORRADOR")
        c.restoreState()

    def cabecera(pag):
        c.setFillColor(HexColor("#0d1117"))
        c.rect(0, H - 92, W, 92, stroke=0, fill=1)
        txt(M, H - 34, "Mercado Argy", "Serif-It", 12, HexColor("#74acdf"))
        txt(M, H - 58, "MERCADO CONTADO", "Fira-Black", 22, white)
        c.setFillColor(HexColor("#74acdf")); c.rect(M, H - 70, 26, 3, stroke=0, fill=1)
        c.setFillColor(white); c.rect(M + 28, H - 70, 26, 3, stroke=0, fill=1)
        c.setFillColor(HexColor("#74acdf")); c.rect(M + 56, H - 70, 26, 3, stroke=0, fill=1)
        txt(W - M, H - 38, "INFORME SEMANAL DE FCI", "Fira-Bold", 12, HexColor("#d6a84b"), "r")
        txt(W - M, H - 55, f"Semana {periodo(D)}", "Fira-Medium", 10, white, "r")
        txt(W - M, H - 70, f"Rotación: {carteras_txt(D).lower()} · datos de la CNV y la CAFCI", "Fira-Regular", 8, HexColor("#8b97a6"), "r")
        # pie
        c.setStrokeColor(LINE); c.line(M, 40, W - M, 40)
        txt(M, 27, "Información de carácter informativo; no constituye una recomendación de inversión. Autor: @brandoniagustin", "Fira-Regular", 7, MUT)
        txt(W - M, 27, f"mercadocontado.com.ar/FCI · página {pag} de 2", "Fira-Medium", 7, MUT, "r")

    # ------------------------------------------------ página 1
    cabecera(1)
    y = H - 128
    for linea in envolver(D["titular"], "Fira-Black", 20, W - 2 * M):
        txt(M, y, linea, "Fira-Black", 20)
        y -= 25
    y -= 4
    F = D["flujos"]
    # KPIs
    kp = [("Patrimonio de la industria", plata(F.get("pn_fin") or D["total"]), (f"{'+' if (F.get('var') or 0) >= 0 else '−'}{abs(F.get('var') or 0):.2f}% en la semana".replace(".", ",")) if F.get("var") is not None else ""),
          ("Suscripciones netas", plata(F["neto"], True), f"{F['dias']} días hábiles con datos"),
          ("Fondos comparados", f"{D['fondos']}", f"{str(D['cobertura']).replace('.', ',')}% del patrimonio · {fd(D['cartera_al'])} vs. {fd(D['cartera_vs'])}")]
    bw = (W - 2 * M - 20) / 3
    for i, (a, b, s) in enumerate(kp):
        x = M + i * (bw + 10)
        c.setFillColor(ROW); c.roundRect(x, y - 52, bw, 52, 6, stroke=0, fill=1)
        txt(x + 10, y - 15, a.upper(), "Fira-Medium", 7, MUT)
        col = UP if (i == 1 and F["neto"] >= 0) else DN if i == 1 else TXT
        txt(x + 10, y - 33, b, "Fira-Bold", 14, col)
        txt(x + 10, y - 45, s, "Fira-Regular", 7.5, MUT)
    y -= 72
    y = titulo_sec(y, "Lo más importante")
    for r in D["resumen"]:
        c.setFillColor(ACC); c.circle(M + 3, y + 3, 1.8, stroke=0, fill=1)
        y = parrafo(M + 12, y, r, ancho=W - 2 * M - 12) - 4
    y -= 6
    # gráfico: cambio de peso por tipo de activo (sin liquidez)
    y = titulo_sec(y, "Rotación de carteras por tipo de activo", f"{carteras_txt(D).lower()} (últimas publicadas en la CNV) · cambio de peso en la cartera consolidada, en pp")
    if D.get("titular_carteras"):
        txt(M, y, D["titular_carteras"], "Fira-Bold", 11)
        y -= 18
    C = sorted([x for x in D["categorias"] if x["k"] not in LIQUIDEZ and abs(x["pp"]) >= 0.01], key=lambda x: -x["pp"])
    if len(C) > 14:
        C = C[:7] + C[-7:]
    mx = max([abs(x["pp"]) for x in C] + [0.1])
    xl, xc, xr = M + 150, M + 150 + (W - 2 * M - 270) / 2, W - M - 120
    semi = (xr - xl) / 2
    c.setStrokeColor(LINE); c.line(xc, y + 6, xc, y - len(C) * 15 + 4)
    txt(W - M - 58, y + 8, "peso hoy", "Fira-Medium", 7, MUT, "r")
    txt(W - M, y + 8, "en pesos", "Fira-Medium", 7, MUT, "r")
    for x_ in C:
        w_ = abs(x_["pp"]) / mx * semi
        c.setFillColor(HexColor(CATC.get(x_["k"], "#878787")))
        c.rect(xc if x_["pp"] >= 0 else xc - w_, y - 3, max(w_, 0.8), 9, stroke=0, fill=1)
        txt(M, y - 1, x_["k"], "Fira-Regular", 8.5)
        lab = pp(x_["pp"])
        if x_["pp"] >= 0:
            txt(xc + w_ + 4, y - 1, lab, "Fira-SemiBold", 7.5, UP)
        else:
            txt(xc - w_ - 4, y - 1, lab, "Fira-SemiBold", 7.5, DN, "r")
        txt(W - M - 58, y - 1, f"{x_['b']:.1f}%".replace(".", ","), "Fira-Regular", 8, MUT, "r")
        txt(W - M, y - 1, plata(x_["d"], True), "Fira-Regular", 8, UP if x_["d"] >= 0 else DN, "r")
        y -= 15
    y -= 10
    LQ = [x for x in D["categorias"] if x["k"] in LIQUIDEZ]
    if LQ:
        y = titulo_sec(y, "Liquidez", "plazos fijos, cuentas a la vista y cauciones · peso hoy y cambio en la semana")
        cx = M
        for x_ in sorted(LQ, key=lambda z: -z["b"]):
            txt(cx, y, x_["k"], "Fira-Medium", 8.5)
            txt(cx, y - 13, f"{x_['b']:.1f}%".replace(".", ","), "Fira-Bold", 12)
            txt(cx + 46, y - 13, f"{pp(x_['pp'])} · {plata(x_['d'], True)}", "Fira-Regular", 8, UP if x_["pp"] >= 0 else DN)
            cx += (W - 2 * M) / 3
        y -= 30
    # ------------------------------------------------ página 2
    marca_borrador()
    c.showPage()
    cabecera(2)
    y = H - 124

    def tabla_act(x0, y, titulo, L, signo):
        txt(x0, y, titulo.upper(), "Fira-Bold", 9.5, ACC)
        c.setStrokeColor(LINE); c.line(x0, y - 5, x0 + 250, y - 5)
        y -= 18
        txt(x0, y, "Activo", "Fira-Medium", 7, MUT)
        txt(x0 + 196, y, "Monto", "Fira-Medium", 7, MUT, "r")
        txt(x0 + 250, y, "Fondos", "Fira-Medium", 7, MUT, "r")
        y -= 12
        for a in L[:10]:
            c.setFillColor(HexColor(CATC.get(a["k"], "#878787"))); c.rect(x0, y - 1, 3, 9, stroke=0, fill=1)
            txt(x0 + 7, y, activo_nombre(a, 26), "Fira-SemiBold", 8.3)
            txt(x0 + 7, y - 9, corto(a["k"]) + (f" · venció el {fd(a['vencio'])}" if a.get("vencio") else ""), "Fira-Regular", 6.8, MUT)
            txt(x0 + 196, y, plata(a["d"], True), "Fira-SemiBold", 8.3, UP if signo > 0 else DN, "r")
            nf = a["suben"] if signo > 0 else a["bajan"]
            nn = a["entran"] if signo > 0 else a["salen"]
            txt(x0 + 250, y, f"{nf}", "Fira-Regular", 8.3, TXT, "r")
            txt(x0 + 250, y - 9, (f"{nn} {'lo suman' if signo > 0 else 'lo sacan'}" if nn else ""), "Fira-Regular", 6.5, MUT, "r")
            y -= 22
        return y

    txt(M, y + 14, f"{carteras_txt(D)} (las últimas publicadas en la CNV)", "Fira-Medium", 8, MUT)
    y1 = tabla_act(M, y, "Activos más comprados", D["compras"], 1)
    y2 = tabla_act(W / 2 + 7, y, "Activos más vendidos", D["ventas"], -1)
    y = min(y1, y2) - 8
    y = titulo_sec(y, "Qué hizo cada tipo de fondo", "principales cambios de peso dentro de cada tipo, en puntos porcentuales")
    for t in D["por_tipo"][:7]:
        txt(M, y, t["tipo"], "Fira-SemiBold", 9)
        txt(M, y - 10, f"{plata(t['pn'])} · {t['n']} fondos", "Fira-Regular", 7, MUT)
        partes = [(corto(x["k"]), x["pp"]) for x in t["sube"]] + [(corto(x["k"]), x["pp"]) for x in t["baja"]]
        cx = M + 130
        if not partes:
            txt(cx, y, "sin cambios relevantes", "Fira-Regular", 8, MUT)
        for k, v in partes:
            s = f"{k} {pp(v)}"
            wv = pdfmetrics.stringWidth(s, "Fira-Medium", 8) + 12
            if cx + wv > W - M:
                break
            c.setFillColor(HexColor("#e3f3e8") if v > 0 else HexColor("#fbe5e7"))
            c.roundRect(cx, y - 3, wv, 12, 5, stroke=0, fill=1)
            txt(cx + 6, y, s, "Fira-Medium", 8, UP if v > 0 else DN)
            cx += wv + 5
        y -= 22
    y -= 4
    y = titulo_sec(y, "Fondos grandes que más movieron su cartera", "rotación = la mitad de la suma de los cambios de peso")
    for f in D["rotadores"][:5]:
        txt(M, y, f["fondo"][:44], "Fira-SemiBold", 8.5)
        txt(M, y - 9, f"{f['gerente'][:46]} · {f['tipo']} · {plata(f['pn'])}", "Fira-Regular", 6.8, MUT)
        txt(M + 300, y, f"{str(f['rot']).replace('.', ',')}%", "Fira-Bold", 9, TXT, "r")
        mov = ", ".join(f"{corto(k)} {pp(v)}" for k, v in f["sube"] + f["baja"])
        for i, linea in enumerate(envolver(mov, "Fira-Regular", 7.5, W - M - (M + 312))[:2]):
            txt(M + 312, y - i * 9, linea, "Fira-Regular", 7.5, MUT)
        y -= 23
    y -= 4
    y = titulo_sec(y, "Cómo se calcula")
    nota = (f"Rotación: la composición de cartera de cada fondo se publica en la CNV (y después en la CAFCI) con unas semanas de atraso. Se toman los fondos con la última "
            f"cartera publicada (al {fd(D['cartera_al'])}) y se la compara con la anterior del mismo fondo (en general, al {fd(D['cartera_vs'])}). "
            "El cambio de peso de cada activo se pasa a pesos con el patrimonio actual del fondo, así se mide lo que compraron y vendieron sin mezclarlo "
            f"con suscripciones, rescates ni variaciones de precio. Entran {D['fondos']} fondos que suman el {str(D['cobertura']).replace('.', ',')}% del "
            "patrimonio de la industria. Las carteras detallan los activos principales de cada fondo; el resto figura agrupado y no se cuenta. Las letras "
            f"que vencieron entre una cartera y otra salen sin que el fondo las venda. Flujos y patrimonio: semana {periodo(D)}, con la planilla diaria de la CAFCI.")
    y = parrafo(M, y, nota, t=7.6, col=MUT)
    if not borrador:   # el link directo al informe, solo cuando ya está publicado
        txt(M, max(y - 6, 50), f"Informe completo e interactivo: {URL.replace('https://', '')}?s={D['fecha']}", "Fira-SemiBold", 8, CEL)
    marca_borrador()
    c.save()


# ====================================================================== placa
def placa(D, ruta):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    W, H = 1080, 1350
    BG1, BG2 = (11, 15, 20), (21, 27, 35)
    GOLD, CEL, WHITE, MUT, UP, DN, CARD, LINE = (214, 168, 75), (116, 172, 223), (236, 240, 245), (139, 151, 166), (52, 199, 89), (239, 83, 80), (19, 25, 33), (40, 49, 61)
    f = lambda n, t: ImageFont.truetype(os.path.join(FUENTES, n), t)
    im = Image.new("RGB", (W, H), BG1)
    d = ImageDraw.Draw(im)
    for yy in range(H):
        t = yy / H
        d.line([(0, yy), (W, yy)], fill=tuple(int(BG1[i] + (BG2[i] - BG1[i]) * t) for i in range(3)))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([-W * 0.3, -H * 0.3, W * 1.3, H * 0.3], fill=(116, 172, 223, 38))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    im.paste(glow, (0, 0), glow)
    d = ImageDraw.Draw(im)

    def centro(y, s, fnt, col):
        d.text(((W - d.textlength(s, font=fnt)) / 2, y), s, font=fnt, fill=col)

    def envolver(s, fnt, ancho):
        out, linea = [], ""
        for w in s.split():
            p = (linea + " " + w).strip()
            if d.textlength(p, font=fnt) <= ancho:
                linea = p
            else:
                out.append(linea)
                linea = w
        return out + ([linea] if linea else [])

    centro(54, "Mercado Argy", f("LiberationSerif-Italic.ttf", 34), CEL)
    centro(94, "MERCADO CONTADO", f("FiraSans-Black.ttf", 66), WHITE)
    cx, a = W / 2, 150
    s3 = a / 3
    for i, col in enumerate([CEL, WHITE, CEL]):
        d.rounded_rectangle([cx - a / 2 + i * s3 + 2, 178, cx - a / 2 + (i + 1) * s3 - 2, 185], 3, fill=col)
    centro(214, "INFORME SEMANAL DE FCI", f("FiraSans-Bold.ttf", 36), GOLD)
    centro(262, f"{carteras_txt(D)} · flujos del {fd(D['flujos']['desde'])} al {fd(D['flujos']['hasta'])}", f("FiraSans-Medium.ttf", 27), MUT)
    y = 322
    ft = f("FiraSans-Black.ttf", 54)
    for linea in envolver(D["titular"].replace("$ ", "$"), ft, W - 140)[:3]:
        centro(y, linea, ft, WHITE)
        y += 64
    y += 18
    # barras de rotación (sin liquidez)
    C = sorted([x for x in D["categorias"] if x["k"] not in LIQUIDEZ and abs(x["pp"]) >= 0.01], key=lambda x: -x["pp"])
    C = (C[:4] + C[-3:]) if len(C) > 7 else C
    caja = [70, y, W - 70, y + 70 + len(C) * 58]
    d.rounded_rectangle(caja, 28, fill=CARD, outline=LINE, width=2)
    d.text((100, y + 24), f"Rotación de carteras: cambio de peso ({fd(D['cartera_vs'])} → {fd(D['cartera_al'])})", font=f("FiraSans-SemiBold.ttf", 25), fill=MUT)
    mx = max([abs(x["pp"]) for x in C] + [0.1])
    xc, semi = 640, 230
    yy = y + 78
    d.line([(xc, yy - 6), (xc, yy + len(C) * 58 - 16)], fill=LINE, width=2)
    for x_ in C:
        w_ = abs(x_["pp"]) / mx * semi
        col = hexrgb(CATC.get(x_["k"], "#878787"))
        nom = corto(x_["k"])
        d.text((100, yy + 2), nom, font=f("FiraSans-Medium.ttf", 28), fill=WHITE)
        if x_["pp"] >= 0:
            d.rounded_rectangle([xc, yy + 6, xc + max(w_, 4), yy + 30], 6, fill=col)
            d.text((xc + w_ + 12, yy + 2), pp(x_["pp"]), font=f("FiraSans-Bold.ttf", 27), fill=UP)
        else:
            d.rounded_rectangle([xc - max(w_, 4), yy + 6, xc, yy + 30], 6, fill=col)
            lab = pp(x_["pp"])
            fnt = f("FiraSans-Bold.ttf", 27)
            d.text((xc - w_ - 12 - d.textlength(lab, font=fnt), yy + 2), lab, font=fnt, fill=DN)
        yy += 58
    y = caja[3] + 26
    # más comprado / más vendido
    compra = D["compras"][0] if D["compras"] else None
    venta = next((x for x in D["ventas"] if not x.get("vencio") and x["t"]), None) or next((x for x in D["ventas"] if not x.get("vencio")), None)   # mejor un título con ticker
    gw = (W - 140 - 24) / 2
    for i, (lab, a_, col) in enumerate([("Más comprado", compra, UP), ("Más vendido", venta, DN)]):
        if not a_:
            continue
        x0 = 70 + i * (gw + 24)
        d.rounded_rectangle([x0, y, x0 + gw, y + 150], 24, fill=CARD, outline=LINE, width=2)
        d.text((x0 + 28, y + 20), lab.upper(), font=f("FiraSans-SemiBold.ttf", 22), fill=MUT)
        nom = activo_nombre(a_, 18)
        d.text((x0 + 28, y + 50), nom, font=f("FiraSans-Black.ttf", 40), fill=WHITE)
        d.text((x0 + 28, y + 102), f"{plata(a_['d'], True)} · {corto(a_['k'])}", font=f("FiraSans-Medium.ttf", 24), fill=col)
    y += 178
    F = D["flujos"]
    if F.get("dias"):
        s = (f"Suscripciones netas de la semana: {plata(F['neto'], True)}" if F["neto"] >= 0 else f"Rescates netos de la semana: {plata(-F['neto'])}")
        centro(y, s, f("FiraSans-SemiBold.ttf", 28), UP if F["neto"] >= 0 else DN)
    centro(H - 92, "Informe completo en mercadocontado.com.ar/FCI", f("FiraSans-Bold.ttf", 30), CEL)
    centro(H - 50, "Datos de la CNV y la CAFCI · No es recomendación de inversión · @brandoniagustin", f("FiraSans-Regular.ttf", 22), MUT)
    if D.get("estado") != "publicado":   # marca de agua cruzada mientras es borrador
        capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dc = ImageDraw.Draw(capa)
        fb = f("FiraSans-Black.ttf", 210)
        tw = dc.textlength("BORRADOR", font=fb)
        dc.text(((W - tw) / 2, (H - 210) / 2 - 20), "BORRADOR", font=fb, fill=(239, 83, 80, 60))
        capa = capa.rotate(52, resample=Image.BICUBIC, center=(W / 2, H / 2))
        im = Image.alpha_composite(im.convert("RGBA"), capa).convert("RGB")
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    im.save(ruta, "JPEG", quality=90)
