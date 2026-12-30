"""Genera la web estática de AZ News (GitHub Pages) con lo que el bot ya ha publicado en Telegram.

Fuentes
  web/data/noticias.json          noticias flash (las guarda bot.py al publicar)
  claude_brief/AAAA-MM-DD/        brief de Claude (posts.json + post_N.png)
  web/gemini_brief/AAAA-MM-DD/    brief de respaldo de Gemini (mismo formato)

Salida
  _site/ (o WEB_OUT), que el workflow web.yml despliega en GitHub Pages:
         portada, última hora, una página por día, por empresa y por tema con las noticias completas,
         diccionario de la A a la Z, calculadoras, resúmenes, legales, sitemap.xml, feed.xml, robots.txt, ads.txt

Qué se indexa en Google (y por qué)
  Las flash tienen unas 60 palabras. Cientos de páginas tan cortas son justo lo que Google llama contenido
  a escala, así que cada flash tiene su página para compartir pero va con noindex. Lo que se indexa es lo que
  junta valor: días y empresas con suficiente texto, diccionario, calculadoras, temas y resúmenes.

Solo reescribe los ficheros que cambian, así un build sin novedades no genera commit.
Uso: python web/build.py
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import unicodedata
from email.utils import format_datetime
from html.parser import HTMLParser
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from PIL import Image

from diccionario import DICCIONARIO

WEB = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(WEB)
OUT = os.path.abspath(os.environ.get("WEB_OUT") or os.path.join(ROOT, "_site"))
TZ = ZoneInfo("Europe/Madrid")

with open(os.path.join(WEB, "site.json"), encoding="utf-8") as fh:
    S = json.load(fh)
if S.get("custom_domain"):
    S["base_url"] = "https://" + S["custom_domain"].strip("/")
BASE_URL = S["base_url"].rstrip("/")
BASE_PATH = urlparse(BASE_URL).path.rstrip("/")

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
MES_CORTO = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"]
CATS = {
    "macro": "Macroeconomía", "bancos_centrales": "Bancos centrales", "geopolitica": "Geopolítica",
    "materias_primas": "Materias primas", "empresas": "Empresas", "cripto": "Cripto", "mercados": "Mercados",
}
CAT_INTRO = {
    "macro": "Inflación, empleo, PIB, déficit y todo lo que mueve la economía real.",
    "bancos_centrales": "Fed, BCE, Banco de Japón y Banco de Inglaterra, tipos de interés y lo que dicen sus gobernadores.",
    "geopolitica": "Ormuz, Irán, Rusia, aranceles y sanciones, contado por cómo afecta a los mercados.",
    "materias_primas": "Petróleo, gas, oro, cobre y el resto de materias primas.",
    "empresas": "Resultados, fusiones y movimientos de las cotizadas que importan.",
    "cripto": "Bitcoin, ether y lo que pasa en el mercado cripto.",
    "mercados": "Índices, bolsas y movimientos fuertes del mercado.",
}

MIN_PALABRAS = 220        # por debajo, la página existe pero no se manda a Google
MIN_EMPRESA = 4           # noticias que necesita una empresa para tener página


def _json(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as fh:
        return json.load(fh)


LETRAS, LOGO = _json("letras.json"), _json("logo.json")
EMPRESAS = {k: v for k, v in _json("empresas.json").items() if not k.startswith("_")}
CORRECCIONES = _json("correcciones.json")

written = set()


# ----------------------------------------------------------------- utilidades

def u(path=""):
    """Ruta absoluta dentro del sitio, sirve igual en github.io/az-alertas-bot que en un dominio propio."""
    return f"{BASE_PATH}/{path.lstrip('/')}"


def nb(t):
    """Que el número no se separe de su símbolo al cambiar de línea."""
    return re.sub(r"(?<=\d) (?=[%€$])", "\u00a0", t or "")


def absu(path=""):
    return f"{BASE_URL}/{path.lstrip('/')}"


def esc(t):
    return html.escape(nb(t), quote=True)


def slugify(t, maxlen=70):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    if len(t) > maxlen:
        t = t[:maxlen].rsplit("-", 1)[0]
    return t or "noticia"


EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF₿⭐️‍]+")


def no_emoji(t):
    return re.sub(r"\s+", " ", EMOJI.sub("", t or "")).strip()


def fecha_larga(d):
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]} de {d.year}"


def fecha_corta(d):
    return f"{d.day} {MES_CORTO[d.month - 1]} {d.year}"


def plain(htm):
    t = re.sub(r"<br\s*/?>", " ", htm or "")
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def cut(t, n=155):
    t = (t or "").strip()
    if len(t) <= n:
        return t
    return t[:n].rsplit(" ", 1)[0].rstrip(",;.") + "…"


WORD = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]+")


def case_map(text):
    """Cómo se escribe cada palabra en el cuerpo del post (Sabadell, BBVA, IA, España, bono...)."""
    t = plain(text)
    seen = {}
    for m in WORD.finditer(t):
        w = m.group(0)
        before = t[:m.start()].rstrip()
        start = not before or before[-1] in ".!?:•—\n"
        low = w.lower()
        if w == low:
            seen[low] = low            # si alguna vez va en minúscula, es palabra normal
        elif not start and seen.get(low) != low:
            seen.setdefault(low, w)
    return seen


# reserva para nombres y siglas que no aparezcan en el cuerpo del post
KNOWN = {w.lower(): w for w in """OPA OPV OPEP BCE FMI IPC PIB PER VIX ETF TAE TIN UE IA EE. UU. EEUU OCDE IBEX Ibex Nasdaq
Brent Texas Fed Wall Street Ormuz Irán Israel China Japón España Europa Rusia Ucrania Trump Powell Lagarde Bitcoin
Dow Jones S&P Euríbor Tesoro Moncloa Hacienda Banco BBVA Santander Sabadell CaixaBank Iberdrola Repsol Inditex
Telefónica Nvidia Apple Microsoft Amazon Tesla Meta Google Alphabet Netflix Anthropic OpenAI""".split()}
KNOWN["euríbor"] = "euríbor"
KNOWN["banco"] = "banco"
KNOWN["ee"], KNOWN["uu"] = "EE", "UU"


def sentence_case(t, ref=""):
    """'UN AÑO DESPUÉS, BBVA VALE UN 40% MÁS' -> 'Un año después, BBVA vale un 40% más'.
    Las mayúsculas de nombres y siglas se copian del cuerpo del post (ref)."""
    cmap = case_map(ref)
    def fix(m):
        w = m.group(0)
        if not w.isupper():
            return w
        return cmap.get(w.lower()) or KNOWN.get(w.lower(), w.lower())
    s = WORD.sub(fix, t or "")
    i = next((k for k, c in enumerate(s) if c.isalpha()), None)
    return s if i is None else s[:i] + s[i].upper() + s[i + 1:]


def write(rel, content):
    """Escribe solo si cambia."""
    path = os.path.join(OUT, rel)
    written.add(os.path.normpath(path))
    data = content.encode("utf-8") if isinstance(content, str) else content
    try:
        with open(path, "rb") as fh:
            if fh.read() == data:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def keep(rel):
    written.add(os.path.normpath(os.path.join(OUT, rel)))


def image_variants(src, rel_noext):
    """PNG de la tarjeta -> .webp para la página y .jpg para compartir. Solo se convierte una vez."""
    webp, jpg = rel_noext + ".webp", rel_noext + ".jpg"
    for rel in (webp, jpg):
        keep(rel)
    pw, pj = os.path.join(OUT, webp), os.path.join(OUT, jpg)
    if os.path.exists(pw) and os.path.exists(pj):   # las tarjetas no cambian una vez publicadas (caché del workflow)
        return webp, jpg
    os.makedirs(os.path.dirname(pw), exist_ok=True)
    with Image.open(src) as im:
        im = im.convert("RGB")
        im.save(pw, "WEBP", quality=80, method=6)
        im.save(pj, "JPEG", quality=82, optimize=True, progressive=True)
    return webp, jpg


# ----------------------------------------------------------------- HTML de Telegram -> HTML seguro

class _Clean(HTMLParser):
    MAP = {"b": "strong", "strong": "strong", "i": "em", "em": "em", "u": None, "s": None, "code": None}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            if href.startswith(("http://", "https://")):
                self.out.append(f'<a href="{esc(href)}" rel="nofollow noopener" target="_blank">')
            else:
                self.out.append("<a>")
        elif tag == "br":
            self.out.append("<br>")
        elif self.MAP.get(tag):
            self.out.append(f"<{self.MAP[tag]}>")

    def handle_endtag(self, tag):
        if tag == "a":
            self.out.append("</a>")
        elif self.MAP.get(tag):
            self.out.append(f"</{self.MAP[tag]}>")

    def handle_data(self, data):
        self.out.append(esc(data).replace("\n", "<br>"))


def clean_html(fragment):
    p = _Clean()
    p.feed(fragment)
    p.close()
    return "".join(p.out)


def tickers(htm):
    return re.sub(r"(?<![\w>])\$([A-Z][A-Z0-9.]{0,9})\b", r'<span class="tk">$\1</span>', htm)


def paragraphs(fragment_html):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", fragment_html or "") if b.strip()]
    return "".join(f"<p>{tickers(clean_html(b))}</p>" for b in blocks)


# ----------------------------------------------------------------- datos

def titulo_limpio(t):
    """'$AMP Amper firma...' -> 'Amper firma...' y '$GOOGL confirma...' -> 'Google confirma...'. Devuelve también los tickers."""
    tks = re.findall(r"\$([A-Z][A-Z0-9.]{0,9})\b", t)
    m = re.match(r"\$([A-Z][A-Z0-9.]{0,9})\s+(.+)", t)
    if m:
        tk, resto = m.groups()
        nombre = EMPRESAS.get(tk, {}).get("nombre")
        if not re.match(r"[a-záéíóúñ]", resto):
            t = resto                                  # ya trae el nombre u otro sujeto
        elif re.match(r"(el|la|los|las|miembros|grandes)\s", resto):
            t = resto[0].upper() + resto[1:]
        else:
            t = f"{nombre or tk} {resto}"
    t = re.sub(r"\$([A-Z][A-Z0-9.]{0,9})\b", lambda x: EMPRESAS.get(x.group(1), {}).get("nombre") or x.group(1), t)
    return t, tks


def load_news():
    try:
        with open(os.path.join(WEB, "data", "noticias.json"), encoding="utf-8") as fh:
            news = json.load(fh)
    except (OSError, ValueError):
        news = []
    used = {}
    arregladas = []
    for n in news:
        c = CORRECCIONES.get(n.get("id")) or {}
        if c.get("ocultar"):
            continue
        for a, b in c.get("cambia", []):
            n["title"], n["body"] = n["title"].replace(a, b), n["body"].replace(a, b)
        arregladas.append(n)
    news = arregladas
    for n in news:
        d = dt.datetime.fromtimestamp(n["ts"], TZ)
        n["dt"] = d
        slug = slugify(no_emoji(n["title"]))
        key = f"{d:%Y/%m/%d}/{slug}"
        if key in used:  # mismo titular el mismo día
            slug = f"{slug}-{n['id'][:4]}"
            key = f"{d:%Y/%m/%d}/{slug}"
        used[key] = 1
        n["path"] = f"noticias/{key}/"
        n["cat_label"] = CATS.get(n.get("category"), "Mercados")
        body = html.escape(n.get("body", ""), quote=False)
        body = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", body, flags=re.S)
        n["body_html"] = "".join(f"<p>{tickers(b.strip()).replace(chr(10), '<br>')}</p>"
                                 for b in re.split(r"\n\s*\n", body) if b.strip())
        n["clean_title"], n["tks"] = titulo_limpio(no_emoji(n["title"]))
        n["words"] = len(plain(n["body_html"]).split())
        n["emp"] = [t for t, e in EMPRESAS.items() if t in n["tks"]
                    or any(re.search(r"(?<!\w)" + re.escape(x) + r"(?!\w)", n["clean_title"]) for x in e["nombres"])]
        n["desc"] = cut(plain(n["body_html"]))
    news.sort(key=lambda n: -n["ts"])
    return news


def parse_post(caption):
    """Separa un post del brief en cabecera (solo post 1), etiqueta de sección, titular y cuerpo."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", caption or "") if b.strip()]
    info = {"header": "", "thermo": "", "label": "", "headline": "", "body": ""}
    i = 0
    if blocks and "AZ NEWS" in blocks[0] and "<u>" not in blocks[0]:
        info["header"] = blocks[0]
        m = re.search(r"Termómetro:\s*(.+?)</b>", blocks[0])
        if m:
            info["thermo"] = plain(m.group(1))
        i = 1
    if i < len(blocks) and "<u>" in blocks[i]:
        info["label"] = no_emoji(plain(blocks[i]))
        i += 1
    if i < len(blocks):
        b = blocks[i]
        if re.fullmatch(r"<b>[^<]+</b>", b):
            info["headline"] = plain(b)
            i += 1
    info["body"] = "\n\n".join(blocks[i:])
    return info


def load_briefs():
    briefs = {}
    for src, folder in (("gemini", os.path.join(WEB, "gemini_brief")), ("claude", os.path.join(ROOT, "claude_brief"))):
        if not os.path.isdir(folder):
            continue
        for day in sorted(os.listdir(folder)):
            man = os.path.join(folder, day, "posts.json")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not os.path.exists(man):
                continue
            try:
                with open(man, encoding="utf-8") as fh:
                    posts = sorted(json.load(fh), key=lambda p: int(p.get("n", 99)))
            except (OSError, ValueError):
                continue
            if len(posts) < 4:
                continue
            items = []
            for p in posts:
                info = parse_post(p.get("caption", ""))
                info["n"] = int(p.get("n", len(items) + 1))
                info["png"] = os.path.join(folder, day, p.get("image", ""))
                items.append(info)
            briefs[day] = {"date": day, "source": src, "posts": items}  # Claude pisa a Gemini el mismo día
    out = []
    for day in sorted(briefs, reverse=True):
        b = briefs[day]
        d = dt.date.fromisoformat(day)
        b["d"] = d
        b["path"] = f"brief/{day}/"
        b["thermo"] = next((p["thermo"] for p in b["posts"] if p["thermo"]), "")
        lead = b["posts"][0]
        b["headline"] = lead["headline"] or "Resumen de mercados"
        b["title"] = f"Bolsa y mercados hoy, {fecha_larga(d)}"
        first_para = re.split(r"\n\s*\n", lead["body"] or "")
        b["headline_txt"] = sentence_case(b["headline"], lead["body"])
        b["desc"] = cut(f"{b['headline_txt']}. " + plain(first_para[1] if len(first_para) > 1 else first_para[0]))
        out.append(b)
    return out


def glossary_from(briefs):
    terms, seen = [], set()
    for b in sorted(briefs, key=lambda b: b["date"]):
        for p in b["posts"]:
            if "CONCEPTO" in p["label"].upper() and p["headline"]:
                name = sentence_case(p["headline"], p["body"])
                bare = re.sub(r"^(guía rápida,\s*)?(¿?qué (es|son)\s+)?((el|la|los|las|una?)\s+)?", "", name, flags=re.I).rstrip("?")
                slug = slugify(bare, 60)
                if slug in seen:
                    continue
                seen.add(slug)
                terms.append({"name": name, "bare": bare[:1].upper() + bare[1:], "slug": slug,
                              "path": f"glosario/{slug}/", "post": p, "brief": b,
                              "desc": cut(plain(p["body"]), 150)})
    terms.sort(key=lambda t: t["bare"].lower())
    return terms


# ----------------------------------------------------------------- plantilla

ROJO, TINTA, ORO, ROSA = "#9A1F2E", "#1D1719", "#F0BE50", "#F8D5D8"
PLANE = ('<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M21.5 3.5 2.8 10.7c-.9.4-.9 1.6 0 1.9l4.6 '
         '1.6 1.8 5.6c.3.9 1.4 1.1 2 .4l2.6-2.7 4.7 3.5c.7.5 1.7.1 1.9-.8l3-14.6c.2-1.1-.9-2-1.9-1.5Z" '
         'stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="m7.4 14.2 10-7.2" '
         'stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>')
_uid = [0]


def lockup(palabra, c1, c2, etiqueta):
    """Logotipo AZ + palabra (News o Consulting), trazado."""
    p = LOGO[palabra]
    return (f'<svg role="img" aria-label="{esc(etiqueta)}" viewBox="0 0 {p["w"]} 730" width="{round(p["w"] / 730 * 34)}" height="34">'
            f'<path fill="{c1}" d="{_poly(LOGO["a"])}{_poly(LOGO["z"])}"/><path fill="{c2}" d="{p["d"]}"/></svg>')


def _poly(pts):
    return "M" + "L".join(pts.split()) + "Z"


def letra(ch, color):
    """Letra gigante cortada con la diagonal de la Z."""
    g = LETRAS[ch]
    _uid[0] += 1
    k, W = f"l{_uid[0]}", g["w"]
    return (f'<svg aria-hidden="true" viewBox="0 0 {W} 300" fill="{color}"><defs><clipPath id="{k}a"><path d="M-99,0L{g["t"]},0L{g["b"]},300L-99,300Z"/></clipPath>'
            f'<clipPath id="{k}b"><path d="M{g["t"]},0L999,0L999,300L{g["b"]},300Z"/></clipPath></defs>'
            f'<g clip-path="url(#{k}a)"><path d="{g["d"]}"/></g><g transform="translate(24,0)"><g clip-path="url(#{k}b)"><path d="{g["d"]}"/></g></g></svg>')


def tg_btn(text="Unirme en Telegram", cls="btn", src="web"):
    return (f'<a class="{cls}" href="{esc(S["telegram_url"])}" target="_blank" rel="noopener" '
            f'data-cta="{src}">{PLANE}<span>{esc(text)}</span></a>')


def cta_box(title="Esto sale antes en Telegram", text="Cada noticia llega al canal en cuanto la publicamos. Es gratis y no hay que dar ningún dato.", h="h3"):
    return f'<aside class="tg"><div><{h}>{esc(title)}</{h}><p>{esc(text)}</p></div>{tg_btn(cls="btn g", src="cta")}</aside>'


def ad(slot_key="adsense_slot_article"):
    client, slot = S.get("adsense_client"), S.get(slot_key)
    if not client or not slot:
        return ""
    return (f'<div class="ad"><ins class="adsbygoogle" style="display:block" data-ad-client="{esc(client)}" '
            f'data-ad-slot="{esc(slot)}" data-ad-format="auto" data-full-width-responsive="true"></ins>'
            f'<script>(adsbygoogle=window.adsbygoogle||[]).push({{}});</script></div>')


def cat_path(c):
    return f"categoria/{slugify(c)}/"


def emp_path(tk):
    return f"empresa/{slugify(EMPRESAS[tk]['nombre'])}/"


indexables = []     # (ruta, última fecha) de lo que va al sitemap


def page(path, title, desc, body, *, nav="", image=None, og_type="website", jsonld=None, noindex=False, lastmod=None,
         pub=None, marca=True):
    full_title = title if not marca or title.startswith(S["name"]) else f"{title} | {S['name']}"
    img = absu(image or "assets/og.png")
    head = []
    if S.get("adsense_client"):
        head.append(f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client='
                    f'{esc(S["adsense_client"])}" crossorigin="anonymous"></script>')
    if S.get("google_site_verification"):
        head.append(f'<meta name="google-site-verification" content="{esc(S["google_site_verification"])}">')
    head.append('<meta name="robots" content="noindex, follow">' if noindex
                else '<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1">')
    if pub:
        head.append(f'<meta property="article:published_time" content="{pub}">')
    if jsonld:
        head.append('<script type="application/ld+json">' + json.dumps(
            {"@context": "https://schema.org", "@graph": jsonld}, ensure_ascii=False).replace("</", "<\\/") + "</script>")
    if not noindex:
        indexables.append((path, lastmod))

    def nl(href, label, key):
        return f'<a href="{u(href)}"{" aria-current=page" if nav == key else ""}>{label}</a>'

    li = lambda items: "".join(f'<li><a href="{u(p)}">{esc(t)}</a></li>' for t, p in items)
    doc = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(full_title)}</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{absu(path)}">
<meta property="og:site_name" content="{esc(S['name'])}">
<meta property="og:locale" content="es_ES">
<meta property="og:type" content="{og_type}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{absu(path)}">
<meta property="og:image" content="{img}">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="{ROJO}">
<link rel="icon" href="{u('assets/favicon.svg')}" type="image/svg+xml">
<link rel="icon" href="{u('assets/favicon.png')}" type="image/png" sizes="96x96">
<link rel="apple-touch-icon" href="{u('assets/apple-touch-icon.png')}">
<link rel="alternate" type="application/rss+xml" title="{esc(S['name'])}" href="{u('feed.xml')}">
<link rel="preload" href="{u('assets/fonts/barlow-900.woff2')}" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="{u('assets/fonts/barlow-500.woff2')}" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{u('assets/style.css')}?v={CSS_V}">
{chr(10).join(head)}
</head>
<body>
<a class="skip" href="#c">Ir al contenido</a>
<header class="top"><div class="w">
<a class="brand" href="{u()}">{lockup('News', ROJO, TINTA, S['name'] + ', portada')}</a>
<nav class="nav" aria-label="Secciones">{nl('noticias/', 'Última hora', 'noticias')}{nl('empresa/', 'Empresas', 'empresas')}{nl('diccionario/', 'Diccionario', 'diccionario')}{nl('calculadoras/', 'Calculadoras', 'calculadoras')}</nav>
{tg_btn('Telegram', 'btn s', 'header')}
</div></header>
<main id="c">
{body}
</main>
<footer class="foot"><div class="w">
<div class="g"><div>{lockup('Consulting', '#fff', '#fff', 'AZ Consulting')}<p>Invertir, de la A a la Z.<br>{esc(S['name'])} es el canal de noticias de AZ Consulting.</p></div>
<div><h2>Noticias</h2><ul>{li([('Última hora', 'noticias/'), ('Por empresas', 'empresa/')] + [(CATS[c], cat_path(c)) for c in ('macro', 'bancos_centrales', 'materias_primas')])}</ul></div>
<div><h2>Aprender</h2><ul>{li([('Diccionario', 'diccionario/'), ('Interés compuesto', 'calculadoras/interes-compuesto/'), ('Cuota de la hipoteca', 'calculadoras/hipoteca/'), ('Comisiones de un fondo', 'calculadoras/comisiones/'), ('Resúmenes', 'brief/')])}</ul></div>
<div><h2>La web</h2><ul>{li([('Quiénes somos', 'sobre/'), ('Aviso legal', 'aviso-legal/'), ('Privacidad y cookies', 'privacidad/')])}<li><a href="{esc(S['telegram_url'])}" rel="noopener" target="_blank">Canal de Telegram</a></li></ul></div></div>
<p class="d">Contenido informativo y divulgativo. Nada de lo que publicamos es asesoramiento financiero ni una recomendación de compra o venta. Invertir conlleva riesgo de pérdida. Las noticias se seleccionan y se redactan con ayuda de inteligencia artificial. <a href="{u('sobre/')}"><u>Así trabajamos</u></a>.</p>
</div></footer>
</body>
</html>
"""
    write(os.path.join(path, "index.html") if not path.endswith(".html") else path, nb(doc))


def org():
    return {"@type": "NewsMediaOrganization", "@id": absu("#org"), "name": S["name"], "url": absu(),
            "logo": {"@type": "ImageObject", "url": absu("assets/apple-touch-icon.png"), "width": 180, "height": 180},
            "parentOrganization": {"@type": "Organization", "name": "AZ Consulting", "sameAs": [S["linkedin_url"]]},
            "sameAs": [S["telegram_url"]]}


def crumbs_ld(items):
    return {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": n, "item": absu(p)} for i, (n, p) in enumerate(items)]}


def crumbs_html(items):
    parts = [f'<a href="{u(p)}">{esc(n)}</a>' for n, p in items[:-1]] + [f"<span>{esc(items[-1][0])}</span>"]
    return '<nav class="crumbs" aria-label="Estás en">' + '<span aria-hidden="true">/</span>'.join(parts) + "</nav>"


def lista(news, fecha=False):
    """Lista de titulares. Con fecha=True pone el día en vez de la hora."""
    if not news:
        return '<p class="note">Todavía no hay noticias aquí.</p>'
    out = []
    for n in news:
        d = n["dt"]
        cuando = f"{d.day} {MES_CORTO[d.month - 1]}" if fecha else f"{d:%H:%M}"
        out.append(f'<li><a href="{u(n["path"])}"><time datetime="{d.isoformat()}">{cuando}</time>'
                   f'<span><b>{esc(n["clean_title"])}</b></span></a></li>')
    return '<ul class="ls">' + "".join(out) + "</ul>"


def completa(n, h="h2", dia=False):
    """La noticia entera dentro de una página de día, empresa o tema."""
    d = n["dt"]
    cuando = f"{fecha_corta(d)}, {d:%H:%M}" if dia else f"{d:%H:%M}"
    return (f'<article class="item" id="n{n["id"]}"><div class="k1"><a class="tag p" href="{u(cat_path(n["category"]))}">{esc(n["cat_label"])}</a>'
            f'<time datetime="{d.isoformat()}">{cuando}</time></div><{h}><a href="{u(n["path"])}">{esc(n["clean_title"])}</a></{h}>'
            f'<div class="body">{n["body_html"]}</div></article>')


# ----------------------------------------------------------------- páginas

def build_assets():
    st = os.path.join(WEB, "static")
    for dirpath, _, files in os.walk(st):
        for f in files:
            rel = os.path.relpath(os.path.join(dirpath, f), st)
            with open(os.path.join(dirpath, f), "rb") as fh:
                write(os.path.join("assets", rel), fh.read())
    # icono de la marca, cuadrado rojo con el AZ blanco
    marca = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000"><path fill="{ROJO}" d="M0 0h1000v1000H0z"/>'
             f'<path fill="#fff" transform="translate(155 239) scale(.9)" d="{_poly(LOGO["a"])}{_poly(LOGO["z"])}"/></svg>')
    write("assets/favicon.svg", marca)
    import io
    from PIL import ImageDraw
    for name, size in (("favicon.png", 96), ("apple-touch-icon.png", 180), ("icon-512.png", 512)):
        big = Image.new("RGB", (1000, 1000), (154, 31, 46))
        dr = ImageDraw.Draw(big)
        for pts in (LOGO["a"], LOGO["z"]):
            dr.polygon([(155 + .9 * float(x), 239 + .9 * float(y)) for x, y in (p.split(",") for p in pts.split())], fill="white")
        buf = io.BytesIO()
        big.resize((size, size), Image.LANCZOS).save(buf, "PNG", optimize=True)
        write(f"assets/{name}", buf.getvalue())


def build_news_pages(news, dias_ok):
    for n in news:
        d = n["dt"]
        rel = [m for m in news if m is not n and set(m["emp"]) & set(n["emp"])][:3]
        rel += [m for m in news if m is not n and m not in rel and m["category"] == n["category"]][:6 - len(rel)]
        items = [("Portada", ""), ("Última hora", "noticias/"), (fecha_corta(d), f"noticias/{d:%Y/%m/%d}/"),
                 (cut(n["clean_title"], 60), n["path"])]
        chips = "".join(f'<li><a href="{u(emp_path(t))}">Todo sobre {esc(EMPRESAS[t]["nombre"])}</a></li>'
                        for t in n["emp"] if t in EMP_OK)
        body = f"""<div class="w n">
{crumbs_html(items)}
<article>
<header class="ph"><a class="tag" href="{u(cat_path(n['category']))}">{esc(n['cat_label'])}</a>
<h1 style="margin-top:16px;font-size:clamp(32px,4.8vw,50px)">{esc(n['clean_title'])}</h1>
<p class="meta"><time datetime="{d.isoformat()}">{fecha_larga(d).capitalize()}, {d:%H:%M}</time></p></header>
<div class="body">{n['body_html']}</div>
{'<ul class="chips">' + chips + '</ul>' if chips else ''}
</article>
{ad()}
{cta_box()}
<section><div class="bh"><h2>Para seguir</h2><a class="more" href="{u(f'noticias/{d:%Y/%m/%d}/')}">Todo lo del {d.day} de {MESES[d.month - 1]}</a></div>{lista(rel, True)}</section>
</div>"""
        ld = [{"@type": "NewsArticle", "headline": cut(n["clean_title"], 110), "description": n["desc"],
               "datePublished": d.isoformat(), "dateModified": d.isoformat(), "inLanguage": "es-ES",
               "mainEntityOfPage": absu(n["path"]), "image": [absu("assets/og.png")], "articleSection": n["cat_label"],
               "author": {"@id": absu("#org")}, "publisher": {"@id": absu("#org")}}, org(), crumbs_ld(items)]
        page(n["path"], n["clean_title"], n["desc"], body, nav="noticias", og_type="article", jsonld=ld, noindex=True, pub=d.isoformat())


def build_news_lists(news, briefs):
    days = {}
    for n in news:
        days.setdefault(n["dt"].date(), []).append(n)
    orden = sorted(days)
    brief_days = {b["d"]: b for b in briefs}
    ult = news[0]["dt"].isoformat() if news else None

    bloques = ""
    for d in sorted(days, reverse=True)[:5]:
        bloques += (f'<section style="margin-top:40px"><div class="bh"><h2>{fecha_larga(d).rsplit(" de ", 1)[0].capitalize()}</h2>'
                    f'<a class="more" href="{u(f"noticias/{d:%Y/%m/%d}/")}">Leerlas enteras</a></div>{lista(days[d])}</section>')
    links = "".join(f'<li><a href="{u(f"noticias/{d:%Y/%m/%d}/")}">{fecha_corta(d)}</a></li>' for d in sorted(days, reverse=True)[5:95])
    cats = "".join(f'<li><a href="{u(cat_path(c))}">{esc(l)}</a></li>' for c, l in CATS.items() if any(n["category"] == c for n in news))
    body = f"""<div class="w n">
<header class="ph"><h1>Última hora de bolsa y economía</h1>
<p>Solo lo que de verdad mueve el mercado, contado en un párrafo. Hay días con quince noticias y días con una.</p></header>
<ul class="chips">{cats}</ul>
{bloques}
{ad('adsense_slot_list')}
{cta_box()}
{'<section><div class="bh"><h2>Días anteriores</h2></div><ul class="chips">' + links + '</ul></section>' if links else ''}
</div>"""
    page("noticias/", "Última hora de bolsa y economía",
         "Noticias de bolsa, economía, bancos centrales y empresas al momento, en español y en un párrafo.",
         body, nav="noticias", lastmod=ult, jsonld=[org(), {"@type": "CollectionPage", "name": "Última hora de bolsa y economía",
                                                           "url": absu("noticias/"), "inLanguage": "es-ES"}])

    for i, d in enumerate(orden):
        items = sorted(days[d], key=lambda n: n["ts"])
        palabras = sum(n["words"] for n in items)
        b = brief_days.get(d)
        prev, sig = (orden[i - 1] if i else None), (orden[i + 1] if i + 1 < len(orden) else None)
        fecha = f"{d.day} de {MESES[d.month - 1]} de {d.year}"
        idx = "".join(f'<li><a href="#n{n["id"]}">{esc(n["clean_title"])}</a></li>' for n in items)
        ruta = f"noticias/{d:%Y/%m/%d}/"
        mig = [("Portada", ""), ("Última hora", "noticias/"), (fecha_corta(d), ruta)]
        num = f"{len(items)} noticias" if len(items) > 1 else "Una noticia"
        body = f"""<div class="w n">
{crumbs_html(mig)}
<header class="ph"><h1>Noticias de bolsa del {fecha_larga(d).rsplit(' de ', 1)[0]}</h1>
<p>{num} de mercados del {fecha}, en el orden en que salieron.</p></header>
{'<nav class="idx" aria-label="En esta página"><h2>El día en titulares</h2><ol>' + idx + '</ol></nav>' if len(items) > 2 else ''}
{''.join(completa(n) for n in items[:4])}
{ad()}
{''.join(completa(n) for n in items[4:])}
{f'<p><a class="more" href="{u(b["path"])}">Lee también el resumen de esa mañana</a></p>' if b else ''}
<nav class="pg" aria-label="Otros días">{f'<a class="btn k s" href="{u(f"noticias/{prev:%Y/%m/%d}/")}">{fecha_corta(prev)}</a>' if prev else '<span></span>'}{f'<a class="btn k s" href="{u(f"noticias/{sig:%Y/%m/%d}/")}">{fecha_corta(sig)}</a>' if sig else ''}</nav>
{cta_box()}
</div>"""
        ld = [{"@type": "NewsArticle", "headline": f"Noticias de bolsa del {fecha}",
               "description": cut(". ".join(n["clean_title"] for n in items[-3:]), 200),
               "datePublished": items[0]["dt"].isoformat(), "dateModified": items[-1]["dt"].isoformat(), "inLanguage": "es-ES",
               "mainEntityOfPage": absu(ruta), "image": [absu("assets/og.png")],
               "author": {"@id": absu("#org")}, "publisher": {"@id": absu("#org")}}, org(), crumbs_ld(mig)]
        page(ruta, f"Noticias de bolsa del {fecha}", cut(". ".join(n["clean_title"] for n in reversed(items)), 155), body,
             nav="noticias", og_type="article", jsonld=ld, noindex=palabras < MIN_PALABRAS, lastmod=items[-1]["dt"].isoformat(),
             pub=items[0]["dt"].isoformat())

    for cat, label in CATS.items():
        items = [n for n in news if n["category"] == cat]
        if not items:
            continue
        mig = [("Portada", ""), ("Última hora", "noticias/"), (label, cat_path(cat))]
        body = f"""<div class="w n">
{crumbs_html(mig)}
<header class="ph"><h1>Noticias de {esc(label.lower())}</h1><p>{esc(CAT_INTRO[cat])}</p></header>
{''.join(completa(n, dia=True) for n in items[:12])}
{ad()}
{cta_box()}
{'<section><div class="bh"><h2>Anteriores</h2></div>' + lista(items[12:80], True) + '</section>' if len(items) > 12 else ''}
</div>"""
        page(cat_path(cat), f"Noticias de {label.lower()} hoy", CAT_INTRO[cat], body, nav="noticias",
             noindex=sum(n["words"] for n in items[:12]) < MIN_PALABRAS, lastmod=items[0]["dt"].isoformat(), jsonld=[org(), crumbs_ld(mig)])


def build_companies(news):
    fichas = []
    for tk in EMP_OK:
        e = EMPRESAS[tk]
        items = [n for n in news if tk in n["emp"]]
        ruta = emp_path(tk)
        fichas.append((e, items, ruta))
        mig = [("Portada", ""), ("Empresas", "empresa/"), (e["nombre"], ruta)]
        cot = f" ({tk})" if len(tk) <= 5 else ""
        body = f"""<div class="w n">
{crumbs_html(mig)}
<header class="ph"><h1>Noticias de {esc(e['nombre'])}{cot} en español</h1><p>{esc(e['que'])} Aquí está todo lo que hemos contado, de lo más reciente a lo más antiguo.</p></header>
{''.join(completa(n, dia=True) for n in items[:5])}
{ad()}
{''.join(completa(n, dia=True) for n in items[5:40])}
{cta_box(f'¿Sigues a {e["nombre"]}?', 'Sus noticias salen en el canal de Telegram en cuanto las publicamos.')}
</div>"""
        page(ruta, f"Noticias de {e['nombre']}{cot} en español", cut(f"{e['que']} Lo último, {items[0]['clean_title']}", 155), body,
             nav="empresas", noindex=sum(n["words"] for n in items) < MIN_PALABRAS, lastmod=items[0]["dt"].isoformat(),
             jsonld=[org(), crumbs_ld(mig), {"@type": "CollectionPage", "name": f"Noticias de {e['nombre']}", "url": absu(ruta),
                                             "inLanguage": "es-ES", "about": {"@type": "Corporation", "name": e["nombre"]}}])
    fichas.sort(key=lambda f: -f[1][0]["ts"])
    lis = "".join(f'<div><h3><a href="{u(r)}">{esc(e["nombre"])}</a></h3>{lista(it[:3], True)}</div>' for e, it, r in fichas)
    body = f"""<div class="w">
<header class="ph"><h1>Noticias por empresas</h1><p>Las que más salen en nuestras noticias, con todo lo que les ha ido pasando.</p></header>
<div class="cols3" style="row-gap:30px">{lis}</div>
{ad('adsense_slot_list')}<div style="margin-top:50px">{cta_box()}</div></div>"""
    page("empresa/", "Noticias por empresas", "Alibaba, Nvidia, AST SpaceMobile, Oklo, Amper, OHLA y otras empresas, con sus noticias de bolsa en español.",
         body, nav="empresas", lastmod=news[0]["dt"].isoformat() if news else None, jsonld=[org()])


def abecedario(actual=""):
    return '<ul class="az" aria-label="Abecedario">' + "".join(
        f'<li><a href="{u(dic_path(w))}"{" aria-current=page" if w["l"] == actual else ""} aria-label="{w["l"]} de {esc(w["t"])}">{w["l"]}</a></li>' if w["c"]
        else f'<li><a href="{u("diccionario/")}#enye" aria-label="La eñe la seguimos buscando">Ñ</a></li>' for w in DICCIONARIO) + "</ul>"


def dic_path(w):
    return f"diccionario/{slugify(w['t'])}/"


CALC = {
    "interes-compuesto": ("Calculadora de interés compuesto", "Cuánto puedes juntar ahorrando cada mes"),
    "hipoteca": ("Calculadora de hipoteca variable", "Tu cuota ahora y si el euríbor se mueve un punto"),
    "comisiones": ("Calculadora de comisiones de un fondo", "Lo que te cuesta una comisión alta con los años"),
}


def build_dictionary(terms, news):
    por = {w["l"]: w for w in DICCIONARIO}
    reales = [w for w in DICCIONARIO if w["c"]]
    for i, w in enumerate(reales):
        ruta = dic_path(w)
        mig = [("Portada", ""), ("Diccionario", "diccionario/"), (w["t"], ruta)]
        ver = "".join(f'<li><a href="{u(dic_path(por[l]))}">{l} de {esc(por[l]["t"])}</a></li>' for l in w["v"])
        calc = ""
        if w.get("calc"):
            calc = f'<p><a class="btn" href="{u("calculadoras/" + w["calc"] + "/")}">{esc("Pruébalo con tus números")}</a></p>'
        rx = re.compile(r"(?<!\w)" + re.escape(w["t"].split()[0]) + r"(?:s|es)?(?!\w)", re.I)
        enlas = [n for n in news if rx.search(n["clean_title"])][:4] if w["l"] in "BHIJNOPSZ" else []
        a, z = reales[i - 1], reales[(i + 1) % len(reales)]
        body = f"""<div class="w n">
{crumbs_html(mig)}
<article>
<header class="lhero"><div class="L">{letra(w['l'], ROJO)}</div><div><h1>{esc(w['q'])}</h1><p>{esc(w['r'])}</p></div></header>
<div class="body" style="margin-top:32px">{''.join(f'<p>{esc(p)}</p>' for p in w['c'])}</div>
<section class="ej"><h2>Con números</h2><p>{esc(w['e'])}</p></section>
{calc}
<section class="ojo"><h2>El error típico</h2><p>{esc(w['o'])}</p></section>
</article>
{ad()}
<section><div class="bh"><h2>Va de la mano de</h2></div><ul class="chips">{ver}</ul></section>
{'<section style="margin-top:44px"><div class="bh"><h2>En las noticias</h2></div>' + lista(enlas, True) + '</section>' if enlas else ''}
<section style="margin-top:44px"><div class="bh"><h2>Más letras</h2></div>{abecedario(w['l'])}</section>
<nav class="pg" aria-label="Otras palabras"><a class="btn k s" href="{u(dic_path(a))}">{a['l']} de {esc(a['t'])}</a><a class="btn k s" href="{u(dic_path(z))}">{z['l']} de {esc(z['t'])}</a></nav>
{cta_box('Entender la noticia ayuda', 'En el canal contamos lo que pasa en los mercados, en un párrafo.')}
</div>"""
        ld = [{"@type": "Article", "headline": w["q"], "description": w["r"], "datePublished": S["diccionario_fecha"],
               "dateModified": S["diccionario_fecha"], "inLanguage": "es-ES", "mainEntityOfPage": absu(ruta),
               "image": [absu(f"assets/og/{slugify(w['l']) if w['l'] != 'Ñ' else 'enye'}.png")],
               "author": {"@id": absu("#org")}, "publisher": {"@id": absu("#org")},
               "about": {"@type": "DefinedTerm", "name": w["t"], "description": w["r"],
                         "inDefinedTermSet": absu("diccionario/")}}, org(), crumbs_ld(mig)]
        page(ruta, w["q"], cut(w["r"], 155), body, nav="diccionario", og_type="article", jsonld=ld,
             image=f"assets/og/{w['l'].lower()}.png", lastmod=S["diccionario_fecha"])

    lis = ""
    for i, w in enumerate(DICCIONARIO):
        col = (ROJO, TINTA)[i % 2]
        dentro = f'<div class="L">{letra(w["l"], col)}</div><div><h2>{esc(w["t"])}</h2><p>{esc(w["r"])}</p></div>'
        lis += (f'<li><a href="{u(dic_path(w))}">{dentro}</a></li>' if w["c"] else f'<li id="enye"><div>{dentro}</div></li>')
    extra = "".join(f'<li><a href="{u(t["path"])}">{esc(t["bare"])}</a></li>' for t in terms)
    body = f"""<div class="w">
<header class="ph"><h1>Invertir, de la A a la Z</h1><p>Una palabra por letra, con un ejemplo en euros y el error que comete casi todo el mundo.</p></header>
<ul class="dl">{lis}</ul>
{ad('adsense_slot_list')}
{'<section class="b"><div class="bh"><h2>Palabras que salieron en las noticias</h2></div><ul class="chips">' + extra + '</ul></section>' if extra else ''}
<div style="margin-top:50px">{cta_box()}</div>
</div>"""
    page("diccionario/", "Diccionario de inversión de la A a la Z", "Acción, bono, ETF, PER, TIR... Las palabras de la inversión explicadas en cristiano, con ejemplos en euros.",
         body, nav="diccionario", image="assets/og-diccionario.png", lastmod=S["diccionario_fecha"],
         jsonld=[org(), {"@type": "DefinedTermSet", "@id": absu("diccionario/"), "name": "Diccionario de inversión de la A a la Z", "inLanguage": "es-ES",
                         "hasDefinedTerm": [{"@type": "DefinedTerm", "name": w["t"], "url": absu(dic_path(w))} for w in reales]}])


def eur(x, dec=0):
    s = f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + "\u00a0€"


def acumula(p, a, r, n):
    m, s = (1 + r) ** (1 / 12) - 1, p
    for _ in range(n * 12):
        s = s * (1 + m) + a
    return s


def cuota(p, t, n):
    i, k = t / 1200, n * 12
    return p * i / (1 - (1 + i) ** -k) if i else p / k


def build_calcs():
    def campo(n, label, val):
        return f'<label>{esc(label)}<input name="{n}" inputmode="decimal" autocomplete="off" value="{val}"></label>'

    t1 = "".join(f"<tr><th scope=row>{n} años</th><td>{eur(1200 * n)}</td><td>{eur(acumula(0, 100, .03, n))}</td><td>{eur(acumula(0, 100, .05, n))}</td><td>{eur(acumula(0, 100, .07, n))}</td></tr>" for n in (5, 10, 20, 30))
    t2 = "".join(f"<tr><th scope=row>{t:g} %".replace(".", ",") + "</th>" + "".join(f"<td>{eur(cuota(150000, t, n))}</td>" for n in (15, 20, 25, 30)) + "</tr>" for t in (2.5, 3, 3.5, 4, 4.5, 5))
    t3 = "".join(f"<tr><th scope=row>{str(c).replace('.', ',')} %</th>" + "".join(f"<td>{eur(acumula(10000, 0, .05 - c / 100, n))}</td>" for n in (10, 20, 30)) + "</tr>" for c in (0.2, 0.5, 1.0, 1.5, 2.0))
    d = lambda w: u(f"diccionario/{w}/")
    P = {
        "interes-compuesto": (
            [("p", "Empiezas con (€)", "1.000".replace(".", "")), ("a", "Añades cada mes (€)", "100"), ("r", "Rentabilidad al año (%)", "5"), ("n", "Años", "20"), ("i", "Subida de precios al año (%)", "2")],
            "Pon lo que tienes, lo que puedes ahorrar al mes y los años por delante. Verás cuánto pones tú y cuánto ponen los intereses.",
            f"""<h2>Qué es el interés compuesto</h2><p>Es ganar intereses sobre los intereses que ya habías ganado. El primer año casi no se nota. Con 100 € al mes al 5 %, hacen falta unos 26 años para que los intereses superen a lo que has puesto tú, y desde ahí la diferencia se dispara.</p>
<h2>Cuánto se junta con 100 € al mes</h2><table><thead><tr><th>Tiempo</th><th>Has puesto</th><th>Al 3 %</th><th>Al 5 %</th><th>Al 7 %</th></tr></thead><tbody>{t1}</tbody></table>
<p>La tabla supone que ganas lo mismo todos los años. En la bolsa eso no pasa, hay años muy buenos y años muy malos.</p>
<h2>Por qué pedimos la subida de precios</h2><p>Porque dentro de veinte años un euro comprará menos que hoy. El dato que de verdad te interesa es el que descuenta la <a href="{d('inflacion')}">inflación</a>.</p>
<h2>Cómo está hecho el cálculo</h2><p>Pasamos la rentabilidad anual a mensual y añadimos tu aportación al final de cada mes. No resta impuestos ni <a href="{u('calculadoras/comisiones/')}">comisiones</a>.</p>"""),
        "hipoteca": (
            [("p", "Lo que te queda por pagar (€)", "150000"), ("n", "Años que te quedan", "25"), ("e", "Euríbor (%)", "3,33"), ("d", "Diferencial (%)", "0,75")],
            "Mira en tu recibo lo que debes y en tu escritura el diferencial. Hemos puesto de ejemplo un euríbor del 3,33 %, la media provisional de diciembre de 2026. Cámbialo por el del mes que diga tu contrato.",
            f"""<h2>Cuánto se paga por 150.000 €</h2><table><thead><tr><th>Interés</th><th>15 años</th><th>20 años</th><th>25 años</th><th>30 años</th></tr></thead><tbody>{t2}</tbody></table>
<h2>Cómo se revisa la cuota</h2><p>Cada seis o doce meses el banco suma el euríbor de referencia y tu diferencial, y calcula la cuota nueva con lo que te queda por pagar. Si el euríbor está por debajo del de tu última revisión, pagarás menos, y si está por encima, más.</p>
<h2>Cómo está hecho el cálculo</h2><p>Es el sistema francés, el normal en España, con una cuota igual todos los meses mientras no cambie el tipo. No incluye seguros ni otros productos del banco. Tienes la explicación completa en <a href="{d('hipoteca-variable')}">H de hipoteca variable</a>.</p>"""),
        "comisiones": (
            [("p", "Empiezas con (€)", "10000"), ("a", "Añades cada mes (€)", "0"), ("r", "Rentabilidad al año, antes de comisiones (%)", "5"), ("n", "Años", "30"), ("x", "Comisión del fondo barato (%)", "0,2"), ("y", "Comisión del fondo caro (%)", "1,5")],
            "Compara dos fondos que invierten en lo mismo y cobran distinto. El dato que buscas en la ficha son los gastos corrientes.",
            f"""<h2>Cómo quedan 10.000 € al 5 %</h2><table><thead><tr><th>Comisión al año</th><th>10 años</th><th>20 años</th><th>30 años</th></tr></thead><tbody>{t3}</tbody></table>
<h2>Por qué se nota tanto</h2><p>La comisión no se cobra sobre lo que ganas, sino sobre todo lo que tienes, y todos los años. Lo que se va hoy tampoco crece mañana.</p>
<h2>Dónde encontrar la comisión de tu fondo</h2><p>En el documento de datos fundamentales, el <a href="{d('kid')}">KID</a>, en el apartado de costes. Tu banco está obligado a dártelo antes de vendértelo.</p>
<h2>Cómo está hecho el cálculo</h2><p>Restamos la comisión a la rentabilidad de cada año y suponemos que las dos son siempre iguales. Sirve para comparar, no para adivinar lo que tendrás.</p>"""),
    }
    for k, (campos, intro, texto) in P.items():
        nombre, sub = CALC[k]
        ruta = f"calculadoras/{k}/"
        mig = [("Portada", ""), ("Calculadoras", "calculadoras/"), (nombre, ruta)]
        otras = "".join(f'<li><a href="{u("calculadoras/" + o + "/")}">{esc(CALC[o][0])}</a></li>' for o in CALC if o != k)
        body = f"""<div class="w">
{crumbs_html(mig)}
<header class="ph"><h1>{esc(nombre)}</h1><p>{esc(intro)}</p></header>
<div class="calc"><form data-calc="{k}">{''.join(campo(*c) for c in campos)}</form><div class="res" id="res" aria-live="polite"><p>Activa JavaScript para ver el resultado. Más abajo tienes una tabla con ejemplos.</p></div></div>
{ad()}
</div><div class="w n txt body">{texto}
<p class="note">Son cálculos orientativos y no una recomendación. No guardamos lo que escribes, todo se calcula en tu móvil u ordenador.</p>
<h2>Otras calculadoras</h2><ul class="chips">{otras}</ul></div>
<div class="w n" style="margin-top:44px">{cta_box()}</div>
<script src="{u('assets/calc.js')}?v={CSS_V}" defer></script>"""
        page(ruta, nombre, cut(f"{sub}. Gratis, sin registro y con ejemplos en euros.", 155), body, nav="calculadoras",
             image="assets/og-calculadoras.png", lastmod=S["diccionario_fecha"],
             jsonld=[org(), crumbs_ld(mig), {"@type": "WebApplication", "name": nombre, "url": absu(ruta), "applicationCategory": "FinanceApplication",
                                            "operatingSystem": "Web", "inLanguage": "es-ES", "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"}}])
    body = f"""<div class="w"><header class="ph"><h1>Calculadoras</h1><p>Tres cuentas que conviene hacer antes de mover el dinero. Sin registro.</p></header>
<div class="calcs">{calc_cards()}</div><div style="margin-top:60px">{cta_box()}</div></div>"""
    page("calculadoras/", "Calculadoras de ahorro, hipoteca y comisiones", "Calcula el interés compuesto, la cuota de tu hipoteca variable y lo que te cuestan las comisiones de un fondo.",
         body, nav="calculadoras", image="assets/og-calculadoras.png", lastmod=S["diccionario_fecha"], jsonld=[org()])


def calc_cards():
    corto = {"interes-compuesto": "Interés compuesto", "hipoteca": "Hipoteca variable", "comisiones": "Comisiones de un fondo"}
    return "".join(f'<a href="{u("calculadoras/" + k + "/")}"><h3>{corto[k]}</h3><p>{esc(s)}</p></a>' for k, (_, s) in CALC.items())


def build_briefs(briefs, terms):
    term_by = {t["brief"]["date"]: t for t in terms}
    for i, b in enumerate(briefs):
        d, secs = b["d"], []
        for k, p in enumerate(b["posts"]):
            label = p["label"] or ("La historia del día" if k == 0 else "")
            parts = [x.strip() for x in label.split("·")]
            corto = parts[1] if parts[0].upper().startswith("EN CONTEXTO") and len(parts) > 1 else sentence_case(parts[0])
            t = sentence_case(p["headline"], p["body"]) if p["headline"] else corto
            secs.append(f'<section class="item"><div class="k1"><span class="tag p">{esc(corto)}</span></div><h2>{esc(t)}</h2>'
                        f'<div class="body">{paragraphs(p["body"])}</div></section>')
            if k == 3:
                secs.append(ad())
        old, new = (briefs[i + 1] if i + 1 < len(briefs) else None), (briefs[i - 1] if i else None)
        fecha = f"{d.day} de {MESES[d.month - 1]} de {d.year}"
        mig = [("Portada", ""), ("Resúmenes", "brief/"), (fecha_corta(d), b["path"])]
        pub = dt.datetime.combine(d, dt.time(8, 45), TZ).isoformat()
        body = f"""<div class="w n">
{crumbs_html(mig)}
<header class="ph"><h1>{esc(b['headline_txt'])}</h1><p>El resumen de mercados del {fecha_larga(d)}.</p></header>
{''.join(secs)}
<nav class="pg" aria-label="Otros resúmenes">{f'<a class="btn k s" href="{u(old["path"])}">{fecha_corta(old["d"])}</a>' if old else '<span></span>'}{f'<a class="btn k s" href="{u(new["path"])}">{fecha_corta(new["d"])}</a>' if new else ''}</nav>
{cta_box()}
</div>"""
        ld = [{"@type": "NewsArticle", "headline": cut(b["headline_txt"], 110), "description": b["desc"], "datePublished": pub, "dateModified": pub,
               "inLanguage": "es-ES", "mainEntityOfPage": absu(b["path"]), "image": [absu("assets/og.png")],
               "author": {"@id": absu("#org")}, "publisher": {"@id": absu("#org")}}, org(), crumbs_ld(mig)]
        page(b["path"], f"{cut(b['headline_txt'], 58)} ({fecha_corta(d)})", b["desc"], body, og_type="article", jsonld=ld, lastmod=b["date"], pub=pub)
    lis = "".join(f'<li><a href="{u(b["path"])}"><time datetime="{b["date"]}">{b["d"].day} {MES_CORTO[b["d"].month - 1]}</time><span><b>{esc(b["headline_txt"])}</b></span></a></li>' for b in briefs)
    body = f"""<div class="w n"><header class="ph"><h1>Resúmenes de mercados</h1><p>La historia del día, un concepto y el contexto, en ocho puntos.</p></header>
<ul class="ls">{lis}</ul>{cta_box()}</div>"""
    page("brief/", "Resúmenes de mercados", "Resúmenes de bolsa y economía en ocho puntos, con la historia del día, un concepto y el contexto.", body, jsonld=[org()])


def build_old_terms(terms):
    """Los conceptos que salieron en los resúmenes. Son cortos y dependen de la noticia de ese día, así que no se indexan."""
    for t in terms:
        p, b = t["post"], t["brief"]
        mig = [("Portada", ""), ("Diccionario", "diccionario/"), (t["bare"], t["path"])]
        body = f"""<div class="w n">{crumbs_html(mig)}
<article><header class="ph"><h1>{esc(t['bare'])}</h1><p class="meta">Salió en el resumen del {fecha_larga(b['d'])}</p></header>
<div class="body">{paragraphs(p['body'])}</div><p><a class="more" href="{u(b['path'])}">Leer el resumen de ese día</a></p></article>
<section class="b"><div class="bh"><h2>El diccionario completo</h2></div>{abecedario()}</section>{cta_box()}</div>"""
        page(t["path"], t["bare"], t["desc"], body, nav="diccionario", noindex=True)


def build_home(news, briefs):
    hoy = news[0]["dt"].date() if news else dt.datetime.now(TZ).date()
    n0, resto = (news[0], news[1:7]) if news else (None, [])
    del_dia = [n for n in news if n["dt"].date() == hoy]
    lead = ""
    if n0:
        z = f'<svg class="bigz" aria-hidden="true" viewBox="380 100 390 485"><path fill="#fff" d="{_poly(LOGO["z"])}"/></svg>'
        side = "".join(f'<li><a href="{u(n["path"])}"><time datetime="{n["dt"].isoformat()}">'
                       + (f"{n['dt']:%H:%M}" if n["dt"].date() == hoy else f"{n['dt'].day} {MES_CORTO[n['dt'].month - 1]}")
                       + f'</time><span><b>{esc(n["clean_title"])}</b></span></a></li>' for n in resto[:5])
        lead = f"""<section class="lead" aria-label="Lo último"><a href="{u(n0['path'])}">{z}<span class="k1"><span class="tag">{esc(n0['cat_label'])}</span><time datetime="{n0['dt'].isoformat()}">{n0['dt']:%H:%M}</time></span>
<div><h2>{esc(n0['clean_title'])}</h2><p>{esc(cut(plain(n0['body_html']), 190))}</p></div></a>
<div class="side"><h2>Justo antes</h2><ul class="ls">{side}</ul></div></section>"""
    usadas = {id(n) for n in news[:6]}
    cols = ""
    for titulo, cats in (("Economía y bancos centrales", ("macro", "bancos_centrales")), ("Empresas", ("empresas",)), ("Materias primas y geopolítica", ("materias_primas", "geopolitica"))):
        it = [n for n in news if n["category"] in cats and id(n) not in usadas][:4]
        cols += f'<div><h3><a href="{u(cat_path(cats[0]))}">{titulo}</a></h3>{lista(it, True)}</div>'
    reales = [w for w in DICCIONARIO if w["c"]]
    w = reales[hoy.toordinal() % len(reales)]      # cada día una letra
    cuantas = f"{len(del_dia)} noticias" if len(del_dia) != 1 else "Una noticia"
    emp = "".join(f'<li><a href="{u(emp_path(t))}">{esc(EMPRESAS[t]["nombre"])}</a></li>' for t in EMP_OK[:14])
    body = f"""<div class="w">
<div class="hoyh"><h1>Noticias de bolsa y economía</h1><p>{fecha_larga(hoy).capitalize()}. {cuantas}.</p></div>
{lead}
<section class="b"><div class="bh"><h2>Por temas</h2><a class="more" href="{u('noticias/')}">Toda la última hora</a></div><div class="cols3">{cols}</div></section>
{ad('adsense_slot_list')}
<section class="b dic"><a class="word" href="{u(dic_path(w))}"><div class="L">{letra(w['l'], ROJO)}</div><div><h3>{w['l']} de {esc(w['t'][:1].lower() + w['t'][1:] if not w['t'][:2].isupper() and w['t'] not in ('Nasdaq', 'Letras del Tesoro') else w['t'])}</h3><p style="margin-top:8px">{esc(w['r'])}</p></div></a>
<div class="abc"><h2>Invertir, de la A a la Z</h2>{abecedario(w['l'])}</div></section>
<section class="b"><div class="bh"><h2>Haz tus cuentas</h2></div><div class="calcs">{calc_cards()}</div></section>
<section class="b"><div class="bh"><h2>Empresas que seguimos</h2><a class="more" href="{u('empresa/')}">Ver todas</a></div><ul class="chips">{emp}</ul></section>
<section class="b">{cta_box('Las noticias, en tu móvil', 'Únete a ' + S['telegram_handle'] + ' y te llegan en cuanto salen. Es gratis y no hay que dar ningún dato.', 'h2')}</section>
</div>"""
    ld = [{"@type": "WebSite", "@id": absu("#web"), "name": S["name"], "alternateName": "AZ Inversión", "url": absu(), "inLanguage": "es-ES", "publisher": {"@id": absu("#org")}}, org()]
    page("", "AZ News: noticias de bolsa y economía al momento",
         "Noticias de bolsa, economía y empresas en español, contadas en un párrafo. Con diccionario de inversión y calculadoras.",
         body, jsonld=ld, lastmod=news[0]["dt"].isoformat() if news else None)


def build_legal():
    contacto = (f'escribiendo a <a href="mailto:{esc(S["email"])}">{esc(S["email"])}</a>' if S.get("email")
                else f'a través del canal de Telegram <a href="{esc(S["telegram_url"])}">{esc(S["telegram_handle"])}</a>')
    nif = f", con NIF {esc(S['nif'])}" if S.get("nif") else ""
    ads = bool(S.get("adsense_client"))
    cookies = """<p>Este sitio muestra anuncios de Google AdSense. Google y sus socios usan cookies para mostrar anuncios y medir su rendimiento, y solo las usan para anuncios personalizados si das tu consentimiento en el aviso de cookies. Puedes cambiar tu elección cuando quieras desde ese aviso o en la <a href="https://adssettings.google.com" rel="noopener" target="_blank">configuración de anuncios de Google</a>. Más información en <a href="https://policies.google.com/technologies/partner-sites" rel="noopener" target="_blank">cómo usa Google los datos de los sitios asociados</a>.</p>""" if ads else "<p>Ahora mismo esta web no usa cookies, ni propias ni de terceros. No hay anuncios ni herramientas de medición. Si eso cambia, lo contaremos aquí y te pediremos permiso antes.</p>"
    pages = {
        "sobre/": ("Quiénes somos y cómo trabajamos", "Qué es AZ News, cómo elegimos las noticias y qué parte hace la inteligencia artificial.", f"""
<p>{esc(S['name'])} es el canal de noticias de AZ Consulting. Contamos lo que mueve los mercados para que cualquiera entienda qué pasa con su dinero, sin tener que leerse diez periódicos.</p>
<h2>Cómo elegimos las noticias</h2>
<p>Un programa nuestro lee durante el día los titulares de medios económicos como CNBC, MarketWatch, Expansión, Cinco Días, Europa Press, Nikkei Asia o Investing. A cada noticia le pone una nota según a cuánto mercado afecta, lo inesperada que es, el tamaño de las cifras y si ya está moviendo precios. Solo pasan las que superan un listón alto.</p>
<h2>Qué hace la inteligencia artificial</h2>
<p>La selección y la redacción de las noticias son automáticas y las hace una inteligencia artificial a partir de lo que publican esos medios. Se publican sin que una persona las revise una por una. Hay filtros que comprueban monedas, récords y otros datos con la fuente, pero puede colarse algún error.</p>
<p>El diccionario y las calculadoras también se han preparado con ayuda de inteligencia artificial, y sus cuentas están comprobadas.</p>
<h2>Si ves un error</h2>
<p>Dínoslo {contacto} y lo corregimos. Antes de tomar una decisión con tu dinero, contrasta el dato con la fuente original.</p>
<h2>Lo que no hacemos</h2>
<p>No damos asesoramiento financiero ni recomendamos comprar o vender nada. Todo lo que ves aquí es información general.</p>"""),
        "aviso-legal/": ("Aviso legal", "Información legal de la web de AZ News.", f"""
<p>En cumplimiento de la Ley 34/2002, de servicios de la sociedad de la información y de comercio electrónico (LSSI-CE), se informa de que este sitio web es titularidad de {esc(S['titular'])}{nif}. Contacto {contacto}.</p>
<h2>Objeto</h2><p>Este sitio ofrece noticias y contenidos divulgativos sobre economía, bolsa y finanzas, con fines exclusivamente informativos.</p>
<h2>Sin asesoramiento financiero</h2><p>Nada de lo publicado constituye asesoramiento en materia de inversión, recomendación personalizada ni oferta o solicitud de compra o venta de instrumentos financieros. Las decisiones de inversión son responsabilidad de quien las toma. Las rentabilidades pasadas no garantizan rentabilidades futuras.</p>
<h2>Exactitud de la información</h2><p>Las noticias se redactan de forma automática a partir de otros medios y pueden contener errores o quedar desactualizadas. Contrasta los datos con la fuente original antes de usarlos.</p>
<h2>Propiedad intelectual</h2><p>El diseño, los textos y los gráficos de {esc(S['name'])} son de elaboración propia. Las marcas y nombres de empresas citados pertenecen a sus titulares. La tipografía es Barlow, con licencia SIL Open Font.</p>
<h2>Enlaces</h2><p>Este sitio puede enlazar a páginas de terceros, sobre cuyos contenidos no tenemos control.</p>"""),
        "privacidad/": ("Privacidad y cookies", "Qué datos trata AZ News y qué cookies usa.", f"""
<p>Responsable del tratamiento, {esc(S['titular'])}{nif}. Contacto {contacto}.</p>
<h2>Qué datos tratamos</h2><p>No pedimos registro ni tenemos formularios que envíen datos. Lo que escribes en las calculadoras no sale de tu dispositivo. El alojamiento, GitHub Pages, registra datos técnicos de las visitas, como la dirección IP, por seguridad.</p>
<h2>Cookies</h2>{cookies}
<h2>Telegram</h2><p>Si te unes al canal, el tratamiento de tus datos se rige por la política de privacidad de Telegram.</p>
<h2>Tus derechos</h2><p>Puedes ejercer tus derechos de acceso, rectificación, supresión, oposición, limitación y portabilidad {contacto}, y reclamar ante la Agencia Española de Protección de Datos (aepd.es).</p>"""),
    }
    for path, (title, desc, h) in pages.items():
        page(path, title, desc, f'<div class="w n"><header class="ph"><h1>{esc(title)}</h1></header><div class="body txt">{h}</div></div>',
             noindex=path != "sobre/", jsonld=[org()])
    page("404.html", "Página no encontrada", "Esta página no existe.",
         f'<div class="w n"><header class="ph"><h1>Esta página no existe</h1><p>Puede que la dirección esté mal escrita o que hayamos quitado la noticia.</p></header><p><a class="btn" href="{u()}">Ir a la portada</a></p><section class="b">{abecedario()}</section></div>', noindex=True)


def redirige(vieja, nueva):
    """Direcciones antiguas que ya no existen."""
    write(os.path.join(vieja, "index.html"), f'<!doctype html><html lang="es"><meta charset="utf-8"><title>Redirigiendo</title><meta name="robots" content="noindex"><link rel="canonical" href="{absu(nueva)}"><meta http-equiv="refresh" content="0;url={u(nueva)}"><a href="{u(nueva)}">Seguir</a>')


def build_feeds(news, briefs):
    sm = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, lastmod in indexables:
        sm.append(f"<url><loc>{esc(absu(path))}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "") + "</url>")
    write("sitemap.xml", "\n".join(sm + ["</urlset>"]) + "\n")

    rss = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
           f"<title>{esc(S['name'])}</title><link>{absu()}</link><description>{esc(S['tagline'])}</description><language>es-es</language>"
           f'<atom:link href="{absu("feed.xml")}" rel="self" type="application/rss+xml"/>']
    for n in news[:40]:
        rss.append(f"<item><title>{esc(n['clean_title'])}</title><link>{absu(n['path'])}</link><guid>{absu(n['path'])}</guid>"
                   f"<pubDate>{format_datetime(n['dt'])}</pubDate><description>{esc(n['desc'])}</description></item>")
    write("feed.xml", "\n".join(rss + ["</channel></rss>"]) + "\n")
    write("robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {absu('sitemap.xml')}\n")
    if S.get("adsense_client"):
        write("ads.txt", f"google.com, {S['adsense_client'].replace('ca-', '')}, DIRECT, f08c47fec0942fa0\n")
    write(".nojekyll", "")
    if S.get("custom_domain"):
        write("CNAME", S["custom_domain"].strip("/") + "\n")


def prune():
    """Borra de la salida lo que ya no genera ninguna fuente."""
    for dirpath, _, files in os.walk(OUT, topdown=False):
        for f in files:
            p = os.path.normpath(os.path.join(dirpath, f))
            if p not in written:
                os.remove(p)
        if dirpath != OUT and not os.listdir(dirpath):
            os.rmdir(dirpath)


EMP_OK, CSS_V = [], ""


def main():
    global EMP_OK, CSS_V
    os.makedirs(OUT, exist_ok=True)
    h = hashlib.sha1()
    for f in ("style.css", "calc.js"):
        with open(os.path.join(WEB, "static", f), "rb") as fh:
            h.update(fh.read())
    CSS_V = h.hexdigest()[:8]
    news, briefs = load_news(), load_briefs()
    terms = glossary_from(briefs)
    cuenta = {t: sum(t in n["emp"] for n in news) for t in EMPRESAS}
    EMP_OK = sorted((t for t in EMPRESAS if cuenta[t] >= MIN_EMPRESA), key=lambda t: -cuenta[t])
    build_assets()
    build_home(news, briefs)
    build_news_lists(news, briefs)
    build_companies(news)
    build_dictionary(terms, news)
    build_calcs()
    build_briefs(briefs, terms)
    build_old_terms(terms)
    build_news_pages(news, None)
    build_legal()
    redirige("glosario/", "diccionario/")
    build_feeds(news, briefs)
    prune()
    print(f"web: {len(news)} noticias, {len(EMP_OK)} empresas, {len(briefs)} resúmenes, {len(indexables)} páginas para Google, {len(written)} ficheros")


if __name__ == "__main__":
    main()
