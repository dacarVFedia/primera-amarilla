"""
Árbitros designados antes de cada partido, leídos de las fuentes oficiales de cada liga.

  Serie A      legaseriea.it   (página de designaciones de la jornada)
  Bundesliga   DFB Datencenter (Schiedsrichter-Ansetzungen)
  Ligue 1      ligue1.com      (artículo "Les arbitres de la Ne journée", localizado por su sitemap)
  LaLiga       rfef.es         (PDF de designaciones del CTA, uno por día de partido)
  Eredivisie   knvb.nl         (PDF semanal de aanstellingen)

  Premier      premierleague.com (artículos de premier_articulos.txt: no hay índice abierto para encontrarlos)
Lo leído se guarda una hora en la caché para no pedir las páginas en cada actualización.
Cada fuente que falle se avisa y no tumba el resto.
"""

import html
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import amarillas as am

AGENTE = "Mozilla/5.0 (compatible; primera-amarilla/1.0; +https://dacarvfedia.github.io/primera-amarilla/)"
DURACION_CACHE = 3600
ARCHIVO_CACHE = "arbitros_oficiales_v5.json"  # cambia de número cuando cambia la forma de leer


def _get(url, binario=False):
    url = urllib.parse.quote(url, safe=":/?=&%#+,;~")  # enlaces con acentos (Gözübüyük)
    req = urllib.request.Request(url, headers={"User-Agent": AGENTE})
    with urllib.request.urlopen(req, timeout=40) as r:
        datos = r.read()
    return datos if binario else datos.decode("utf-8", "replace")


def _texto(pagina):
    """HTML a texto con los bloques separados por " | "."""
    t = html.unescape(re.sub(r"<[^>]+>", "|", pagina)).replace("\xa0", " ")
    return re.sub(r"\s*\|[\s|]*", " | ", t)


def _pdf(url):
    import pypdf  # solo hace falta para LaLiga y Eredivisie
    lector = pypdf.PdfReader(io.BytesIO(_get(url, binario=True)))
    return "\n".join(p.extract_text() or "" for p in lector.pages)


# ---------------------------------------------------------------- lectores: lista de {"l", "v", "a", "dia"?}
# "l" y "v" son los equipos tal como los escribe la fuente; con "lv" la fuente los da juntos en una línea.

def serie_a(jornadas):
    salida = []
    for j in sorted(jornadas):
        try:
            t = _texto(_get(f"https://www.legaseriea.it/serie-a/news/le-designazioni-arbitrali-della-{j}a"))
        except Exception:
            continue
        for l, v, a in re.findall(r"\|\s*([A-ZÀ-Ü0-9' .]+?)\s*[–-]\s*([A-ZÀ-Ü0-9' .]+?)\s*\|\s*\([^)]*\)\s*\|\s*([A-ZÀ-Ü' .]+?)\s*\(", t):
            salida.append({"l": l, "v": v, "a": a.title()})
    return salida


def bundesliga(_jornadas):
    """Solo la sección "Bundesliga": la página mezcla 3. Liga, Regionalliga, futsal... y nombres como
    "Eintracht Norderstedt - Bremer SV" se confundían con "Eintracht Frankfurt - Werder Bremen"."""
    t = _texto(_get("https://datencenter.dfb.de/global_referee_schedule"))
    partes = re.split(r"\|\s*([^|]+?)\s*\|\s*Spieltag\s*\d+\s*\|", t)
    salida = []
    for comp, trozo in zip(partes[1::2], partes[2::2]):
        if comp.strip() != "Bundesliga":
            continue
        for d, m, y, l, v, a in re.findall(r"(\d\d)\.(\d\d)\.(\d{4})[^|]*\|\s*([^|]+?)\s*\|\s*-\s*:\s*-\s*\|\s*([^|]+?)\s*\|\s*([^|(]+?)\s*\(SR\)", trozo):
            salida.append({"l": l, "v": v, "a": re.sub(r"^(Dr\.|Prof\.)\s*", "", a), "dia": f"{y}-{m}-{d}"})
    return salida


def ligue_1(jornadas):
    mapa = _get("https://ligue1.com/api/sitemap/sitemap-articles-l1-fr")
    urls = {}
    for m in re.finditer(r"(https://ligue1\.com/fr/articles/l1_article_\d+-les-arbitres-de-la-(\d+)e-journee[^<\s\"]*)", mapa):
        urls.setdefault(int(m.group(2)), m.group(1))
    salida = []
    for j in sorted(jornadas):
        if j not in urls:
            continue
        t = _texto(_get(urls[j]))
        for l, v, a in re.findall(r"\|\s*([^|]+?)\s*[–-]\s*\|\s*([^|]+?)\s*\|\s*\([^)]*\)\s*\|\s*Arbitre principal\s*:\s*([^|]+?)\s*\|", t):
            salida.append({"l": l, "v": v, "a": " ".join(p if p[:1].isupper() and not p.isupper() else p.title() for p in a.split())})
    return salida


def laliga(_jornadas):
    lista = _get("https://rfef.es/es/noticias/competiciones-masculinas/primera-division")
    articulos = list(dict.fromkeys(re.findall(r'href="(/es/noticias/designaciones-estos-son-los-arbitros-para-[^"]+)"', lista)))
    salida = []
    for art in articulos[:8]:
        try:
            pagina = _get("https://rfef.es" + art)
        except Exception:
            continue
        for pdf in set(re.findall(r'href="(/sites/default/files/designaciones_1a_division_masculina[^"]+\.pdf)', pagina)):
            try:
                texto = _pdf("https://rfef.es" + pdf)
            except Exception:
                continue
            lineas = [x.strip() for x in texto.splitlines()]
            for i, linea in enumerate(lineas):
                m = re.match(r"(\d\d)-(\d\d)-(\d{4}) (.+?) \d\d:\d\d$", linea)
                if m and i + 1 < len(lineas):
                    a = re.match(r"Árbitro:\s*(.+?)\s+4º", lineas[i + 1])
                    if a:
                        salida.append({"lv": m.group(4), "a": a.group(1), "dia": f"{m.group(3)}-{m.group(2)}-{m.group(1)}"})
    return salida


def eredivisie(_jornadas):
    """El PDF mezcla columnas y divisiones al leerlo, así que se toman todas las líneas "Local - Visitante Árbitro":
    al unirlas con el calendario solo valen las de los dos equipos de un partido de la Eredivisie."""
    cat = _get("https://www.knvb.nl/knvb_node/categorie/scheidsrechters/aanstellingen")
    ids = sorted({(int(i), u) for u, i in re.findall(r'href="(/nieuws/scheidsrechters/aanstellingen/(\d+)/[^"]+)"', cat)}, reverse=True)
    pdfs = {}
    for _, u in ids[:8]:
        try:
            pagina = _get("https://www.knvb.nl" + u)
        except Exception:
            continue
        # La dirección ha cambiado alguna vez: /downloads/bestand/N/... y /downloads/sites/bestand/knvb/N/...
        for enlace, n in re.findall(r'href="(/downloads/[^"]*?/(\d+)/aanstelling[^"]*)"', pagina):
            pdfs[int(n)] = enlace
        if pdfs:
            break
    salida, error = [], None
    for n in sorted(pdfs, reverse=True)[:2]:
        try:
            texto = _pdf("https://www.knvb.nl" + pdfs[n])
        except Exception as e:
            error = e
            continue
        for linea in (x.strip() for x in texto.splitlines()):
            m = re.match(r"(.+?) - (.+?)\s((?:mevr\.?\s)?(?:[A-Z]{1,2}\.)+[A-Z]?\.?\s?\S.*)$", linea)
            if m and "Jong " not in linea:  # los filiales juegan en segunda
                salida.append({"l": m.group(1), "v": m.group(2), "a": re.sub(r"^mevr\.?\s", "", m.group(3))})
    if not salida and error:
        raise error
    return salida


ARCHIVO_PREMIER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "premier_articulos.txt")


_premier_cortada = False


def _equipos_premier(ref):
    """Los dos equipos de una ficha de la Premier. Cada una se pide una sola vez, despacio, porque la web corta (429)
    si se piden muchas seguidas; tras un corte no se insiste hasta la siguiente lectura."""
    global _premier_cortada
    nombre = f"pl_partido_{ref}.json"
    guardado = am._leer(nombre)
    if guardado or _premier_cortada:
        return guardado
    time.sleep(1.5)
    try:
        m = re.search(r"<title>\s*(.+?) vs (.+?) Match", _get(f"https://www.premierleague.com/en/match/{ref}"))
    except Exception as e:
        print(f"Aviso: ficha {ref} de la Premier: {e}")
        _premier_cortada = True
        return None
    if not m:
        return None
    equipos = [html.unescape(m.group(1)), html.unescape(m.group(2))]
    am._guardar(nombre, equipos)
    return equipos


def premier(jornadas):
    """Artículos oficiales "Premier League referee appointments" cuyos enlaces están en premier_articulos.txt
    (la web no tiene un índice abierto para encontrarlos solos). Cada grupo de árbitros va precedido por la ficha
    del partido (data-match-reference); los equipos salen del título de la página pública del partido."""
    try:
        with open(ARCHIVO_PREMIER, encoding="utf-8") as f:
            enlaces = [x.strip() for x in f if x.strip().startswith("http")]
    except OSError:
        return []
    salida = []
    for url in enlaces:
        n = re.search(r"matchweek-(\d+)", url)
        if n and int(n.group(1)) not in jornadas:
            continue
        # Un trozo por partido; dentro, "Referee: Nombre." con las etiquetas donde sea
        trozos = re.split(r'data-match-reference="(\d+)"', _get(url))
        for ref, trozo in zip(trozos[1::2], trozos[2::2]):
            a = re.search(r"\bReferee\s*:\s*(.+?)\s*\.(?:\s|$)", re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", trozo))))
            if not a:
                continue
            equipos = _equipos_premier(ref)
            if equipos:
                salida.append({"l": equipos[0], "v": equipos[1], "a": a.group(1)})
    return salida


LECTORES = {"Premier League": premier, "Serie A": serie_a, "Bundesliga": bundesliga, "Ligue 1": ligue_1, "LaLiga": laliga, "Eredivisie": eredivisie}


# ---------------------------------------------------------------- nombres

def _fichas_nombre(nombre):
    """Palabras de un nombre sin iniciales (R.W.M.) ni partículas."""
    return [t for t in am._simple(nombre).split() if len(t) > 1 and t not in {"de", "van", "der", "di", "la", "le", "da", "del", "dr"}]


def nombre_modelo(nombre, conocidos):
    """El nombre con el que el modelo conoce al árbitro, o el de la fuente si no se reconoce con seguridad."""
    nombre = " ".join(re.sub(r"\(.*?\)", " ", nombre).split())
    f = _fichas_nombre(nombre)
    if not f:
        return nombre
    mejores, nota_max = [], 0
    for c in conocidos:
        fc = _fichas_nombre(c)
        comun = len(set(f) & set(fc))
        # Vale si comparten el apellido de la fuente (su última palabra) o al menos dos palabras
        if comun and (f[-1] in fc or comun >= 2):
            # Menos que una palabra entera: mismo apellido al final, o nombre abreviado (Josh / Joshua)
            nota = comun + 0.5 * (f[-1] == fc[-1]) + 0.25 * (len(f) > 1 and f[0][:3] == fc[0][:3])
            if nota > nota_max:
                mejores, nota_max = [c], nota
            elif nota == nota_max:
                mejores.append(c)
    return mejores[0] if len(mejores) == 1 else nombre


# ---------------------------------------------------------------- unir con el calendario

APODOS = {"losc": "lille"}  # nombres de la fuente que no se parecen a los del calendario


def _equipo(nombre):
    nombre = re.sub(r"\b(\w)\.(?=\w\.)", r"\1", nombre)  # "N.E.C." -> "NEC."
    return APODOS.get(am._simple(nombre), nombre)


def _en_linea(equipo, linea):
    """El equipo aparece en una línea que trae los dos juntos (con todas sus palabras si son todas genéricas: Real Madrid)."""
    palabras = set(am._simple(linea).split())
    fichas = am._fichas(equipo) - {"cf", "fc"}
    return len(fichas & palabras) / max(len(fichas), 1)


def _encaja(d, c):
    """Cuánto se parecen, de 0 a 2. Hacen falta los dos equipos: con uno solo, "Club Atlético Osasuna" pasaba por
    el Atlético de Madrid y "Eintracht Norderstedt" por el Eintracht de Fráncfort."""
    if "lv" in d:
        l, v = _en_linea(c["local"], d["lv"]), _en_linea(c["visitante"], d["lv"])
    else:
        l, v = am.parecido(c["local"], _equipo(d["l"])), am.parecido(c["visitante"], _equipo(d["v"]))
    return l + v if min(l, v) >= 0.5 else 0.0


def poner(calendarios, conocidos, ahora, carpeta_cache, fallos):
    """Pone c["arbitro"] (y c["oficial"] = True) en los partidos próximos de liga que aún no lo tienen."""
    ruta = os.path.join(carpeta_cache, ARCHIVO_CACHE)
    guardado = {}
    try:
        with open(ruta, encoding="utf-8") as f:
            guardado = json.load(f)
    except (OSError, ValueError):
        pass
    proximos = {}
    for comp in LECTORES:
        proximos[comp] = [c for c in calendarios.get(comp, []) if c.get("fecha") and not c.get("arbitro")
                          and ahora - timedelta(hours=3) <= am_fecha(c["fecha"]) <= ahora + timedelta(days=8)]
    puestos = 0
    for comp, lector in LECTORES.items():
        if not proximos[comp]:
            continue
        jornadas = {c["jornada"] for c in proximos[comp] if c.get("jornada")}
        g = guardado.get(comp)
        if not g or time.time() - g["t"] > DURACION_CACHE or set(g.get("j", [])) != jornadas:
            try:
                g = {"t": time.time(), "j": sorted(jornadas), "d": lector(jornadas)}
                guardado[comp] = g
            except Exception as e:  # una fuente caída no debe tumbar la página
                fallos.append(f"Árbitros oficiales {comp}: {e}")
                print(f"Aviso: no se han podido leer los árbitros de {comp}: {e}")
                if not g:
                    continue
        for c in proximos[comp]:
            dia = am_fecha(c["fecha"]).date()
            mejor, nota = None, 0.0
            for d in g["d"]:
                if d.get("dia") and abs((datetime.fromisoformat(d["dia"]).date() - dia).days) > 1:
                    continue
                n = _encaja(d, c)
                if n > nota:
                    mejor, nota = d, n
            if mejor:
                c["arbitro"] = nombre_modelo(mejor["a"], conocidos)
                c["oficial"] = True
                puestos += 1
    try:
        os.makedirs(carpeta_cache, exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(guardado, f, ensure_ascii=False)
    except OSError:
        pass
    return puestos


def am_fecha(texto):
    return datetime.fromisoformat(texto.replace("Z", "+00:00")).astimezone(timezone.utc)
