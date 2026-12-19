"""Páginas que salen sin formato: el HTML usa clases para las que el proyecto no tiene ninguna regla de CSS.

El caso (4.13.67, panadería): la hoja de estilos solo tenía las reglas del acceso; el panel, la venta y las tablas usaban
.header, .stat-card, .carrito... sin una sola regla. Las rutas respondían 200, las pruebas pasaban y la captura que se miró
fue la del login, que sí estaba bien. Leyendo los archivos se ve sin abrir nada.

Ante la duda no marca: las librerías de estilos (Bootstrap, Tailwind), los estilos que se compilan (SCSS) y las plantillas que
heredan de otra que no está en el proyecto lo apagan, y unas pocas clases sueltas sin regla son lo normal en una web sana.
"""
from __future__ import annotations

import re
from pathlib import Path

from .proyecto import archivos, relativa

MIN_CLASES, MIN_PARTE = 4, 0.4  # once sistemas reales bien hechos: como mucho 3 clases sin regla por página (m4311)
MAX_PAGINAS, MAX_CLASES = 8, 6

COMENTARIO = re.compile(r"(?s)/\*.*?\*/")
EN_LINEA = re.compile(r"(?is)<style\b[^>]*>(.*?)</style")
CLASE_CSS = re.compile(r"\.(-?[A-Za-z_][\w-]*)")
PREFIJO_CSS = re.compile(r"\[\s*class\s*[\^*|]=\s*[\"']?\s*([\w-]+)")
SELECTORES = re.compile(r"([^{};]+)\{")
SOLO_ETIQUETA = re.compile(r"([a-z][a-z0-9]*)(?:::?[\w-]+(?:\([^)]*\))?)*")
GENERALES = {"html", "body", "a", "img", "from", "to"}  # su regla no da formato a una página

HOJA = re.compile(r"(?is)<link\b(?=[^>]*\bstylesheet\b)[^>]*>")
IMPORTA_FUERA = re.compile(r"(?i)@import\s+(?:url\()?\s*[\"']?((?:https?:)?//[^\"')\s]+)")
ENLACE = re.compile(r"(?is)\bhref\s*=\s*(\"[^\"]*\"|'[^']*')")
FUENTES = re.compile(r"(?i)//(?:fonts\.(?:googleapis|gstatic|bunny)\.|use\.typekit|rsms\.me)")
ICONOS = re.compile(r"(?i)font-?awesome|bootstrap-icons|material.?(?:icons|symbols)|materialdesignicons|remixicon|boxicons"
                    r"|tabler-icons|ionicons|phosphor|lucide|feather")
CLASE_ICONO = re.compile(r"(?:fa|fas|far|fab|fal|bi|mdi|ri|bx|bxs|ti|ph|icon|material-icons|material-symbols)(?:-.*)?")
COMPILADOS = (".scss", ".sass", ".less", ".styl")
UTILIDADES = re.compile(r"(?i)cdn\.tailwindcss|@tailwindcss/browser|@tailwind\b|@import\s+[\"']tailwindcss|unocss|twind")

ETIQUETA = re.compile(r"<([a-zA-Z][\w-]*)\b((?:[^<>\"']|\"[^\"]*\"|'[^']*')*)>")
CLASES = re.compile(r"(?is)(?<![\w:.@\[-])class\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
CON_ESTILO = re.compile(r"(?i)(?<![\w:-])style\s*=")
HEREDA = re.compile(r"\{%-?\s*extends\s+[\"']([^\"']+)[\"']")
NOMBRE_CLASE = re.compile(r"-?[A-Za-z_][\w-]*")
# La clase que usa el JavaScript para encontrar el elemento no promete formato.
EN_TEXTO_JS = re.compile(r"([\"'`])((?:(?!\1)[^\n\\])*)\1")
POR_CLASE = re.compile(r"getElementsByClassName\(\s*[\"'`]([^\"'`]+)")


def _es_prueba(p: Path, raiz: Path) -> bool:
    partes = {x.lower() for x in p.relative_to(raiz).parts[:-1]}
    return bool({"tests", "test", "docs", "htmlcov"} & partes) or p.name.startswith("test_")


def _sin_plantilla(texto: str) -> str:
    """Quita lo que solo se sabe al servir la página: lo pegado a un {{ }}, a un {% if %} o a un ${ } no es un nombre de clase."""
    texto = re.sub(r"(?s)\{#.*?#\}|<!--.*?-->", " ", texto)
    texto = re.sub(r"(?s)[\w-]+-\{%.*?%\}.*?\{%-?\s*end\w+\s*-?%\}[\w-]*", " ", texto)
    texto = re.sub(r"(?s)\{%.*?%\}", " ", texto)
    return re.sub(r"(?s)[\w-]*(?:\{\{.*?\}\}|\$\{[^}]*\})[\w-]*", " ", texto)


def _leer(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


class _Reglas:
    """Lo que el CSS del proyecto sabe pintar: clases, principios de clase ([class^=...]) y etiquetas sueltas."""

    def __init__(self, css: str) -> None:
        css = COMENTARIO.sub(" ", css)
        self.clases = set(CLASE_CSS.findall(css))
        self.prefijos = tuple(PREFIJO_CSS.findall(css))
        sueltas = (SOLO_ETIQUETA.fullmatch(s.strip()) for m in SELECTORES.finditer(css) for s in m[1].split(","))
        self.etiquetas = {m[1] for m in sueltas if m} - GENERALES

    def pinta(self, clase: str) -> bool:
        return clase in self.clases or bool(self.prefijos) and clase.startswith(self.prefijos)


def _sin_regla(texto: str, reglas: _Reglas, ignora: set[str], iconos: bool) -> tuple[list[str], int]:
    """(clases sin regla en el orden de la página, cuántas clases distintas usa)."""
    usadas: dict[str, bool] = {}  # clase -> ¿algún elemento que la lleva tiene formato?
    for m in ETIQUETA.finditer(texto):
        atributos = m[2]
        nombres = {n for c in CLASES.finditer(atributos) for n in (c[1] or c[2] or "").split() if NOMBRE_CLASE.fullmatch(n)}
        formato = (m[1].lower() in reglas.etiquetas or bool(CON_ESTILO.search(atributos))
                   or any(reglas.pinta(n) for n in nombres))
        for n in sorted(nombres):
            if n not in ignora and not (iconos and CLASE_ICONO.fullmatch(n)):
                usadas[n] = usadas.get(n, False) or formato
    return [n for n, formato in usadas.items() if not formato], len(usadas)


def paginas_sin_formato(raiz: Path, base: Path, inf) -> None:
    """Error por las páginas de base cuyas clases no tienen, en buena parte, ninguna regla en todo el CSS del proyecto."""
    paginas = [p for p in archivos(raiz, ".html", ".htm", ".jinja", ".jinja2", ".j2") if not _es_prueba(p, raiz)]
    if not paginas or archivos(raiz, *COMPILADOS) or [*raiz.glob("tailwind.config.*"), *raiz.glob("uno.config.*")]:
        return
    html = {p: _leer(p) for p in paginas}
    hojas = archivos(raiz, ".css")
    guiones = {p: _leer(p) for p in archivos(raiz, ".js", ".mjs") if not _es_prueba(p, raiz)}
    enlaces = [(p, m[1].strip("\"' ")) for p, t in html.items() for h in HOJA.findall(t) if (m := ENLACE.search(h))]
    css = "\n".join([*map(_leer, hojas), *(b for t in [*html.values(), *guiones.values(), *map(_leer, archivos(raiz, ".py"))]
                                          for b in EN_LINEA.findall(t))])
    fuera = [e for _, e in enlaces if re.match(r"(?i)(?:https?:)?//", e)] + IMPORTA_FUERA.findall(css)
    if any(not FUENTES.search(e) and not ICONOS.search(e) for e in fuera) or UTILIDADES.search(css + "\n".join(html.values())):
        return  # las clases pueden venir de una librería que aquí no se ve
    iconos = any(ICONOS.search(e) for e in fuera)
    reglas = _Reglas(css)
    codigo = [*guiones.values(), *html.values()]
    ignora = {c for t in codigo for m in EN_TEXTO_JS.finditer(t) if "class" not in m[2] for c in CLASE_CSS.findall(m[2])}
    ignora |= {c for t in codigo for m in POR_CLASE.finditer(t) for c in m[1].split()}
    nombres = {p.name for p in paginas}

    malas = []
    for p, t in [*html.items(), *guiones.items()]:
        if not p.is_relative_to(base) or re.search(r"(?i)mail|correo", p.name):
            continue
        if (h := HEREDA.search(t)) and h[1].rsplit("/", 1)[-1] not in nombres:
            continue  # hereda de una plantilla de un paquete: su CSS no está aquí
        if p in html:
            t = re.sub(r"(?is)<style\b.*?</style\s*>", " ", t)
        faltan, usadas = _sin_regla(_sin_plantilla(t), reglas, ignora, iconos)
        if len(faltan) >= MIN_CLASES and len(faltan) >= MIN_PARTE * usadas:
            malas.append((p, faltan, usadas))
    if malas:
        malas.sort(key=lambda m: -len(m[1]))
        lista = "; ".join(f"{relativa(p, raiz)} ({len(f)} de {n} clases sin regla: {', '.join('.' + c for c in f[:MAX_CLASES])}"
                          f"{'…' if len(f) > MAX_CLASES else ''})" for p, f, n in malas[:MAX_PAGINAS])
        resto = f"; y {len(malas) - MAX_PAGINAS} más" if len(malas) > MAX_PAGINAS else ""
        donde = f"en {relativa(max(hojas, key=lambda h: h.stat().st_size), raiz)}" if hojas else "en una hoja de estilos"
        inf.errores.append(f"PÁGINAS SIN FORMATO: {lista}{resto}. Ningún CSS del proyecto tiene reglas para esas clases, así "
                           f"que el usuario las ve como texto suelto, sin diseño. Escribe {donde} las reglas que faltan (o usa "
                           "las clases que ya existen) y mira esas páginas por dentro con ver_pantalla.")
    _hojas_que_faltan(raiz, [(p, e) for p, e in enlaces if p.is_relative_to(base)], inf)


def _hojas_que_faltan(raiz: Path, enlaces: list[tuple[Path, str]], inf) -> None:
    """La plantilla enlaza una hoja de estilos que no está: la página responde 200 y sale en blanco y negro."""
    faltan: dict[str, str] = {}
    for p, e in enlaces:
        if "{" not in e:
            continue  # la ruta escrita tal cual ya la comprueban html_estatico y el recorrido
        m = re.search(r"[\"']([\w./-]+\.css)[\"']", e)
        if m and not any(True for _ in raiz.rglob(m[1].rsplit("/", 1)[-1])):
            faltan.setdefault(m[1], relativa(p, raiz))
    for hoja, pagina in faltan.items():
        inf.errores.append(f"{pagina} enlaza la hoja de estilos '{hoja}' y ese archivo NO existe: la página sale sin formato.")


# Lo mismo con la página ya pintada: cuenta el CSS que de verdad cargó y lo que escribió el JavaScript.
JS_SIN_FORMATO = r"""([generales, iconos]) => {
  const clases = new Set(), etiquetas = new Set(), prefijos = [];
  const mirar = (reglas) => { for (const r of reglas) {
    if (r.selectorText) {
      for (const m of r.selectorText.matchAll(/\.(-?[A-Za-z_][\w-]*)/g)) clases.add(m[1]);
      for (const m of r.selectorText.matchAll(/\[class[\^*|]=["']?([\w-]+)/g)) prefijos.push(m[1]);
      for (const s of r.selectorText.split(',')) {
        const m = s.trim().match(/^([a-z][a-z0-9]*)(::?[\w-]+(\([^)]*\))?)*$/);
        if (m && !generales.includes(m[1])) etiquetas.add(m[1]);
      }
    }
    if (r.styleSheet) { mirar(r.styleSheet.cssRules); } else if (r.cssRules) mirar(r.cssRules);
  } };
  try { for (const h of [...document.styleSheets, ...(document.adoptedStyleSheets || [])]) {
    if (h.href && new RegExp(iconos, 'i').test(h.href)) continue;
    mirar(h.cssRules);
  } } catch (e) { return null; }  // una hoja de otro sitio que no se deja leer: no se sabe qué clases pinta
  const usadas = new Map();
  for (const el of document.body ? document.body.querySelectorAll('[class]') : []) {
    const caja = el.getBoundingClientRect();
    if (el.closest('svg') || !caja.width || !caja.height) continue;
    const suyas = [...el.classList].filter((c) => /^-?[A-Za-z_][\w-]*$/.test(c) && !c.startsWith('js-'));
    const pinta = etiquetas.has(el.localName) || el.hasAttribute('style')
      || suyas.some((c) => clases.has(c) || prefijos.some((p) => c.startsWith(p)));
    for (const c of suyas) usadas.set(c, usadas.get(c) || pinta);
  }
  return [[...usadas].filter(([, pinta]) => !pinta).map(([c]) => c), usadas.size];
}"""


def sin_formato(pag) -> list[str]:
    """El problema de una página abierta en el navegador cuyas clases no pinta nadie, o []."""
    visto = pag.evaluate(JS_SIN_FORMATO, [sorted(GENERALES), f"{FUENTES.pattern[4:]}|{ICONOS.pattern[4:]}"])
    faltan = [c for c in visto[0] if not CLASE_ICONO.fullmatch(c)] if visto else []
    if not visto or len(faltan) < MIN_CLASES or len(faltan) < MIN_PARTE * visto[1]:
        return []
    return [(f"la página sale SIN FORMATO: {len(faltan)} de sus {visto[1]} clases no tienen ninguna regla en el CSS que cargó "
            f"({', '.join('.' + c for c in faltan[:MAX_CLASES])}{'…' if len(faltan) > MAX_CLASES else ''})")]
