"""Comprobaciones contra las fuentes, en código para que no dependan del modelo.

1. limpia: quita «por primera vez», récords y sectores de empresa que no salgan en las fuentes de la noticia.
2. empresa_minuscula: mira en Yahoo Finance cuánto se negocia una acción y frena las diminutas.
"""
import re

import requests

# ---------------------------------------------------------------- primera vez y récords

VEZ = r"(?:por\s+)?primera\s+vez"
SIEMPRE = r"(?:en|de)\s+(?:toda\s+)?(?:la|su)\s+historia"
# «primera vez desde agosto», «primera vez en cinco años»: es relativa, no absoluta
RELATIVA = r"\s+(?:desde\b|en\s+(?:los\s+|las\s+)?(?:últim\w+\s+)?(?:casi\s+|más\s+de\s+)?(?:\d+|un|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|quince|veinte|treinta|varios|muchos|años|meses|décadas)\b)"

COLA = r"(?:(?!\s+(?:tras|ante|por|y|al|con|gracias|después|mientras|en\s+plen\w)\b)[^,.*])*"   # hasta donde llega «desde agosto»

F_VEZ = r"first[\s-]time|for the first|primera\s+vez|\bfirst\b|\bprimer[oa]?\b"
F_VEZ_REL = r"(?:first[\s-]time|for the first time|\bfirst\b[^.]{0,40}?|primera\s+vez)\s+(?:since|desde|in\s+(?:over\s+|more than\s+|nearly\s+|almost\s+)?(?:\d+|a|two|three|four|five|six|seven|eight|nine|ten|\w+teen|twenty|years|months|decades)\b|en\s+(?:\d+|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|años|meses))"
F_SIEMPRE = r"\bever\b|\bhistory\b|all[\s-]time|\bhistoria\b|históric|\bnever\b|\bnunca\b|unprecedented|sin precedentes"
F_RECORD = r"\brecords?\b|\brécords?\b|all[\s-]time|\bever\b|históric|\bhistory\b|\bhistoria\b|\bnever\b|\bnunca\b"
RECORD = r"\brécords?\b|\b(?:máximos?|mínimos?)\s+históricos?\b|\bnunca\s+(?:antes|visto)"


def _hay(patron, texto):
    return re.search(patron, texto, re.I) is not None


def _vez_sin_respaldo(frase, fuente):
    if not _hay(VEZ, frase):
        return False
    if not _hay(F_VEZ, fuente):
        return True
    if _hay(VEZ + RELATIVA, frase):
        return False
    # la frase lo dice en absoluto. Si la fuente solo dice «primera vez desde X», no vale
    sin_rel = re.sub(F_VEZ_REL, " ", fuente, flags=re.I)
    if _hay(VEZ + r"\s+" + SIEMPRE, frase):
        return not (_hay(F_SIEMPRE, fuente) or _hay(r"first[\s-]time|primera\s+vez", sin_rel))
    return not (_hay(F_VEZ, sin_rel) or _hay(F_SIEMPRE, fuente))


def _record_sin_respaldo(frase, fuente):
    return _hay(RECORD, frase) and not _hay(F_RECORD, fuente)


def _sin_vez(frase):
    """Quita «por primera vez (en la historia)» cuando va suelto y la frase sigue entera sin ello."""
    return re.sub(r",?\s+por\s+primera\s+vez(?:\s+" + SIEMPRE + r"|" + RELATIVA + COLA + r")?(?!\s+" + SIEMPRE + r")(?!\w)", "", frase,
                  flags=re.I)


# ---------------------------------------------------------------- sector de la empresa

SECTORES = {
    r"farmacéutica": r"pharma|farmac|\bdrug|vaccin|vacuna|medicine|medicament|biotech|biotec|fármaco|therap|terapia",
    r"biotecnológica|biotec": r"biotech|biotec|\bgene\b|genétic|therap|terapia",
    r"tecnológica": r"\btech|tecnol|software|\bAI\b|\bIA\b|chip|cloud|nube|digital|internet|app\b",
    r"petrolera": r"\boil\b|petrol|crude|crudo|energy|energía|\bgas\b",
    r"energética|eléctrica": r"energ|electric|eléctric|power|utility|nuclear|\bgas\b|\boil\b|solar|renov|renew",
    r"minera": r"\bmin(?:e|es|er|ers|ing|a|as|era|eras|ería)\b|gold|copper|uranium|lithium|\boro\b|cobre|uranio|litio",
    r"aerolínea": r"airline|aerolínea|\bair\b|airways|flight|vuelo",
    r"automovilística|automotriz": r"\bcars?\b|\bauto|vehicle|vehícul|coche|carmaker|\bEVs?\b",
    r"aseguradora": r"insur|segur",
    r"naviera": r"shipping|naviera|\bship|buque|vessel|tanker|contenedor|container",
    r"cervecera": r"beer|brew|cervez",
    r"constructora|inmobiliaria": r"construct|build|real estate|inmobil|vivienda|hous|property|homebuild",
}


def _sector(texto, fuente):
    cambios = []
    for sector, respaldo in SECTORES.items():
        if not _hay(r"\b(?:" + sector + r")\b", texto) or _hay(respaldo, fuente):
            continue
        antes = texto
        texto = re.sub(r"\b(compañía|empresa|firma)\s+(?:" + sector + r")\b", r"\1", texto, flags=re.I)
        texto = re.sub(r"\b(la|una)\s+(?:" + sector + r")\b", r"\1 compañía", texto, flags=re.I)
        if texto != antes:
            cambios.append(sector.split("|")[0])
    return texto, cambios


# ---------------------------------------------------------------- limpieza

def fuente_de(post, cands):
    """Todo lo que dicen las candidatas en las que se apoya la noticia."""
    trozos = []
    for i in post.get("ids") or []:
        try:
            c = cands[int(i)]
        except (ValueError, IndexError, TypeError):
            continue
        trozos += [c.get("title") or "", c.get("summary") or "", c.get("text") or ""]
    return " . ".join(t for t in trozos if t)


def limpia(text, fuente):
    """Devuelve (texto, avisos). El texto es None si el titular se apoya en algo que la fuente no dice."""
    if not fuente.strip():
        return text, []
    text, sectores = _sector(text, fuente)
    avisos = [f"sector «{s}» fuera, no sale en la fuente" for s in sectores]
    title, _, body = text.partition("\n\n")
    if _vez_sin_respaldo(title, fuente):
        title = _sin_vez(title)
        avisos.append("«primera vez» fuera del titular, la fuente no lo dice")
    if _vez_sin_respaldo(title, fuente) or _record_sin_respaldo(title, fuente):
        return None, avisos + ["el titular habla de primera vez o de récord y la fuente no"]
    frases = []
    for f in re.split(r"(?<=[.!?])\s+", body):
        if _vez_sin_respaldo(f, fuente):
            f = _sin_vez(f)
            avisos.append("«primera vez» fuera del cuerpo, la fuente no lo dice")
        if _vez_sin_respaldo(f, fuente) or _record_sin_respaldo(f, fuente):
            avisos.append(f"frase fuera, sin respaldo en la fuente · {f[:70]}")
            continue
        frases.append(f)
    body = " ".join(frases).strip()
    if len(body) < 40 or body.count("**") % 2:
        return None, avisos + ["sin esas frases el texto se queda cojo"]
    return f"{title}\n\n{body}", avisos


def limpia_tarjeta(tarjeta, fuente):
    """Los mismos filtros en los textos del GIF. Lo que no se sostiene se queda vacío."""
    if not isinstance(tarjeta, dict) or not fuente.strip():
        return tarjeta
    out = dict(tarjeta)
    for k in ("pie", "frase", "supone"):
        v = out.get(k)
        if not isinstance(v, str) or not v:
            continue
        v, _ = _sector(v, fuente)
        if _vez_sin_respaldo(v, fuente):
            v = _sin_vez(v)
        out[k] = "" if _vez_sin_respaldo(v, fuente) or _record_sin_respaldo(v, fuente) else v
    return out


# ---------------------------------------------------------------- tamaño de la empresa

GENERICAS = {"inc", "corp", "corporation", "company", "group", "holdings", "holding", "limited", "ltd", "plc", "the",
             "and", "class", "common", "stock", "international", "global", "technologies", "technology", "ordinary",
             "shares", "american", "depositary", "first", "united", "new", "energy", "financial", "capital", "health"}


def _cotizacion(ticker):
    """(nombre, divisa, precio, dinero negociado de media al día en el último mes) de Yahoo Finance, o None."""
    try:
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}", timeout=12,
                         params={"range": "1mo", "interval": "1d"},
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        if r.status_code != 200:
            return None
        d = r.json()["chart"]["result"][0]
        q = d["indicators"]["quote"][0]
        dias = [c * v for c, v in zip(q["close"], q["volume"]) if c and v]
        if len(dias) < 5:
            return None
        m = d["meta"]
        dias.sort()   # mediana, para que el día del susto no la haga parecer grande
        return (f"{m.get('longName') or ''} {m.get('shortName') or ''}", m.get("currency"),
                float(m["regularMarketPrice"]), dias[len(dias) // 2])
    except Exception:
        return None


def empresa_minuscula(text, post, cfg, cotiza=_cotizacion):
    """Motivo para no publicar si la protagonista es una acción diminuta, o None. Si Yahoo no contesta o el
    nombre no coincide con el de la noticia (un ticker español puede ser otra empresa en EE. UU.), no frena."""
    title = text.split("\n")[0]
    tickers = re.findall(r"\$([A-Z]{1,5})\b", title)
    extra = str(post.get("ticker") or "").strip().lstrip("$").upper()
    if not tickers and re.fullmatch(r"[A-Z]{1,5}", extra):
        tickers = [extra]
    motivos = []
    for t in tickers:
        dato = cotiza(t)
        if not dato:
            return None
        nombre, divisa, precio, dinero = dato
        propias = [w for w in re.findall(r"[a-z0-9]{3,}", nombre.lower()) if w not in GENERICAS]
        if divisa != "USD" or not any(re.search(r"\b" + re.escape(w), text.lower()) for w in propias):
            return None
        if precio >= cfg.get("precio_minimo", 1) and dinero >= cfg.get("negociado_minimo", 5_000_000):
            return None   # basta con que una de las del titular sea de tamaño normal
        motivos.append(f"${t} a {precio:.2f} $ y {dinero / 1e6:.1f} M$ al día")
    return ", ".join(motivos) or None
