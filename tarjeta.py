"""GIF cuadrado (1080x1080) que acompaña a cada noticia de @AZ_Inversion.

El titular ya va en el texto del mensaje, así que el GIF lleva la cifra de la noticia,
qué es esa cifra y qué supone para el lector. Las cifras solo se aceptan si salen en el
texto ya redactado. Si algo no cuadra se usa una versión más simple, nunca datos dudosos.
"""
import io
import os
import re
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "marca")
S = 2                                    # se dibuja al doble y se reduce, para bordes limpios
L, ANCHO = 64, 952
TINTA, ROJO, ROSA, ORO, BLANCO = "#1D1719", "#9A1F2E", "#F8D5D8", "#F0BE50", "#FFFFFF"
# fondo, texto, cifra, secundario, bloque de abajo
TEMAS = {
    "tinta": (TINTA, BLANCO, ORO, "#E5D8DA", ROJO),
    "rosa": (ROSA, TINTA, ROJO, "#5A3A40", TINTA),
    "rojo": (ROJO, BLANCO, ORO, "#FBE6E8", TINTA),
    "oro": (ORO, TINTA, ROJO, "#3F3216", TINTA),
}
CATEGORIAS = {
    "macro": ("Macro", "tinta"), "bancos_centrales": ("Bancos centrales", "rojo"),
    "geopolitica": ("Geopolítica", "tinta"), "materias_primas": ("Materias primas", "oro"),
    "empresas": ("Empresas", "rosa"), "cripto": ("Cripto", "oro"), "mercados": ("Mercados", "rojo"),
}
MESES = "ene feb mar abr may jun jul ago sep oct nov dic".split()
ETIQUETAS = ("Qué supone para ti", "Por qué importa")
BAJA = re.compile(r"\b(ca[eyií]|baj|pierd|perd|desplom|ced[eií]|retroce|recort|reduc|resta|hund|menos|descen|negativ|contra[eí]|contracc|dej[aó]|modera|enfr[ií])", re.I)
SUBE = re.compile(r"\b(sub[eií]|gan[aó]|dispar|aument|crec|avanz|alza|rebot|sum[aó]|más|mejor|elev|escal|repunt|acelera)", re.I)
CONSEJO = re.compile(r"\b(compra(?:r|d)?|vende(?:r|d)?|aprovecha|conviene|deber[ií]as?|invierte|oportunidad|recomend\w*)\b", re.I)
NO_TEXTO = re.compile("[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF☀-➿⬀-⯿️\u200d]")


# ------------------------------------------------------------ comprobaciones

def numeros(t):
    """Cifras de un texto, comparables aunque cambie la coma por el punto."""
    return {n.replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)*", t or "")}


def limpia(t, tope):
    t = NO_TEXTO.sub("", str(t or "")).replace("**", "").replace("—", ",").replace("–", "-")
    t = re.sub(r"(\d{1,2}):(\d{2})", r"\1.\2", t)
    t = re.sub(r"\s*:\s*", ", ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,")
    return t if len(t) <= tope else ""


def prepara(datos, texto, log=lambda *a: None):
    """Deja solo lo que se puede poner en la imagen. texto es el mensaje ya redactado."""
    d = datos if isinstance(datos, dict) else {}
    titular = limpia(texto.split("\n")[0], 200).strip(" .")
    plano = texto.replace("**", "")
    dentro = numeros(plano)

    def cuadra(t):
        return numeros(t) <= dentro

    grande, pie = limpia(d.get("cifra"), 16), limpia(d.get("pie"), 90).rstrip(".")
    if grande and not re.search(r"\d", grande):
        grande = ""
    if grande and not cuadra(grande):
        log(f"  imagen, la cifra {grande} no sale en el texto, no se usa")
        grande = ""
    for marca, palabra in (("€", r"€|\beuros?\b"), ("$", r"\$\s?\d|\d\s?\$|\bd[óo]lar"), ("%", r"%|por ciento"),
                           ("M", r"\bmill[óo]n|\bM[€$]")):
        if marca in grande and not re.search(palabra, plano, re.I if marca != "M" else 0):
            log(f"  imagen, la unidad de {grande} no es la del texto, no se usa")
            grande = ""
    if grande[:1] in "-−+" and grande:
        frases = re.split(r"(?<=[.!?])\s+|\n+", plano)
        cerca = " ".join(f for f in frases if numeros(grande) & numeros(f))
        if not (SUBE if grande[0] == "+" else BAJA).search(cerca):
            log(f"  imagen, el signo de {grande} no se ve en el texto, se quita")
            grande = grande[1:].strip()
        grande = grande.replace("-", "−", 1) if grande.startswith("-") else grande
    if pie and not cuadra(pie):
        pie = ""
    if not (grande and pie):             # una cifra sin explicar no dice nada
        grande, pie = limpia(d.get("frase"), 42).rstrip("."), ""
        if grande and not cuadra(grande):
            grande = ""

    sup = limpia(d.get("supone"), 150)
    if sup and (not cuadra(sup) or CONSEJO.search(sup)):
        log("  imagen, el 'qué supone' trae cifras de fuera o suena a consejo, no se usa")
        sup = ""
    lab = d.get("etiqueta") if d.get("etiqueta") in ETIQUETAS else ETIQUETAS[1]
    if not sup and grande:
        lab, sup = "La noticia", titular
    return {"grande": grande or titular, "pie": pie, "lab": lab, "sup": sup, "titular": titular}


# ------------------------------------------------------------ dibujo

_cache = {}


def fuente(peso, px):
    k = (peso, int(px * S))
    if k not in _cache:
        _cache[k] = ImageFont.truetype(os.path.join(DIR, f"Barlow-{peso}.ttf"), k[1])
    return _cache[k]


def ancho(t, f, track):
    return sum(f.getlength(t[i:i + 2]) - (f.getlength(t[i + 1]) if i + 1 < len(t) else 0) + track * f.size
               for i in range(len(t)))


def escribe(d, x, y, t, f, color, track=0.0):
    """x, y (línea base) en puntos de 1080. Dibuja letra a letra para poder ajustar el espaciado."""
    x, y = x * S, y * S
    for i, c in enumerate(t):
        d.text((x, y), c, font=f, fill=color, anchor="ls")
        x += f.getlength(t[i:i + 2]) - (f.getlength(t[i + 1]) if i + 1 < len(t) else 0) + track * f.size


def parte(t, f, track, maximo):
    """Reparte en líneas y las iguala, para no dejar una palabra suelta."""
    t = re.sub(r" (%|€|\$|M€|M\$|puntos?\b|millones\b)", "\u00a0\\1", t)
    pal = t.split(" ")

    def reparte(w):
        out, cur = [], ""
        for p in pal:
            n = f"{cur} {p}".strip(" ")
            if cur and ancho(n, f, track) > w:
                out.append(cur)
                cur = p
            else:
                cur = n
        return out + [cur]
    lin = reparte(maximo * S)
    lo, hi = maximo * S * 0.4, maximo * S
    while hi - lo > 8:
        m = (lo + hi) / 2
        r = reparte(m)
        if len(r) == len(lin) and all(ancho(x, f, track) <= m for x in r):
            hi = m
        else:
            lo = m
    return reparte(hi)


def encaja(t, peso, tams, track, max_lineas, alto, inter):
    """Mayor tamaño con el que el texto cabe. None si no cabe ni con el menor."""
    for px in tams:
        f = fuente(peso, px)
        lin = parte(t, f, track, ANCHO)
        if len(lin) <= max_lineas and len(lin) * px * inter <= alto and all(ancho(x, f, track) <= ANCHO * S for x in lin):
            return px, f, lin
    return None


class Capas:
    """Piezas sueltas de la tarjeta. Cada una sabe cuándo entra, para poder animarla."""

    def __init__(self, fondo):
        self.fondo = Image.new("RGB", (1080, 1080), fondo)
        self.piezas = []                 # imagen, x, y, inicio, duración, desplazamiento, recorte

    def pinta(self, fn, inicio=None, dur=0.45, sube=60, recorte=None):
        im = Image.new("RGBA", (1080 * S, 1080 * S), (0, 0, 0, 0))
        fn(ImageDraw.Draw(im), im)
        im = im.resize((1080, 1080), Image.LANCZOS)
        caja = im.getbbox()
        if caja:
            self.piezas.append((im.crop(caja), caja[0], caja[1], inicio, dur, sube, recorte))

    def cuadro(self, t):
        """La tarjeta en el segundo t de la entrada. Con t=None, completa."""
        im = self.fondo.copy()
        for pieza, x, y, ini, dur, sube, rec in self.piezas:
            p = 1.0 if t is None or ini is None else min(1.0, max(0.0, (t - ini) / dur))
            if p <= 0:
                continue
            q = 1 - (1 - p) ** 4
            dy = round((1 - q) * sube)
            if rec:                      # sale de detrás de una línea, sin transparencia
                alto = min(pieza.height, rec - (y + dy))
                if alto > 0:
                    trozo = pieza.crop((0, 0, pieza.width, alto))
                    im.paste(trozo, (x, y + dy), trozo)
            else:
                m = pieza.getchannel("A")
                if q < 1:
                    m = m.point(lambda v, k=q: int(v * k)) if sube < 300 else m
                im.paste(pieza, (x, y + dy), m)
        return im


def monta(c, categoria, fecha):
    """Coloca todo y devuelve las capas. Lanza ValueError si algo no cabe."""
    tag, tema = CATEGORIAS.get(categoria, ("Mercados", "tinta"))
    fondo, texto, cifra, sec, bloque = TEMAS[tema]
    grande, pie, lab, sup = c["grande"], c["pie"], c["lab"], c["sup"]
    k = Capas(fondo)

    abajo = None
    if sup:                              # mejor dos líneas; si no cabe, tres
        abajo = (encaja(sup, "ExtraBold", range(48, 43, -2), -0.015, 2, 120, 1.14)
                 or encaja(sup, "ExtraBold", range(48, 39, -2), -0.015, 3, 170, 1.14))
        if not abajo:
            raise ValueError("el texto de abajo no cabe")
    sube_bloque = 58 if abajo and len(abajo[2]) == 3 else 0
    corte = 742 - sube_bloque if abajo else 930

    # etiqueta y fecha
    f = fuente("ExtraBold", 36)
    w = ancho(tag, f, 0) / S

    def etiqueta(d, im):
        d.rectangle([L * S, 60 * S, (L + w + 40) * S, 120 * S], fill=texto)
        escribe(d, L + 20, 102, tag, f, fondo)
    k.pinta(etiqueta, 0.0, 0.35, 30)
    f2 = fuente("Bold", 36)
    fe = f"{fecha.day} {MESES[fecha.month - 1]} {fecha.year}"
    k.pinta(lambda d, im: escribe(d, L + ANCHO - ancho(fe, f2, 0) / S, 102, fe, f2, sec), 0.05, 0.35, 30)

    # cifra y su explicación, centradas en el hueco de arriba
    y0, y1 = 150, corte - 72

    def letras(t, g, y, track, color, ini, paso):
        x, base = L - (g[0] * 0.02 if pie else 0), y
        for i, ch in enumerate(t):
            if ch.strip("\u00a0 "):
                k.pinta(lambda d, im, a=x, b=ch: escribe(d, a, base, b, g[1], color),
                        ini + i * paso, 0.6, round(g[0] * 0.95), round(base + g[0] * 0.17))
            sig = t[i + 1] if i + 1 < len(t) else ""
            x += (g[1].getlength(ch + sig) - (g[1].getlength(sig) if sig else 0) + track * g[1].size) / S

    if pie:
        g = encaja(grande, "Black", range(320, 119, -4), -0.022, 1, 330, 0.95)
        p = encaja(pie, "Bold", range(52, 39, -2), -0.01, 2, 130, 1.14)
        if not (g and p):
            raise ValueError("la cifra o su pie no caben")
        alto_g = g[0] * 0.7                            # altura real de los números
        bl = p[0] * 1.14
        total = alto_g + 66 + bl * len(p[2])
        y = y0 + (y1 - y0 - total) / 2 + alto_g
        letras(g[2][0], g, y, -0.022, cifra, 0.15, 0.06)
        y += 66 + p[0] * 0.75
        for n, x in enumerate(p[2]):
            k.pinta(lambda d, im, a=y, b=x: escribe(d, L, a, b, p[1], texto, -0.01), 0.65 + n * 0.08, 0.45, 40)
            y += bl
    else:
        g = encaja(grande, "Black", range(168, 59, -4), -0.03, 5, y1 - y0 - 10, 1.0)
        if not g:
            raise ValueError("el texto grande no cabe")
        y = y0 + (y1 - y0 - g[0] * len(g[2])) / 2 + g[0] * 0.82
        for n, x in enumerate(g[2]):
            k.pinta(lambda d, im, a=y, b=x: escribe(d, L, a, b, g[1], cifra if abajo else texto, -0.03),
                    0.15 + n * 0.12, 0.6, g[0], round(y + g[0] * 0.2))
            y += g[0]

    # bloque de abajo, qué supone y firma
    k.pinta(lambda d, im: d.polygon([(0, corte * S), (1080 * S, (corte - 70) * S), (1080 * S, 1080 * S), (0, 1080 * S)],
                                    fill=bloque), 0.8, 0.55, 420)
    if abajo:
        fl = fuente("Bold", 36)
        k.pinta(lambda d, im: escribe(d, L, 808 - sube_bloque, lab, fl, ORO), 1.1, 0.4, 36)
        y = 808 - sube_bloque + 22 + abajo[0]
        for n, x in enumerate(abajo[2]):
            k.pinta(lambda d, im, a=y, b=x: escribe(d, L, a, b, abajo[1], BLANCO, -0.015), 1.2 + n * 0.1, 0.45, 36)
            y += abajo[0] * 1.14

    def firma(d, im):
        with Image.open(os.path.join(DIR, "az_news.png")) as lg:
            lg = lg.convert("RGBA")
            h = 44 * S
            im.paste(lg.resize((round(lg.width * h / lg.height), h), Image.LANCZOS), (L * S, (1080 - 44) * S - h))
        t, ff = "Contenido educativo", fuente("Medium", 25)
        escribe(d, L + ANCHO - ancho(t, ff, 0) / S, 1032, t, ff, BLANCO)
    k.pinta(firma, 1.4, 0.45, 24)
    return k


# ------------------------------------------------------------ salida

FPS = 30
QUIETA, BARRIDO, ENTRADA, LEER = 1.2, 0.6, 1.9, 4.0      # segundos de cada parte del bucle


def png(k):
    out = io.BytesIO()
    k.cuadro(None).save(out, "PNG", optimize=True)
    return out.getvalue()


def cuadros(k):
    """El bucle entero. Empieza y acaba con la tarjeta completa, así la miniatura siempre se lee."""
    entera = k.cuadro(None)
    for _ in range(int(QUIETA * FPS)):
        yield entera
    n = int(BARRIDO * FPS)
    inc, grosor = 653, 150                               # inclinación de la Z del logo
    for i in range(1, n + 1):
        p = i / n
        p = p * p * (3 - 2 * p)
        x = -2 * grosor + p * (1080 + inc + 4 * grosor)   # borde de arriba del barrido
        im = entera.copy()
        d = ImageDraw.Draw(im)

        def banda(a, b, color):
            d.polygon([(a, 0), (b, 0), (b - inc, 1080), (a - inc, 1080)], fill=color)
        banda(x - 4000, x - grosor, k.fondo.getpixel((0, 0)))
        banda(x - grosor, x, BLANCO if k.fondo.getpixel((0, 0)) == (240, 190, 80) else ORO)
        banda(x, x + grosor * 0.45, ROJO if k.fondo.getpixel((0, 0)) != (154, 31, 46) else TINTA)
        yield im
    for i in range(1, int(ENTRADA * FPS) + 1):
        yield k.cuadro(i / FPS)
    for _ in range(int(LEER * FPS)):
        yield entera


def gif(k):
    """Vídeo corto sin sonido, que Telegram enseña como GIF en bucle. None si no hay ffmpeg."""
    import imageio_ffmpeg
    with tempfile.TemporaryDirectory() as tmp:
        ruta = os.path.join(tmp, "az.mp4")
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", "1080x1080", "-r", str(FPS), "-i", "-", "-an",
               "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-tune", "animation", "-movflags", "+faststart", ruta]
        with open(os.path.join(tmp, "err"), "w+b") as err:
            pr = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
            try:
                for im in cuadros(k):
                    pr.stdin.write(im.tobytes())
                pr.stdin.close()
            except BrokenPipeError:
                pass
            if pr.wait(timeout=120):
                err.seek(0)
                raise RuntimeError(err.read()[-200:].decode(errors="replace"))
        with open(ruta, "rb") as fh:
            return fh.read()


def crea(datos, texto, categoria, fecha, log=lambda *a: None):
    """Devuelve (gif, png) de la noticia. Si la versión completa no cabe, sale la sencilla con el titular."""
    c = prepara(datos, texto, log)
    simple = {"grande": c["titular"], "pie": "", "lab": "", "sup": ""}
    for v in (c, simple):
        try:
            k = monta(v, categoria, fecha)
            fija = png(k)
        except Exception as exc:
            log(f"  imagen, {type(exc).__name__} {exc}")
            continue
        try:
            return gif(k), fija
        except Exception as exc:
            log(f"  el GIF ha fallado, va la imagen fija · {type(exc).__name__} {exc}")
            return None, fija
    return None, None
