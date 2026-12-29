"""Radar de canales de Telegram.

Lee la página pública de otros canales (t.me/s/...) solo para enterarse de qué está pasando.
Su texto NUNCA se manda al modelo ni se publica: por cada aviso se busca la misma noticia en
medios (los feeds o Google News) y son esos titulares los que pasan a ser candidatas.
Un aviso que no confirma ningún medio se descarta."""
import datetime as dt
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

import requests
from lxml import html as LH

PROMO = re.compile(r"(?i)(suscr[ií]b|\bapp\b|descuento|\bsorteo|premium|\bvip\b|en directo|youtube|"
                   r"reg[ií]strate|c[oó]digo|\bcurso|webinar|referid|feliz navidad|feliz a[nñ]o)")
SIMBOLOS = re.compile(r"[^\w\s%$€.,\-]", re.U)


def primera_linea(texto):
    """Titular del aviso: la primera línea con contenido, sin emojis."""
    for ln in (texto or "").split("\n"):
        ln = re.sub(r"\s+", " ", SIMBOLOS.sub(" ", ln)).strip(" .,-")
        if len(ln) >= 20:
            return ln[:180]
    return ""


def leer_html(contenido, canal):
    if isinstance(contenido, bytes):
        contenido = contenido.decode("utf-8", "replace")   # si no, lxml rompe las tildes
    avisos = []
    for m in LH.fromstring(contenido).xpath("//div[contains(concat(' ',@class,' '),' tgme_widget_message ')]"):
        if m.xpath(".//*[contains(@class,'tgme_widget_message_forwarded_from')]"):
            continue
        cuerpo = m.xpath(".//div[contains(concat(' ',@class,' '),' js-message_text ')]")
        fecha = m.xpath(".//time[@datetime]/@datetime")
        if not cuerpo or not fecha:
            continue
        for br in cuerpo[0].xpath(".//br"):
            br.tail = "\n" + (br.tail or "")
        texto = cuerpo[0].text_content()
        titulo = primera_linea(texto)
        if not titulo or PROMO.search(texto):
            continue
        avisos.append({"canal": canal, "id": m.get("data-post", ""), "title": titulo,
                       "ts": dt.datetime.fromisoformat(fecha[-1]).timestamp()})
    return avisos


def leer_canal(canal, ua):
    try:
        r = requests.get(f"https://t.me/s/{canal}", headers=ua, timeout=15)
        r.raise_for_status()
        return canal, leer_html(r.content, canal), "ok"
    except Exception as exc:
        return canal, [], f"error {type(exc).__name__}"


def consulta(titulo, stop):
    """Palabras más útiles del aviso para buscarlo: nombres propios y cifras primero."""
    pal = [p.strip(".,") for p in re.findall(r"[\w.,%]+", titulo) if p.strip(".,")]
    fuertes = [p for p in pal if (p[0].isupper() or p[0].isdigit()) and len(p) > 1 and p.lower() not in stop]
    otras = [p for p in pal if p not in fuertes and len(p) >= 5 and p.lower() not in stop]
    vistas, out = set(), []
    for p in fuertes[:4] + otras:
        if p.lower() not in vistas:
            vistas.add(p.lower())
            out.append(p)
    return " ".join(out[:5])


def confirmar(avisos, cands, cfg, fetch_feed, same_story, stop):
    """Marca con c['radar'] las candidatas que coinciden con un aviso y añade las de Google News.
    Devuelve (candidatas nuevas, avisos confirmados, avisos descartados)."""
    horas = int(cfg.get("buscar_horas", 12))

    def marca(c, canal):
        c["radar"] = sorted(set(c.get("radar", [])) | {canal})

    pendientes = []
    for a in avisos:
        iguales = [c for c in cands if same_story(a, c)[0]]
        for c in iguales:
            marca(c, a["canal"])
        if not iguales:
            pendientes.append(a)
    pendientes = sorted(pendientes, key=lambda a: -a["ts"])[: int(cfg.get("max_busquedas", 12))]

    def buscar(a):
        q = consulta(a["title"], stop)
        if len(q.split()) < 3:
            return a, []
        url = f"https://news.google.com/rss/search?q={quote_plus(q + f' when:{horas}h')}&hl=es&gl=ES&ceid=ES:es"
        _, its, _ = fetch_feed({"name": "Google News", "url": url})
        return a, [i for i in its if same_story(a, i)[0]][: int(cfg.get("max_por_aviso", 3))]

    nuevas, claves, sin = [], {c["key"] for c in cands}, []
    with ThreadPoolExecutor(6) as ex:
        for a, its in ex.map(buscar, pendientes):
            if not its:
                sin.append(a)
            for i in its:
                if i["key"] in claves:
                    for c in cands + nuevas:
                        if c["key"] == i["key"]:
                            marca(c, a["canal"])
                    continue
                claves.add(i["key"])
                marca(i, a["canal"])
                nuevas.append(i)
    return nuevas, len(avisos) - len(sin), sin
