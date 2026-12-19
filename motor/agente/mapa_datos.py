"""Mapa de datos del plan: quién crea cada dato y quién lo usa, antes de programar (m4312).

El caso: un sistema de panadería cuyo plan nombraba productos y recetas en el modelo de datos, pero ningún paso hacía la
pantalla donde se dan de alta. Se programó todo lo demás y la venta era imposible.

El plan de un sistema con pantallas y base de datos lleva ese mapa. De él sale un paso más («cada dato se da de alta desde el
menú») que solo se marca como hecho si el código lo cumple.
"""
from __future__ import annotations

import ast
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .datos_sin_alta import Tabla, es_prueba, tablas_y_altas
from .proyecto import archivos, relativa

PASO = "Cada dato se da de alta desde el menú: "
_GUARDA = re.compile(r"\b(?:crea\w*|dise[ñn]\w*|implement\w*|defin\w*|hace[rn]?|hag\w*|mont\w*|constru\w*|modela[rn]?|program\w*)\b.*"
                     r"\b(?:modelos?\s+de\s+datos|modelos|models?\.py|modelos?\.py|base\s+de\s+datos|bd|database|sqlite\w*|sqlalchemy|"
                     r"postgres\w*|mysql|tablas|esquema|entidades)\b", re.IGNORECASE)
_PANTALLA = re.compile(r"\b(?:pantallas?|webs?|flask|django|fastapi|html|templates?|plantillas?|interfa[zc]\w*|formularios?|tkinter|"
                       r"customtkinter|pyqt\d?|pyside\d?|ventanas?|frontend|panel|react|express|login|vistas?)\b", re.IGNORECASE)
_NADIE = re.compile(r"^\W*(?:|nadie|ningun[oa]?|no|no\s+se\s+.*|n/?a|por\s+definir|pendiente|desconocido)\W*$", re.IGNORECASE)
_SOLO = re.compile(r"autom|\bsol[oa]s?\b|\bel\s+sistema\b|\bsistema\b|\bal\s+(?:vender|cobrar|cerrar|guardar|registrar|facturar|crear|hacer)\b|"
                   r"\blista\s+fija\b|\bfij[oa]s?\b", re.IGNORECASE)
_INICIAL = re.compile(r"\binicial\w*|\bsemilla|\bseed|\binit_?db\b|\bdemo\b|\bde\s+ejemplo|\bde\s+prueba", re.IGNORECASE)
_EN_PANTALLA = re.compile(r"pantalla|formulario|men[úu]|bot[óo]n|ventana|p[áa]gina|secci[óo]n|/\w", re.IGNORECASE)
_CIERRE = re.compile(r"\b(?:tests?|prob\w*|prueb\w*|verific\w*|comprob\w*|revis\w*|readme|document\w*)\b|\.bat\b", re.IGNORECASE)
_SEMILLA = re.compile(r"(?:^|_)(?:seed|semillas?|sembrar|inicial(?:es)?|demo|ejemplos?|poblar|populate|fixtures?)(?:_|$)|"
                      r"^_*(?:init|inicializar|iniciar|crear|create|setup|preparar|cargar|load)_(?:db|bd|base\w*|datos|data\w*|tablas|tables|"
                      r"admin\w*)$", re.IGNORECASE)
_VACIAS = {"de", "del", "la", "las", "los", "el", "y", "e", "por", "en", "con", "datos", "tabla", "modelo"}
_PARTES = {"item", "items", "detalle", "detalles", "linea", "lineas"}


@dataclass
class Dato:
    nombre: str
    crea: str
    usa: str

    def linea(self) -> str:
        return f"* {self.nombre} | {self.crea} | {self.usa}"


def leer_mapa(datos: object) -> list[Dato]:
    """El mapa tal como lo mande el modelo: líneas «dato | quién lo crea y dónde | quién lo usa», listas u objetos."""
    if isinstance(datos, str):
        datos = datos.splitlines()
    elif isinstance(datos, dict):
        datos = [[k, *(v.values() if isinstance(v, dict) else v if isinstance(v, list) else [v])] for k, v in datos.items()]
    res = []
    for d in datos if isinstance(datos, list) else []:
        partes = list(d.values()) if isinstance(d, dict) else d if isinstance(d, list) else re.split(r"\s*(?:\||→|->|=>)\s*", str(d))
        partes = [re.sub(r"\s+", " ", str(x)).strip(" |*-").replace("—", "-") for x in partes]
        if len(partes) == 1 and ":" in partes[0]:
            partes = [x.strip() for x in partes[0].split(":", 1)]
        if partes and partes[0]:
            res.append(Dato(partes[0][:60], (partes[1] if len(partes) > 1 else "")[:120], " ".join(partes[2:])[:120]))
    return res


def mapa_guardado(lineas: list[str]) -> list[Dato]:
    return leer_mapa([l[2:] for l in lineas if l.startswith("* ")])


def _palabras(nombre: str) -> frozenset[str]:
    """«Lotes de producción», LoteProduccion y lotes_produccion dan lo mismo."""
    s = re.sub(r"(?<=[a-záéíóúñ])(?=[A-Z])", " ", re.sub(r"\(.*?\)", " ", nombre))
    s = unicodedata.normalize("NFD", s.lower()).encode("ascii", "ignore").decode()
    res = set()
    for w in re.findall(r"[a-z]+", s):
        if w not in _VACIAS:
            res.add(re.sub(r"(?:(?<=[rndlzj])es|s)$", "", w) if len(w) > 3 else w)
    return frozenset(res)


def necesita_mapa(pasos: list[str]) -> bool:
    return any(_GUARDA.search(p) for p in pasos) and any(_PANTALLA.search(p) for p in pasos)


def _nombrados(pasos: list[str]) -> list[str]:
    """Los datos que el plan enumera: «Implementar modelo de datos: Usuario, Producto, Receta»."""
    res = []
    for p in pasos:
        if ":" in p and _GUARDA.search(p.split(":", 1)[0]):
            trozos = [t.strip(" .") for t in re.split(r",|;|\s+[ye]\s+", re.sub(r"\(.*?\)", " ", p.split(":", 1)[1]))]
            trozos = [t for t in trozos if re.fullmatch(r"[A-ZÁÉÍÓÚÑa-záéíóúñ_]+(?: (?:de |del )?[A-ZÁÉÍÓÚÑa-záéíóúñ_]+)?", t)]
            if len(trozos) >= 3:
                res += trozos
    return res


def huecos(mapa: list[Dato], pasos: list[str]) -> list[str]:
    """Lo que el mapa deja sin resolver, escrito para el modelo."""
    res = [f"«{d.nombre}»: nadie lo crea. ¿Qué rol y en qué pantalla se da de alta?" for d in mapa if _NADIE.match(d.crea)]
    res += [f"«{d.nombre}»: solo sale de los datos iniciales. ¿Dónde se añade otro después? (si de verdad nunca cambia, pon «lista fija»)"
            for d in mapa if _INICIAL.search(d.crea) and not _EN_PANTALLA.search(d.crea) and not _SOLO.search(d.crea)]
    hay = [_palabras(d.nombre) for d in mapa]
    faltan = [n for n in dict.fromkeys(_nombrados(pasos))
              if (w := _palabras(n)) and not any(w <= h or h <= w for h in hay) and not w & _PARTES]
    if faltan:
        res.append(f"el plan nombra {', '.join(faltan)} y el mapa no: di quién lo crea y dónde.")
    return res


def _con_pantalla(d: Dato) -> bool:
    return not (_SOLO.search(d.crea) or _INICIAL.search(d.crea) or _NADIE.match(d.crea))


def con_paso_de_altas(pasos: list[str], mapa: list[Dato]) -> list[str]:
    """Los pasos con el de las altas antes de las pruebas y el cierre."""
    pasos = [p for p in pasos if not p.startswith(PASO.strip())]
    altas = [d for d in mapa if _con_pantalla(d)]
    if len(altas) < 2:
        return pasos
    i = len(pasos)
    while i and _CIERRE.search(pasos[i - 1]):
        i -= 1
    return [*pasos[:i], PASO + "; ".join(f"{d.nombre} ({d.crea})" for d in altas), *pasos[i:]]


# --- el mapa contra el código ---


def _funciones(p: Path, linea: int) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Las funciones que encierran la línea, de fuera adentro."""
    if p.suffix.lower() != ".py":
        return []
    try:
        arbol = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        return []
    return sorted((n for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.lineno <= linea <= (n.end_lineno or n.lineno)), key=lambda n: n.lineno)


def _ruta(f: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """La ruta web que atiende la función (decorador de Flask, FastAPI…)."""
    for d in f.decorator_list:
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in {"route", "get", "post", "put", "api_route"}:
            a = d.args[0] if d.args else next((k.value for k in d.keywords if k.arg in {"rule", "path"}), None)
            return str(a.value) if isinstance(a, ast.Constant) else ""
    return None


def solo_al_instalar(t: Tabla) -> bool:
    """Las únicas filas de la tabla las crean los datos iniciales."""
    for p, linea in t.altas:
        fs = _funciones(p, linea)
        if any(_ruta(f) is not None for f in fs):
            return False
        if not (_SEMILLA.search(p.stem) or any(_SEMILLA.search(f.name) for f in fs)):
            return False
    return bool(t.altas)


def sin_enlace(raiz: Path, t: Tabla) -> str:
    """La ruta de alta de la tabla si ninguna página la nombra; "" si alguna la nombra o no se puede saber."""
    paginas = {p: p.read_text(encoding="utf-8", errors="replace") for p in
               archivos(raiz, ".html", ".htm", ".jinja", ".j2", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte") if not es_prueba(p, raiz)}
    if not any(p.suffix.lower() in {".html", ".htm", ".jinja", ".j2"} for p in paginas):
        return ""
    sueltas = []
    for p, linea in t.altas:
        fs = _funciones(p, linea)
        f = next((f for f in reversed(fs) if _ruta(f) is not None), None)
        if f is None:
            if not (_SEMILLA.search(p.stem) or any(_SEMILLA.search(x.name) for x in fs)):
                return ""  # la crea una función suelta: no sé desde qué pantalla se llama
            continue
        ruta = _ruta(f) or ""
        # el JavaScript suele poner el prefijo aparte: api("/productos")
        fijo = [s for s in re.split(r"/|<[^>]*>|\{[^}]*\}", ruta) if s and not re.fullmatch(r"api|v\d+", s)]
        if not fijo:
            return ""
        # la página que pinta esta misma ruta no cuenta: su formulario se nombra a sí mismo
        propias = set(re.findall(r"""['"]([\w./-]+\.(?:html?|jinja|j2))['"]""", ast.unparse(f)))
        camino = r"[^\"'`\s]*".join(re.escape(s) for s in fijo)
        nombra = re.compile(rf"""url_for\(\s*['"](?:\w+\.)?{re.escape(f.name)}['"]|/{camino}""")
        if any(nombra.search(x) for q, x in paginas.items() if not any(relativa(q, raiz).endswith(h) for h in propias)):
            return ""
        sueltas.append(f"{ruta} ({relativa(p, raiz)}:{f.lineno})")
    return ", ".join(sorted(set(sueltas)))


def _tabla_de(d: Dato, tablas: dict[str, Tabla]) -> Tabla | None:
    w = _palabras(d.nombre)
    for t in tablas.values():
        if w in (_palabras(t.nombre), _palabras(t.modelo)):
            return t
    cerca = [t for t in tablas.values() if w and (w <= _palabras(t.nombre) or (_palabras(t.nombre) and _palabras(t.nombre) <= w))
             and not _palabras(t.nombre) & _PARTES]
    return cerca[0] if len(cerca) == 1 else None


def altas_que_faltan(raiz: Path, mapa: list[Dato]) -> tuple[list[str], list[str]]:
    """El mapa contra el código: (lo que falta, lo que no se puede confirmar)."""
    tablas = tablas_y_altas(raiz, raiz)
    if not tablas:
        return [], []
    faltan, dudas = [], []
    for d in mapa:
        t = _tabla_de(d, tablas)
        if t is None:
            if _con_pantalla(d):
                dudas.append(d.nombre)
            continue
        quien = f"«{d.nombre}» (en el plan: {d.crea})"
        if not t.creada:
            faltan.append(f"{quien}: nada en el código crea filas en {t.nombre}.")
        elif not _con_pantalla(d):
            continue
        elif solo_al_instalar(t):
            faltan.append(f"{quien}: {t.nombre} solo se llena con los datos iniciales; no hay pantalla para añadir otro.")
        elif ruta := sin_enlace(raiz, t):
            faltan.append(f"{quien}: la ruta de alta {ruta} existe, pero ninguna página la enlaza: no se puede llegar a ella.")
    return faltan, dudas
