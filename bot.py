#!/usr/bin/env python3
"""AZ Inversión · Alertas Bursátiles

Lee feeds de medios financieros, deja que Gemini (capa gratuita) elija las
noticias que importan y las redacte en formato flash AZ, y las publica en el
canal de Telegram con el bot. Pensado para ejecutarse cada 15 min en GitHub
Actions. Coste 0: si la cuota gratuita se agota, la llamada falla y no se cobra.

Variables de entorno
  TELEGRAM_BOT_TOKEN  token del bot (secreto)
  GEMINI_API_KEY      clave de Google AI Studio SIN facturación (secreto)
  MODE                normal | test | dry
"""
import calendar
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import feedparser

import radar
import tarjeta
import verifica
from web import store as web_store
import requests

try:
    import trafilatura
except ImportError:  # el bot funciona igual, solo con los resúmenes del feed
    trafilatura = None

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, "config.json"), encoding="utf-8") as fh:
    CFG = json.load(fh)
with open(os.path.join(BASE, "prompt.md"), encoding="utf-8") as fh:
    SYSTEM_PROMPT = fh.read()
STATE_PATH = os.path.join(BASE, "state.json")
PRUEBA_DIR = os.path.join(BASE, "prueba_out")   # lo que deja el modo dry para revisarlo
CARTERA = CFG.get("cartera") or {}
RADAR = CFG.get("radar") or {}

TZ_ES = ZoneInfo("Europe/Madrid")
TZ_PT = ZoneInfo("America/Los_Angeles")  # la cuota de Gemini se reinicia a medianoche del Pacífico
UA = {"User-Agent": "Mozilla/5.0 (compatible; AZInversionBot/1.0; +https://t.me/AZ_Inversion)"}

MODE = os.environ.get("MODE", "normal").strip().lower() or "normal"
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or CFG["telegram_chat"]
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "").strip()
PIXABAY_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()

FALLBACK_IMAGE = {  # búsqueda de reserva por categoría si la del modelo no da resultados
    "macro": "economy finance charts", "bancos_centrales": "central bank building",
    "geopolitica": "world map globe", "materias_primas": "oil barrels industry",
    "empresas": "business district skyscrapers", "cripto": "bitcoin coins",
    "mercados": "stock market trading screen",
}

BANNED = [
    "el matiz", "lo importante", "aquí está lo interesante", "aqui esta lo interesante",
    "el mercado parece estar diciendo", "el mercado no parece", "es una señal bastante clara",
    "tiene más fondo del que parece", "y aquí aparece el problema", "ojo,", "ojo ",
]
PHRASE_FIXES = [
    r"\b(y\s+)?el matiz (es que|está en que|está en|es)\s*",
    r"\bojo,?\s*",
    r"\blo importante (no es solo[^,.]*,\s*(sino\s*)?|es que\s*|aquí es que\s*)",
    r"\b(y\s+)?aquí está lo interesante,?\s*",
    r"\bde momento,\s*",
]
EMOJI = (r"(?:[\U0001F1E6-\U0001F1FF]{2}"
         r"|[\U0001F000-\U0001F1E5\U0001F200-\U0001FAFF☀-➿⬀-⯿₿]️?)")
LEAD_EMOJI = r"^\s*(" + EMOJI + r")\s*"
DEFAULT_EMOJI = {"macro": "📊", "bancos_centrales": "🏦", "geopolitica": "🌍", "materias_primas": "🛢",
                 "cripto": "₿", "mercados": "📈"}


def log(*args):
    print(*args, flush=True)


# ---------------------------------------------------------------- estado

def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as fh:
            st = json.load(fh)
    except Exception:
        st = {}
    st.setdefault("seen", {})        # clave noticia -> epoch
    st.setdefault("posted", [])      # [{d, t, title}]
    st.setdefault("calls", {})       # fecha PT -> {modelo: n}
    st.setdefault("exhausted", {})   # fecha PT -> [modelos sin cuota]
    st.setdefault("last_call", 0)
    st.setdefault("ultima_valoracion", 0)   # última pasada que llegó a valorar noticias
    st.setdefault("photos", [])      # ids de Pexels ya usados, para no repetir foto
    return st


def save_state(st):
    if MODE == "dry":
        return    # una prueba no puede dejar noticias marcadas como vistas
    now = time.time()
    st["seen"] = {k: v for k, v in st["seen"].items() if now - v < 3 * 86400}
    st["posted"] = st["posted"][-200:]
    st["photos"] = st["photos"][-400:]
    for key in ("calls", "exhausted"):
        st[key] = {d: st[key][d] for d in sorted(st[key])[-3:]}
    with open(STATE_PATH, "w", encoding="utf-8") as fh:
        json.dump(st, fh, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- fuentes

def clean(text, limit):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return text[:limit]


def news_key(title):
    t = re.sub(r"\s+-\s+[^-]{2,40}$", "", title.lower())  # quita " - Medio" de Google News
    t = re.sub(r"\W+", " ", t).strip()
    return hashlib.sha1(t[:140].encode()).hexdigest()[:16]


def fetch_feed(feed):
    try:
        r = requests.get(feed["url"], headers=UA, timeout=15)
        r.raise_for_status()
        parsed = feedparser.parse(r.content)
    except Exception as exc:
        return feed["name"], [], f"error {type(exc).__name__}"
    items = []
    now = time.time()
    for e in parsed.entries[:40]:
        title = clean(e.get("title"), 300)
        if not title:
            continue
        ts = None
        for k in ("published_parsed", "updated_parsed"):
            if e.get(k):
                ts = calendar.timegm(e[k])
                break
        if ts is None or ts > now + 600:
            ts = now  # sin fecha fiable, se trata como recién visto (luego queda deduplicado)
        items.append({
            "source": feed["name"],
            "title": title,
            "summary": clean(e.get("summary") or e.get("description"), 500),
            "link": e.get("link", ""),
            "ts": ts,
            "key": news_key(title),
        })
    return feed["name"], items, "ok"


def article_text(url):
    if not trafilatura or not url or "news.google.com" in url:
        return ""
    try:
        r = requests.get(url, headers=UA, timeout=8)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return ""
        txt = trafilatura.extract(r.text, include_comments=False, include_tables=False) or ""
        return re.sub(r"\s+", " ", txt)[: CFG["article_chars"]]
    except Exception:
        return ""


# ---------------------------------------------------------------- cartera

def _cartera_matchers():
    """Por cada empresa de la cartera, una expresión que la detecta en un titular."""
    out = []
    for co in CARTERA.get("companies", []):
        pats = [r"\$" + re.escape(co["ticker"]) + r"(?![A-Za-z0-9])"]
        pats += [r"(?i:(?<![A-Za-z0-9])" + re.escape(a) + r"(?![A-Za-z0-9]))" for a in co.get("aliases", [])]
        pats += [r"(?<![A-Za-z0-9$])" + re.escape(c) + r"(?![A-Za-z0-9])" for c in co.get("codes", [])]
        out.append((co["ticker"], re.compile("|".join(pats))))
    return out


CARTERA_RE = _cartera_matchers()


def holdings_in(text):
    """Tickers de la cartera que aparecen en un texto."""
    return [t for t, rx in CARTERA_RE if rx.search(text or "")]


def cartera_feeds():
    """Feeds de Google News con las empresas de la cartera, para no depender de que salgan en los medios generales."""
    from urllib.parse import quote_plus
    hours = int(CARTERA.get("feed_hours", 6))
    groups = {"en": [], "es": []}
    singles = []
    for co in CARTERA.get("companies", []):
        if not co.get("q"):
            continue
        lang = co.get("lang", "en")
        (singles if co.get("propio") else groups.setdefault(lang, [])).append((lang, [co]))
    feeds = []
    chunks = list(singles)
    for lang, items in groups.items():
        cos = [c for _, cs in items for c in cs]
        chunks += [(lang, cos[i:i + 3]) for i in range(0, len(cos), 3)]
    for lang, cos in chunks:
        q = "(" + " OR ".join(c["q"] for c in cos) + f") when:{hours}h"
        loc = "hl=es&gl=ES&ceid=ES:es" if lang == "es" else "hl=en-US&gl=US&ceid=US:en"
        feeds.append({"name": "Cartera " + ", ".join(c["ticker"] for c in cos),
                      "url": f"https://news.google.com/rss/search?q={quote_plus(q)}&{loc}"})
    return feeds


def post_holdings(post, cands):
    """Tickers de la cartera de una propuesta. El titular tiene que nombrar la empresa y alguna de sus
    fuentes tiene que ser una candidata de esa empresa, así no basta con que el modelo lo diga."""
    title = (post.get("text") or "").strip().split("\n")[0]
    in_title = holdings_in(title)
    if not in_title:
        return []
    src = set()
    for i in post.get("ids") or []:
        try:
            src.update(cands[int(i)].get("cartera", []))
        except (ValueError, IndexError, TypeError):
            continue
    return [t for t in in_title if t in src]


# ---------------------------------------------------------------- Gemini

def extract_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text, strict=False)   # strict=False admite saltos de línea sin escapar dentro de textos
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0), strict=False) if m else None


def call_gemini(st, user_msg, system=None, max_tokens=8192, timeout=150):
    """Prueba los modelos en orden. Devuelve dict o None. Nunca hay coste: sin facturación, 429 = parar."""
    day = dt.datetime.now(TZ_PT).strftime("%Y-%m-%d")
    calls = st.setdefault("calls", {}).setdefault(day, {})
    exhausted = st.setdefault("exhausted", {}).setdefault(day, [])
    cap = int(CFG.get("max_calls_per_model_per_day") or 0)
    body = {
        "systemInstruction": {"parts": [{"text": system or SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
        "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json",
                             "maxOutputTokens": max_tokens},
    }
    for model in CFG["models"]:
        if model in exhausted or (cap and calls.get(model, 0) >= cap):
            continue
        for attempt in range(2):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                r = requests.post(url, json=body, timeout=timeout,
                                  headers={"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"})
            except requests.RequestException as exc:
                log(f"  {model}: error de red {type(exc).__name__}")
                break
            calls[model] = calls.get(model, 0) + 1
            st["last_call"] = time.time()
            if r.status_code == 200:
                data = r.json()
                parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                try:
                    parsed = extract_json(text)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    log(f"  modelo usado {model}")
                    return parsed
                fin = (data.get("candidates") or [{}])[0].get("finishReason")
                log(f"  {model}: respuesta sin JSON válido (fin {fin}, {len(text)} caracteres)")
                break
            msg = r.text[:400]
            if r.status_code == 429:
                if "PerDay" in msg or "per day" in msg.lower() or attempt == 1:
                    log(f"  {model}: cuota gratuita del día agotada, paso al siguiente")
                    exhausted.append(model)
                    break
                log(f"  {model}: límite por minuto, espero 40 s")
                time.sleep(40)
                continue
            if r.status_code in (500, 503) and attempt == 0:
                log(f"  {model}: saturado ({r.status_code}), espero 25 s y lo intento otra vez")
                time.sleep(25)
                continue
            if r.status_code in (400, 404) and ("not found" in msg.lower() or "not supported" in msg.lower()):
                log(f"  {model}: modelo no disponible, paso al siguiente")
                exhausted.append(model)
                break
            if r.status_code in (401, 403):
                log(f"  ERROR clave de Gemini rechazada ({r.status_code}). Revisa el secreto GEMINI_API_KEY. {msg}")
                return None
            log(f"  {model}: HTTP {r.status_code} {msg}")
            break
    return None


# ---------------------------------------------------------------- estilo AZ

NAMES = {  # códigos que el modelo a veces pone con $ en noticias que no son de acciones
    "BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "SPX": "S&P 500", "SPY": "S&P 500",
    "NDX": "Nasdaq 100", "QQQ": "Nasdaq 100", "DJI": "Dow Jones", "IBEX": "Ibex 35", "DAX": "DAX",
    "OIL": "El petróleo", "WTI": "WTI", "BRENT": "Brent", "GOLD": "El oro", "XAU": "El oro",
    "DXY": "El dólar", "EURUSD": "El euro", "USDJPY": "El yen",
}
# ---------------------------------------------------------------- no repetir

STOP = set("""de la el los las un una unos unas y o en por para con sin sobre tras ante entre hasta desde que se su
sus del al lo le les como mas pero este esta estos estas ese esa eso ya muy ha han hay ser son fue era sera tiene
tienen nuevo nueva nuevos nuevas durante segun mientras porque cuando donde hoy ayer otra otro the of and to in on
for with by at from as after over its his their new says said will would could than into about against amid while
sube baja cae suben bajan caen""".split())


# raíces (5 letras, sin tildes) que aparecen en casi todas las noticias de un mismo conflicto o mercado
CONTEXT_TOKENS = {"iran", "irani", "ormuz", "estre", "golfo", "petro", "crudo", "brent", "barri",
                  "trump", "rusia", "ucran", "israe", "china", "unido", "estad", "europ"}


def key_tokens(text):
    """Palabras clave normalizadas (sin tildes, sin palabras vacías, raíz de 5 letras) para comparar noticias."""
    t = re.sub(r"<[^>]+>|\*\*|\$", " ", text or "")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    out = set()
    for w in re.findall(r"[a-z0-9]+", t):
        if w in STOP:
            continue
        if w.isdigit():
            if len(w) >= 2:
                out.add(w)
        elif len(w) >= 4:
            out.add(w[:5])
    return out


def same_story(new, old):
    """True si dos noticias cuentan lo mismo. new y old son dicts con 'title' y 'tema'."""
    a_t, b_t = key_tokens(new.get("title")), key_tokens(old.get("title"))
    if a_t and b_t:
        shared = len(a_t & b_t)
        ratio = shared / min(len(a_t), len(b_t))
        # las palabras de contexto (Irán, Ormuz, petróleo...) salen en hechos distintos del mismo conflicto,
        # así que para darla por repetida hace falta al menos una palabra en común que no sea de contexto
        if not (a_t & b_t) - CONTEXT_TOKENS:
            shared = 0
        if ratio >= 0.5 and shared >= 2:
            return True, f"titular {ratio:.0%} igual"
        if shared >= 3 and ratio >= 0.3:
            return True, f"{shared} palabras clave en común"
    a_m, b_m = key_tokens(new.get("tema")), key_tokens(old.get("tema"))
    if len(a_m) >= 2 and len(b_m) >= 2:
        shared = len(a_m & b_m)
        if shared >= 3 or shared / min(len(a_m), len(b_m)) >= 0.75:
            return True, "mismo tema"
    return False, ""


def already_told(st, cand, hours):
    """Busca en lo publicado en las últimas horas una noticia con la misma historia."""
    limit = time.time() - hours * 3600
    for old in reversed(st["posted"]):
        if old.get("t", 0) < limit:
            break
        dup, why = same_story(cand, old)
        if dup:
            return old, why
    return None, ""


RUBRIC_MAX = {"alcance": 3, "sorpresa": 3, "magnitud": 2, "impacto": 2}


def rubric_score(post):
    """Suma la escala de importancia AZ. Cada criterio se limita a su máximo, así el modelo no puede inflarla."""
    pts = post.get("puntos")
    if not isinstance(pts, dict):
        return 0
    total = 0
    for key, top in RUBRIC_MAX.items():
        try:
            total += max(0, min(top, int(float(pts.get(key, 0)))))
        except (TypeError, ValueError):
            pass
    return total


PEGADAS = re.compile(r"\b([Ee]l|[Dd]el|[Ll]os)(metal(?:es)?|oro|petróleo|crudo|dólar|euro|mercado|índice|banco|Brent|Ibex)\b")


def lint(text, category=""):
    """Aplica las reglas de redacción que no se pueden dejar al azar. Devuelve texto o None."""
    t = (text or "").strip().replace("\r", "")
    if category and category != "empresas":
        # sin ticker si no es una acción, en el titular se quita entero y en el cuerpo se deja el nombre
        t = re.sub(r"\$([A-Z][A-Z0-9.]{0,9})\b", lambda m: NAMES.get(m.group(1), m.group(1)), t)
    t = t.replace("—", ",").replace("–", "-")
    t = re.sub(r"(\d{1,2}):(\d{2})", r"\1.\2", t)          # 15:30 -> 15.30
    t = re.sub(r"\s*:\s*", ", ", t)                         # sin dos puntos
    t = re.sub(r",\s*,", ",", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = PEGADAS.sub(r"\1 \2", t)                            # el modelo a veces escribe "Elmetal"

    parts = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    if len(parts) < 2:
        return None
    title, body = parts[0], " ".join(parts[1:])            # un solo párrafo
    title = re.sub(r"\*\*\s*,\s*", "** ", title)
    title = title.replace("**", "").strip("* ").strip()
    lead = re.match(LEAD_EMOJI, title)
    lead = lead.group(1) + " " if lead and not title.startswith("$") else ""
    title = re.sub(EMOJI, "", title)
    title = re.sub(r" {2,}", " ", title).strip(" ,.")
    if not title:
        return None
    if not lead and not title.startswith("$") and category and category != "empresas":
        lead = DEFAULT_EMOJI.get(category, "") + " " if DEFAULT_EMOJI.get(category) else ""
    title = f"**{lead}{title}**"

    # quita coletillas prohibidas; si no se pueden quitar limpiamente, cae la frase entera
    for pat in PHRASE_FIXES:
        body = re.sub(pat, "", body, flags=re.I)
    body = re.sub(r"\s+,", ",", re.sub(r",\s*,", ",", body))
    body = re.sub(r"(^|(?<!UU)(?<!EE)[.!?]\s+)([a-záéíóúñ])", lambda m: m.group(1) + m.group(2).upper(), body)
    sentences = re.split(r"(?<=[.!?])\s+", body)
    sentences = [s for s in sentences if not any(b in s.lower() for b in BANNED)]
    body = " ".join(sentences).strip()
    if len(body) < 40:
        return None

    # como mucho 2 negritas en el cuerpo
    count = 0

    def keep_two(m):
        nonlocal count
        count += 1
        return m.group(0) if count <= 2 else m.group(1)
    body = re.sub(r"\*\*(.+?)\*\*", keep_two, body)

    # como mucho 1 emoji, y sin punto antes del emoji final
    emojis = list(re.finditer(EMOJI, body))
    if len(emojis) > 1:
        last = emojis[-1].group(0)
        body = re.sub(EMOJI, "", body).rstrip()
        body = re.sub(r"\s+([.,])", r"\1", body) + " " + last
    body = re.sub(r"[.,;]\s*(" + EMOJI + r")\s*$", r" \1", body)
    body = re.sub(r" {2,}", " ", body).strip()
    return f"{title}\n\n{body}"


def _search_pixabay(q):
    r = requests.get("https://pixabay.com/api/", timeout=15,
                     params={"key": PIXABAY_KEY, "q": q[:100], "image_type": "photo",
                             "orientation": "horizontal", "safesearch": "true", "per_page": 30})
    if r.status_code != 200:
        log(f"  Pixabay HTTP {r.status_code}")
        return []
    return [("pixabay", h["id"], h["largeImageURL"], h.get("user")) for h in r.json().get("hits", [])]


def _search_pexels(q):
    r = requests.get("https://api.pexels.com/v1/search", timeout=15, headers={"Authorization": PEXELS_KEY},
                     params={"query": q, "per_page": 30, "orientation": "landscape"})
    if r.status_code != 200:
        log(f"  Pexels HTTP {r.status_code}")
        return []
    return [("pexels", p["id"], p["src"].get("large") or p["src"]["original"], p.get("photographer"))
            for p in r.json().get("photos", [])]


def find_photo(st, query, category):
    """Busca una foto libre relacionada con la noticia (Pixabay o Pexels) y la descarga.
    Devuelve los bytes de la imagen o None. Se descarga para no enlazar en caliente."""
    if not CFG.get("images", False):
        return None
    providers = [f for k, f in ((PIXABAY_KEY, _search_pixabay), (PEXELS_KEY, _search_pexels)) if k]
    if not providers:
        return None
    for q in [query, FALLBACK_IMAGE.get(category)]:
        if not q:
            continue
        for search in providers:
            try:
                results = search(q)
            except Exception as exc:
                log(f"  error buscando foto {type(exc).__name__}")
                continue
            for source, pid, url, author in results:
                key = f"{source}:{pid}"
                if key in st["photos"] or pid in st["photos"]:
                    continue
                try:
                    img = requests.get(url, headers=UA, timeout=20)
                except requests.RequestException:
                    continue
                if img.status_code == 200 and img.headers.get("content-type", "").startswith("image/") \
                        and len(img.content) < 9_000_000:
                    st["photos"].append(key)
                    log(f"  foto {source} '{q}' de {author}")
                    return img.content
    return None


def to_telegram_html(text):
    t = html.escape(text, quote=False)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t, flags=re.S)


SOURCE_NAMES = {
    "cnbc.com": "CNBC", "marketwatch.com": "MarketWatch", "seekingalpha.com": "Seeking Alpha",
    "asia.nikkei.com": "Nikkei Asia", "coindesk.com": "CoinDesk", "es.investing.com": "Investing.com",
    "expansion.com": "Expansión", "cincodias.elpais.com": "Cinco Días", "elpais.com": "El País",
    "europapress.es": "Europa Press", "reuters.com": "Reuters", "bloomberg.com": "Bloomberg",
    "ft.com": "Financial Times", "wsj.com": "WSJ", "eleconomista.es": "elEconomista",
    "finance.yahoo.com": "Yahoo Finance", "apnews.com": "AP", "bbc.com": "BBC", "elmundo.es": "El Mundo",
}


def source_link(post, cands):
    """Enlace directo a la noticia original (no Google News) y nombre del medio, o (None, None)."""
    from urllib.parse import urlparse
    for i in post.get("ids") or []:
        try:
            c = cands[int(i)]
        except (ValueError, IndexError, TypeError):
            continue
        url = c.get("link") or ""
        if not url.startswith("http") or "news.google.com" in url:
            continue
        host = urlparse(url).netloc.lower().removeprefix("www.")
        name = next((v for k, v in SOURCE_NAMES.items() if host == k or host.endswith("." + k)), None)
        return url, name or host
    return None, None


MONEDAS = {"euros": (r"€|\beuros?\b", r"€|\beur\b|\beuros?\b"),
           "dólares": (r"\bd[óo]lar|\$\s?\d|\d\s?\$|M\$", r"\$\s?\d|\d\s?\$|\busd\b|\bd[óo]lar|\bdollar|US\$|M\$"),
           "libras": (r"£|\blibras?\b", r"£|\bgbp\b|\blibras?\b|\bpounds?\b|\bsterling\b|\d+p\b"),
           "yenes": (r"¥|\byenes\b", r"¥|\bjpy\b|\byen"),
           "yuanes": (r"\byuanes\b", r"\byuan|\brmb\b|\bcny\b|\brenminbi\b")}


def moneda_inventada(text, post, cands):
    """Moneda que sale en el texto pero no en las fuentes de la noticia, o None. Con solo un titular
    delante, el modelo a veces completa '7.000 millones' con la moneda que le parece."""
    fuentes = []
    for i in post.get("ids") or []:
        try:
            c = cands[int(i)]
        except (ValueError, IndexError, TypeError):
            continue
        fuentes += [c.get("title", ""), c.get("summary", ""), c.get("text", "")]
    fuente = " ".join(fuentes)
    for nombre, (en_texto, en_fuente) in MONEDAS.items():
        if re.search(en_texto, text, re.I) and not re.search(en_fuente, fuente, re.I):
            return nombre
    return None


def acorta(text, tope=1000):
    """Telegram admite 1024 caracteres cuando el mensaje lleva GIF. Si se pasa, quita las últimas frases."""
    title, _, body = text.partition("\n\n")
    frases = re.split(r"(?<=[.!?])\s+", body)
    while len(frases) > 1 and len(f"{title}\n\n{' '.join(frases)}".replace("**", "")) > tope:
        frases.pop()
    return f"{title}\n\n{' '.join(frases)}"


def _telegram(metodo, **kw):
    """True si se ha enviado, False si Telegram lo rechaza."""
    try:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/{metodo}", **kw)
    except requests.exceptions.ReadTimeout:
        # el mensaje ya había salido hacia Telegram; repetirlo podría duplicar la noticia
        log(f"  {metodo}: Telegram no ha contestado a tiempo, lo doy por enviado")
        return True
    except requests.RequestException as exc:
        log(f"  {metodo}: error de red {type(exc).__name__}")
        return False
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code == 200 and data.get("ok"):
        return True
    log(f"  ERROR {metodo} {r.status_code} {data.get('description') or r.text[:200]}")
    return False


def send_telegram(text, photo=None, link=None, gif=None):
    if link and link[0] and not (gif or photo):
        # foto de la propia noticia vía previsualización del enlace, con la fuente al pie
        url, name = link
        body = to_telegram_html(text) + f'\n\n🔗 <a href="{html.escape(url, quote=True)}">Fuente {html.escape(name)}</a>'
        if _telegram("sendMessage", timeout=20, json={
                "chat_id": TG_CHAT, "text": body, "parse_mode": "HTML",
                "link_preview_options": {"url": url, "prefer_large_media": True, "show_above_text": True}}):
            return True
    if gif or photo:
        # el texto va arriba y el GIF debajo, en el mismo mensaje
        datos = {"chat_id": TG_CHAT, "caption": to_telegram_html(acorta(text)), "parse_mode": "HTML",
                 "show_caption_above_media": "true"}
        if gif and _telegram("sendAnimation", timeout=(15, 90), files={"animation": ("az-news.mp4", gif, "video/mp4")},
                             data={**datos, "width": 1080, "height": 1080, "duration": 8}):
            return True
        if photo and _telegram("sendPhoto", timeout=(15, 60), data=datos, files={"photo": ("az-news.png", photo)}):
            return True
        log("  no se ha podido enviar con imagen, publico solo el texto")
    return _telegram("sendMessage", timeout=20, json={
        "chat_id": TG_CHAT, "text": to_telegram_html(text), "parse_mode": "HTML", "disable_web_page_preview": True})


# ---------------------------------------------------------------- principal

def build_message(cands, st, min_score, max_posts, now_es, cartera_min=None):
    limit = time.time() - 48 * 3600
    recent = [f"[{dt.datetime.fromtimestamp(p['t'], TZ_ES):%d/%m %H.%M}] {p['title']}"
              + (f" · tema {p['tema']}" if p.get("tema") else "")
              for p in st["posted"] if p.get("t", 0) >= limit]
    lines = [
        f"Fecha y hora actual en España {now_es.strftime('%A %d/%m/%Y %H.%M')}.",
        f"Puntuación mínima en la escala de importancia AZ para publicar {min_score} sobre 10. Máximo {max_posts} noticias.",
    ]
    if cartera_min is not None and CARTERA.get("companies"):
        lines.append(f"Puntuación mínima para noticias cuya protagonista sea una empresa de la cartera AZ {cartera_min} sobre 10. "
                     "Las candidatas que la mencionan van marcadas con ★ CARTERA.")
        lines.append("Empresas de la cartera AZ (ticker y nombre) "
                     + ", ".join(f"${c['ticker']} {c['name']}" for c in CARTERA["companies"]) + ".")
    if MODE == "test":
        lines.append("Esto es una prueba del canal, devuelve SIEMPRE la mejor noticia disponible (1 sola) aunque no llegue a la puntuación, siempre que sea real y relevante.")
    lines.append("\nYA PUBLICADO EN LAS ÚLTIMAS 48 HORAS. Prohibido volver a publicar cualquiera de estas historias, "
                 "aunque venga con otro titular, de otro medio o con otras palabras")
    lines += [f"- {t}" for t in recent] or ["- (nada todavía)"]
    lines.append("\nNoticias candidatas")
    for i, c in enumerate(cands):
        mins = int((time.time() - c["ts"]) / 60)
        star = (" · ★ CARTERA " + " ".join("$" + t for t in c["cartera"])) if c.get("cartera") else ""
        if c.get("radar"):
            star += f" · ◎ EN {len(c['radar'])} CANALES"
        block = f"\n[{i}] {c['source']} · hace {mins} min{star}\nTitular {c['title']}"
        if c["summary"] and c["summary"] not in c["title"]:
            block += f"\nResumen {c['summary']}"
        if c.get("text"):
            block += f"\nTexto {c['text']}"
        lines.append(block)
    return "\n".join(lines)


def main():
    if MODE not in ("normal", "test", "dry"):
        sys.exit(f"MODE desconocido {MODE}")
    if not GEMINI_KEY:
        sys.exit("Falta el secreto GEMINI_API_KEY")
    if MODE != "dry" and not TG_TOKEN:
        sys.exit("Falta el secreto TELEGRAM_BOT_TOKEN")

    st = load_state()
    now = time.time()
    now_es = dt.datetime.now(TZ_ES)
    log(f"AZ Alertas · modo {MODE} · {now_es:%d/%m/%Y %H.%M} España")

    with ThreadPoolExecutor(10) as ex:
        results = list(ex.map(fetch_feed, CFG["feeds"] + cartera_feeds()))
    items = []
    for name, its, status in results:
        log(f"  feed {name}: {status} ({len(its)})")
        items += its

    mult = 2 if MODE == "test" else 1
    # si GitHub se ha saltado pasadas, la ventana se alarga para cubrir el hueco y no perder noticias
    hueco = now - st["ultima_valoracion"] if st["ultima_valoracion"] else 0
    max_age = CFG["max_age_minutes"] * 60 * mult
    max_age = max(max_age, min(hueco + 1200, CFG.get("max_hueco_minutes", 480) * 60))
    al_dia = hueco > CFG.get("ponerse_al_dia_desde", 180) * 60
    if al_dia:
        log(f"  última valoración hace {int(hueco / 60)} min, miro las noticias de los últimos {int(max_age / 60)} min")
    # las pequeñas tardan más en salir en Google News, así que sus noticias se aceptan con más antigüedad
    max_age_cartera = max(max_age, int(CARTERA.get("max_age_minutes", 0)) * 60 * mult)
    cands, keys = [], set()
    for it in sorted(items, key=lambda x: -x["ts"]):
        if it["key"] in keys:
            continue
        it["cartera"] = holdings_in(it["title"] + " " + it["summary"])
        if now - it["ts"] > (max_age_cartera if it["cartera"] else max_age):
            continue
        if it["key"] in st["seen"] and MODE != "test":
            continue
        keys.add(it["key"])
        cands.append(it)
    # radar: otros canales solo avisan de qué buscar, su texto no llega al modelo
    if RADAR.get("canales"):
        with ThreadPoolExecutor(5) as ex:
            leidos = list(ex.map(lambda c: radar.leer_canal(c, UA), RADAR["canales"]))
        avisos = []
        for canal, avs, status in leidos:
            log(f"  radar {canal}: {status} ({len(avs)})")
            avisos += [a for a in avs if now - a["ts"] <= max_age and "tg:" + a["id"] not in st["seen"]]
        nuevas, ok, sin = radar.confirmar(avisos, cands, RADAR, fetch_feed, same_story, STOP)
        for it in nuevas:
            if now - it["ts"] > max(max_age, RADAR.get("buscar_horas", 12) * 3600) or it["key"] in st["seen"]:
                continue
            it["cartera"] = holdings_in(it["title"] + " " + it["summary"])
            cands.append(it)
        log(f"  radar: {len(avisos)} avisos, {ok} confirmados en medios")
        for a in sin:
            log(f"    sin confirmar, descartado · {a['canal']} · {a['title'][:80]}")
    else:
        avisos = []
    # las de la cartera y las del radar nunca se quedan fuera por el tope de candidatas
    mine = [c for c in cands if c["cartera"]]
    rest = sorted((c for c in cands if not c["cartera"]), key=lambda x: (-len(x.get("radar", [])), -x["ts"]))
    # con tope para la cartera, que en ventanas largas no eche a la actualidad general
    mine = sorted(mine, key=lambda x: -x["ts"])[: CARTERA.get("max_candidatas", 20)]
    cands = list(mine)
    cands += rest[: max(0, CFG["max_candidates"] - len(cands))]
    cands.sort(key=lambda x: -x["ts"])
    log(f"  candidatas nuevas {len(cands)} (de la cartera {len(mine)})")
    if not cands:
        save_state(st)
        if MODE == "test":
            sys.exit("La prueba no ha encontrado noticias en los feeds")
        return

    today = now_es.strftime("%Y-%m-%d")
    posted_today = sum(1 for p in st["posted"] if p.get("d") == today)
    night = CFG["night_hours"][0] <= now_es.hour < CFG["night_hours"][1]
    min_score = CFG["min_score_night"] if night else CFG["min_score"]
    cartera_min = CARTERA.get("min_score_night" if night else "min_score", min_score)
    cartera_min = min(cartera_min, min_score)
    cap = CFG.get("daily_post_cap", 0)   # 0 = sin tope diario
    max_posts = min(CFG["max_posts_per_run"], cap - posted_today) if cap else CFG["max_posts_per_run"]
    if al_dia and MODE == "normal" and not cap:
        max_posts = max(max_posts, CFG.get("ponerse_al_dia_posts", 3))
    if MODE == "test":
        min_score, max_posts = CFG["test_min_score"], 1
        cartera_min = min(cartera_min, min_score)

    def mark_seen():
        for c in cands:
            st["seen"][c["key"]] = now
        for a in avisos:
            st["seen"]["tg:" + a["id"]] = now
        st["ultima_valoracion"] = now

    if max_posts <= 0:
        log("  tope diario de publicaciones alcanzado")
        mark_seen()
        save_state(st)
        return

    # horas de silencio: no se publica ni se llama a Gemini; lo acumulado se valora al terminar
    q = CFG.get("quiet_hours")
    if MODE == "normal" and q and q[0] <= now_es.hour < q[1]:
        log(f"  horas de silencio ({q[0]}:00 a {q[1]}:00), no se publica")
        save_state(st)
        return

    # ritmo fijo: si aún no toca publicar, ni se llama a Gemini ni se marcan como vistas,
    # así cuando toque elige la mejor de todo lo acumulado
    last_post = st["posted"][-1]["t"] if st["posted"] else 0
    gap_min = (now - last_post) / 60
    can_jump = CFG.get("breaking_skip_wait", True) or (mine and CARTERA.get("saltar_espera", True))
    if MODE == "normal" and gap_min < CFG["min_minutes_between_posts"] and not can_jump:
        log(f"  aún no toca publicar (última hace {int(gap_min)} min), acumulo {len(cands)} candidatas")
        save_state(st)
        return

    # agrupa llamadas para no gastar la cuota gratuita en 1 noticia suelta
    mins_since = (now - st.get("last_call", 0)) / 60
    if MODE == "normal" and not mine and len(cands) < CFG["call_if_new_at_least"] \
            and mins_since < CFG["call_every_minutes"]:
        log(f"  espero a juntar más noticias ({len(cands)} nuevas, última llamada hace {int(mins_since)} min)")
        save_state(st)
        return

    with ThreadPoolExecutor(10) as ex:
        texts = list(ex.map(lambda c: article_text(c["link"]), cands))
    for c, t in zip(cands, texts):
        c["text"] = t

    result = call_gemini(st, build_message(cands, st, min_score, max_posts, now_es, cartera_min))
    if result is None:
        log("  sin respuesta del modelo, lo reintento en la siguiente ejecución")
        save_state(st)
        if MODE == "test":
            sys.exit("La prueba no ha obtenido respuesta de Gemini")
        return

    posts = [p for p in result.get("posts", []) if isinstance(p, dict) and p.get("text")]
    for p in posts:
        p["score"] = rubric_score(p)
        p["mine"] = post_holdings(p, cands)
        tag = f" · cartera {' '.join(p['mine'])}" if p["mine"] else ""
        log(f"  propuesta [{p['score']}/10 · {p.get('category', '?')}{tag}] {p.get('puntos')} {p.get('motivo', '')}")
    # una noticia de la cartera que pasa su listón va por delante de una general de la misma nota
    posts.sort(key=lambda p: (-p["score"], not p["mine"]))
    last_post = st["posted"][-1]["t"] if st["posted"] else 0
    gap_ok = (now - last_post) / 60 >= CFG["min_minutes_between_posts"]
    published = 0
    sent_now = []
    for p in posts:
        if published >= max_posts:
            break
        score = float(p.get("score", 0) or 0)
        is_mine = bool(p.get("mine"))
        if MODE != "test" and score < (cartera_min if is_mine else min_score):
            continue
        priority = (score >= CFG["breaking_score"] and CFG.get("breaking_skip_wait", True)) or (is_mine and CARTERA.get("saltar_espera", True))
        if MODE == "normal" and not gap_ok and not priority:
            log(f"  [{score}] se queda fuera para no saturar (última publicación hace {int((now - last_post) / 60)} min)")
            continue
        if MODE == "normal" and published >= 1 and not priority and not al_dia:
            continue  # en una misma pasada solo se suma una segunda si es de última hora o de la cartera
        text = lint(p["text"], p.get("category", ""))
        if not text:
            log("  descartada por formato")
            continue
        inventada = moneda_inventada(text, p, cands)
        if inventada:
            log(f"  descartada, habla de {inventada} y sus fuentes no · {text.split(chr(10))[0][:80]}")
            continue
        fuente = verifica.fuente_de(p, cands)
        antes = text.split("\n")[0][:80]
        text, avisos = verifica.limpia(text, fuente)
        for a in avisos:
            log(f"  repaso con la fuente, {a} · {antes}")
        if not text:
            log(f"  descartada, no se sostiene con sus fuentes · {antes}")
            continue
        if p.get("category") == "empresas" and not is_mine:
            diminuta = verifica.empresa_minuscula(text, p, CFG.get("tamano_empresas") or {})
            if diminuta:
                log(f"  descartada, empresa demasiado pequeña ({diminuta}) · {antes}")
                continue
        cand = {"title": text.split("\n")[0], "tema": p.get("tema", "")}
        old, why = already_told(st, cand, CFG.get("no_repeat_hours", 36))
        if old and score >= CFG["breaking_score"] and why != "mismo tema":
            a_t, b_t = key_tokens(cand["title"]), key_tokens(old["title"])
            ratio = len(a_t & b_t) / max(1, min(len(a_t), len(b_t)))
            if ratio < 0.7:   # giro gordo de una historia ya contada (nota 10 y titular distinto)
                log(f"  tema ya publicado pero es un giro de 10, se publica · antes {old['title'][:60]}")
                old = None
        if old:   # nunca se repite, tampoco en las pruebas manuales
            log(f"  repetida, no se publica ({why}) · ya salió {dt.datetime.fromtimestamp(old['t'], TZ_ES):%d/%m %H.%M} · {old['title'][:70]}")
            continue
        dup_batch = [q for q in sent_now if same_story(cand, q)[0]]
        if dup_batch:
            log("  misma historia que otra de esta pasada, no se publica")
            continue
        sent_now.append(cand)
        log(f"\n--- [{p.get('score')}] ---\n{text}\n")
        link = source_link(p, cands) if CFG.get("source_link", False) else (None, None)
        photo = gif = None
        if CFG.get("tarjeta", False):
            gif, photo = tarjeta.crea(verifica.limpia_tarjeta(p.get("tarjeta"), fuente), text, p.get("category", ""), now_es, log)
            if not CFG.get("tarjeta_animada", True):
                gif = None
        if not photo and not link[0] and CFG.get("stock_photo_fallback"):
            photo = find_photo(st, p.get("imagen", ""), p.get("category", "")) if CFG.get("images") else None
        if MODE == "dry":
            log(f"  fuente {link[1]} {link[0]} · GIF {len(gif) // 1024 if gif else 0} KB · imagen {'sí' if photo else 'no'}")
            log(f"  tarjeta {json.dumps(p.get('tarjeta'), ensure_ascii=False)}")
            os.makedirs(PRUEBA_DIR, exist_ok=True)
            for ext, contenido in (("mp4", gif), ("png", photo), ("txt", text.encode())):
                if contenido:
                    with open(os.path.join(PRUEBA_DIR, f"noticia_{published + 1}.{ext}"), "wb") as fh:
                        fh.write(contenido)
            published += 1
            continue
        if send_telegram(text, photo, link, gif):
            published += 1
            entry = {"d": today, "t": int(time.time()), "c": p.get("category", "?"),
                     "tema": p.get("tema", ""), "title": text.split("\n")[0].strip("*")}
            if is_mine:
                entry["cartera"] = p["mine"]
            st["posted"].append(entry)
            if MODE == "normal" or MODE == "test":
                web_store.add_flash(text, p.get("category", ""), time.time(), TZ_ES)
            time.sleep(CFG["seconds_between_posts"])
        elif MODE == "test":
            save_state(st)
            sys.exit("La prueba no ha podido publicar en Telegram")

    log(f"  publicadas {published}")
    mark_seen()
    save_state(st)
    if MODE == "test" and published == 0:
        sys.exit("La prueba no ha generado ninguna noticia publicable")


if __name__ == "__main__":
    main()
