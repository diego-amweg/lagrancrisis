# Archivo: src/builder.py
# Genera páginas HTML a partir de datos JSON usando Jinja2
# Compatible con Windows 11 + Python 3.13.x
# FIX: Usar paths relativos en lugar de absolutos para que funcionen localmente

import json
import logging
from html import escape
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from jinja2 import Environment, FileSystemLoader, TemplateNotFound

# Configuración de templates
TEMPLATES_DIR = Path("templates")
STATIC_DIR = Path("static")
DOCS_DIR = Path("docs")

logger = logging.getLogger(__name__)

# Contador de visitas (Google Analytics). El identificador se define solo acá:
# es el mismo que usa ranking.lagrancrisis.com. Vacío = sin contador.
GOOGLE_ANALYTICS_ID = "G-MZL6TM1CLP"

DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _enrich_is_argentina(items: List[Dict]) -> List[Dict]:
    """Añade is_argentina si falta, inferido desde source_url y source_name."""
    enriched = []
    for item in items:
        if "is_argentina" not in item:
            url = str(item.get("source_url", "")).lower()
            name = str(item.get("source_name", "")).lower()
            item = dict(item)  # copia para no mutar el original
            item["is_argentina"] = (
                ".com.ar" in url
                or ".gob.ar" in url
                or ".ar/" in url
            or any(
              t in name
              for t in [
                "bcra",
                "indec",
                "argentina",
                "anses",
                "afip",
                "byma",
                "merval",
                "ministerio de economia",
              ]
            )
            )
        enriched.append(item)
    return enriched


def add_visit_counter(html: str) -> str:
    """
    Agrega el contador de visitas antes de </head>, una sola vez por página.
    Lo usan todas las páginas que se generan acá, incluidas las de respaldo.
    """
    if not GOOGLE_ANALYTICS_ID or "https://www.googletagmanager.com/gtag/js?id=" in html:
        return html
    counter = f"""  <!-- Google Analytics -->
  <script async src="https://www.googletagmanager.com/gtag/js?id={GOOGLE_ANALYTICS_ID}"></script>
  <script>
    window.dataLayer = window.dataLayer || [];
    function gtag(){{dataLayer.push(arguments);}}
    gtag('js', new Date());
    gtag('config', '{GOOGLE_ANALYTICS_ID}');
  </script>
"""
    return html.replace("</head>", counter + "</head>", 1)


def render_daily_page(data: Dict, output_path: Path) -> Path:
    """
    Renderiza la página HTML del día usando la plantilla diario.html.j2.
    """
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True
    )
    
    try:
        template = env.get_template("diario.html.j2")
    except TemplateNotFound:
        template = env.from_string(_MINIMAL_TEMPLATE)

    noticias_destacadas = _enrich_is_argentina(data.get("noticias_destacadas", []))
    source_urls_in_news = {
      str(item.get("source_url", "")).strip()
      for item in noticias_destacadas
      if isinstance(item, dict) and str(item.get("source_url", "")).strip()
    }
    sources_consulted_filtered = [
      str(url).strip()
      for url in data.get("sources_consulted", [])
      if str(url).strip() in source_urls_in_news
    ]
    
    context = {
        "date": data.get("date", datetime.now().strftime("%Y-%m-%d")),
        "summary": data.get("resumen_ejecutivo", ""),
      "cadena_de_razonamiento": data.get("cadena_de_razonamiento", ""),
      "noticias_destacadas": noticias_destacadas,
        "sections": data.get("sections", {}),
        "unverified": data.get("unverified_claims", []),
        "missing": data.get("missing_official_data", []),
      "sources_consulted": sources_consulted_filtered,
        "is_fallback": data.get("_fallback", False),
        "site_name": "La Gran Crisis",
        "tagline": "Los datos no entran en pánico"
    }
    
    html_output = template.render(**context)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(add_visit_counter(html_output))
    
    return output_path


def update_index_page(today_date: str) -> Path:
    """
    Actualiza la página de índice (docs/index.html) con enlaces RELATIVOS.
    FIX: Sin barra inicial para que funcionen al abrir el archivo localmente.
    """
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True
    )
    
    try:
        template = env.get_template("index.html.j2")
    except TemplateNotFound:
        template = env.from_string(_MINIMAL_INDEX_TEMPLATE)
    
    history_entries = _scan_history()
    
    # FIX: Path relativo sin barra inicial
    # En lugar de "/2026/04/11/" usamos "2026/04/11/"
    today_url = f"{today_date.replace('-', '/')}/"
    # La portada apunta siempre a la edición más nueva que exista, aunque se esté
    # reprocesando un día viejo (si no, el reproceso de atrasadas pisaría la de hoy).
    newest_url = history_entries[0]["url"] if history_entries else today_url
    latest_url = max(today_url, newest_url)
    
    context = {
        "latest": latest_url,
      "history": [entry["url"] for entry in history_entries[:30]],
      "history_entries": history_entries[:30],
        "site_name": "La Gran Crisis",
        "tagline": "Los datos no entran en pánico"
    }
    
    html_output = template.render(**context)
    index_path = DOCS_DIR / "index.html"
    
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(add_visit_counter(html_output))
    
    # El historial se actualiza junto con la portada. Si fallara, la edición del día sale igual.
    try:
        update_archive_page(history_entries)
    except Exception as e:
        logger.error(f"✗ No se pudo actualizar el historial: {type(e).__name__}: {e}")
    
    return index_path


def update_archive_page(history_entries: List[Dict]) -> Path:
    """
    Genera el historial (docs/archivo/index.html): todas las ediciones agrupadas por mes,
    de la más nueva a la más vieja. Recibe las entradas de _scan_history().
    """
    meses: List[Dict] = []
    primera = None
    for entry in history_entries:
        try:
            fecha = datetime.strptime(entry["url"], "%Y/%m/%d/")
        except ValueError:
            continue  # carpeta que no es una fecha
        nombre_mes = f"{MESES[fecha.month - 1].capitalize()} de {fecha.year}"
        if not meses or meses[-1]["nombre"] != nombre_mes:
            meses.append({"nombre": nombre_mes, "dias": []})
        meses[-1]["dias"].append({
            "url": entry["url"],
            "nombre": f"{DIAS[fecha.weekday()]} {fecha.day}",
            "sin_edicion": entry["missing_documented"],
        })
        primera = fecha
    
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True
    )
    html_output = env.get_template("archivo.html.j2").render(
        meses=meses,
        desde=f"{primera.day} de {MESES[primera.month - 1]} de {primera.year}" if primera else "",
        site_name="La Gran Crisis",
        tagline="Los datos no entran en pánico",
    )
    
    archive_path = DOCS_DIR / "archivo" / "index.html"
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with open(archive_path, "w", encoding="utf-8") as f:
        f.write(add_visit_counter(html_output))
    
    return archive_path


def _scan_history() -> List[Dict]:
    """
    Escanea el directorio docs/ para encontrar ediciones históricas.
    Retorna entradas con url relativa y bandera de faltante documentado.
    """
    history: List[Dict] = []
    
    if not DOCS_DIR.exists():
        return history
    
    for year in DOCS_DIR.iterdir():
        if not year.is_dir() or not year.name.isdigit() or len(year.name) != 4:
            continue
        for month in year.iterdir():
            if not month.is_dir() or not month.name.isdigit() or len(month.name) != 2:
                continue
            for day in month.iterdir():
                if not day.is_dir() or not (day / "index.html").exists():
                    continue

                # FIX: Path relativo sin barra inicial
                url = f"{year.name}/{month.name}/{day.name}/"
                missing_documented = False
                data_path = day / "data.json"
                if data_path.exists():
                    try:
                        payload = json.loads(data_path.read_text(encoding="utf-8"))
                        missing_documented = payload.get("status") == "missing_documented"
                    except (json.JSONDecodeError, OSError):
                        missing_documented = False

                history.append({
                    "url": url,
                    "missing_documented": missing_documented,
                })
    
        history.sort(key=lambda x: x.get("url", ""), reverse=True)
    return history


def render_fallback_page(date: str, error_msg: str, output_path: Path) -> Path:
    """
    Genera página de fallback minimalista cuando todo falla.
    """
    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>La Gran Crisis | {date}</title>
  <link rel="stylesheet" href="../../../static/style.css">
</head>
<body>
  <header class="masthead">
    <h1>LA GRAN CRISIS</h1>
    <p class="tagline">Los datos no entran en pánico</p>
    <time datetime="{date}" class="date">{date}</time>
    <span class="badge fallback">⚠️ Modo fallback</span>
  </header>
  <main>
    <section class="executive-summary">
      <h2>⚠️ Procesamiento temporalmente no disponible</h2>
      <p>Detalles técnicos: <code>{error_msg[:200]}</code></p>
      <p>La página se actualiza automáticamente. Volvé en unos minutos o consultá el <a href="../index.html">inicio</a>.</p>
    </section>
  </main>
  <footer>
    <p><a href="../index.html">← Inicio</a> | <a href="../index.html">Historial</a></p>
  </footer>
</body>
</html>"""
    
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(add_visit_counter(html))
    
    return output_path


def render_missing_page(date: str, reason: str, output_path: Path) -> Path:
    """
    Página de un día sin edición (faltante documentado). Dice por qué no hay edición,
    sin prometer que va a aparecer: no es una falla pasajera.
    """
    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>La Gran Crisis | {date}</title>
  <link rel="stylesheet" href="/static/style.css">
</head>
<body>
  <header class="masthead">
    <h1>LA GRAN CRISIS</h1>
    <p class="tagline">Los datos no entran en pánico</p>
    <time datetime="{date}" class="date">{date}</time>
    <span class="badge fallback">Faltante documentado</span>
  </header>
  <main>
    <section class="executive-summary">
      <h2>No hay edición de este día</h2>
      <p>{escape(reason)}</p>
      <p>Preferimos dejar el día sin edición antes que armar una con datos incompletos.</p>
    </section>
  </main>
  <footer>
    <p><a href="/">← Inicio</a> | <a href="/archivo/">Historial</a> | <a href="/TERMINOS_DE_USO.html">Términos de uso</a></p>
  </footer>
</body>
</html>"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(add_visit_counter(html))

    return output_path


# === Plantillas mínimas de fallback ===

_MINIMAL_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <title>{{ site_name }} | {{ date }}</title>
  <link rel="stylesheet" href="../../../static/style.css">
</head>
<body>
  <header class="masthead">
    <h1>{{ site_name }}</h1>
    <p class="tagline">{{ tagline }}</p>
    <time datetime="{{ date }}" class="date">{{ date }}</time>
  </header>
  {% if summary %}
  <section class="executive-summary">
    <h2>📋 Resumen Ejecutivo</h2>
    <p>{{ summary }}</p>
  </section>
  {% endif %}
  <main>
    {% for section_name, items in sections.items() %}
      {% if items %}
      <section class="news-section">
        <h3>{{ section_name.replace('_', ' ').title() }}</h3>
        {% for item in items %}
        <article class="card {{ 'verified' if item.verified else 'unverified' }}">
          <h4>{{ item.headline }}</h4>
          <p class="summary">{{ item.summary }}</p>
          <div class="meta">
            <span class="impact {{ item.impact|lower }}">● {{ item.impact }}</span>
            <span class="source">📎 <a href="{{ item.source_url }}">{{ item.source_name }}</a></span>
            <time class="item-time">{{ item.source_datetime }}</time>
          </div>
        </article>
        {% endfor %}
      </section>
      {% endif %}
    {% endfor %}
  </main>
</body>
</html>"""

_MINIMAL_INDEX_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <title>{{ site_name }} — Archivo</title>
  <link rel="stylesheet" href="static/style.css">
</head>
<body>
  <header class="masthead">
    <h1>{{ site_name }}</h1>
    <p class="tagline">{{ tagline }}</p>
  </header>
  <main>
    <p><a href="{{ latest }}">→ Ir al último resumen</a></p>
    <h2>Ediciones recientes</h2>
    <ul>
    {% for entry in history_entries %}
      <li>
        <a href="{{ entry.url }}">{{ entry.url }}</a>
        {% if entry.missing_documented %}
          <span class="badge fallback">Faltante documentado</span>
        {% endif %}
      </li>
    {% endfor %}
    </ul>
  </main>
</body>
</html>"""