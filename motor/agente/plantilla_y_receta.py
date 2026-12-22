"""Lo que el código da por hecho y no está: la página sin archivo y la receta que solo tiene un local (m4318).

La panadería hecha de cero pintaba `tpv_historial.html`, que no existía: un error 500 en cuanto alguien llega. Y el arranque daba los mismos diez productos a tres locales pero las recetas solo al
primero, así que en los otros dos no se podía producir nada.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

from .datos_sin_alta import bases_sqlite
from .proyecto import archivos, relativa

PINTA = ("render_template", "TemplateResponse", "get_template")
RECETA = re.compile(r"recet|recipe|formula|escandall|\bbom\b", re.IGNORECASE)
LOCAL = re.compile(r"^(?:local|sucursal|tienda|sede|branch|store|shop)_?id$|^id_?(?:local|sucursal|tienda|sede)$", re.IGNORECASE)
NOMBRE = re.compile(r"^(?:nombre|name|descripcion|titulo)$", re.IGNORECASE)
MAXIMO = 5


def _sin_archivo(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    """render_template("tpv_historial.html") y no hay ningún archivo que se llame así."""
    hay = {"/" + relativa(p, raiz).replace("\\", "/").lower() for p in archivos(raiz, ".html", ".htm", ".jinja", ".jinja2", ".j2", ".xml", ".txt")}
    if not any(h.endswith((".html", ".htm", ".jinja", ".jinja2", ".j2")) for h in hay):
        return  # un proyecto sin páginas no las tiene aquí
    importa = {m.split(".")[0] for a in arboles.values() for n in ast.walk(a) if isinstance(n, (ast.Import, ast.ImportFrom))
               for m in ([x.name for x in n.names] if isinstance(n, ast.Import) else [n.module or ""])}
    codigo = " ".join(x.value for a in arboles.values() for x in ast.walk(a) if isinstance(x, ast.Constant) and isinstance(x.value, str) and "{%" in x.value)
    faltan: dict[str, str] = {}
    for p, a in arboles.items():
        protegidas = {id(x) for t in ast.walk(a) if isinstance(t, ast.Try) for s in t.body for x in ast.walk(s)
                      if any("TemplateNotFound" in ast.unparse(h) for h in t.handlers)}
        for n in ast.walk(a):
            if not (isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in PINTA) or id(n) in protegidas:
                continue
            nombre = next((x.value for x in (*n.args[:2], *(k.value for k in n.keywords if k.arg == "name")) if isinstance(x, ast.Constant) and isinstance(x.value, str)), "")
            corto = nombre.lower().lstrip("./")
            if not corto.endswith((".html", ".htm", ".jinja", ".jinja2", ".j2")) or any(h.endswith("/" + corto) for h in hay) or nombre in codigo:
                continue
            carpeta = corto.rpartition("/")[0]
            if carpeta and not any(f"/{carpeta}/" in h for h in hay) and any(m.lower().startswith("flask_") for m in importa):
                continue  # la trae la extensión: security/login_user.html
            faltan.setdefault(nombre, f"{relativa(p, raiz)}:{n.lineno}")
    if faltan:
        lista = ", ".join(f"«{k}» ({v})" for k, v in list(faltan.items())[:MAXIMO]) + (f" y {len(faltan) - MAXIMO} más" if len(faltan) > MAXIMO else "")
        inf.errores.append(f"El código pinta páginas que no existen: {lista}. Quien llegue ahí verá un error 500 (TemplateNotFound). "
                           "Crea esos archivos en la carpeta de plantillas o quita la ruta si ya no hace falta.")


def _receta_de_un_local(raiz: Path, inf) -> None:
    """Los mismos productos en tres locales y la receta solo en los del primero: en los otros no se puede producir."""
    for con in bases_sqlite(raiz):
        try:
            tablas = {t: [c[1] for c in con.execute(f'PRAGMA table_info("{t}")')] for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for p, cols in tablas.items():
                local, nombre = next((c for c in cols if LOCAL.match(c)), ""), next((c for c in cols if NOMBRE.match(c)), "")
                if not local or not nombre or "id" not in cols or RECETA.search(p):
                    continue
                uno = re.sub(r"(?<=[^aeiou])es$|s$", "", p.lower())
                for r, rc in tablas.items():
                    clave = next((c for c in rc if c.lower() in (f"{uno}_id", f"id_{uno}")), "")
                    if not clave or not RECETA.search(r) or any(LOCAL.match(c) for c in rc):
                        continue
                    con_receta = {i for (i,) in con.execute(f'SELECT DISTINCT "{clave}" FROM "{r}"')}
                    por_local: dict[object, tuple[set[str], set[str]]] = {}
                    for i, n, lo in con.execute(f'SELECT id, "{nombre}", "{local}" FROM "{p}" WHERE "{local}" IS NOT NULL'):
                        por_local.setdefault(lo, (set(), set()))[0 if i in con_receta else 1].add(str(n).strip().lower())
                    tienen = {n for si, _ in por_local.values() for n in si}
                    pelados = {lo: len(no & tienen) for lo, (si, no) in por_local.items() if not si and len(no & tienen) >= 2}
                    if pelados:
                        inf.errores.append(f"Las recetas («{r}») solo están puestas en los productos de un local: en {local} {', '.join(map(str, sorted(pelados, key=str)))} los mismos "
                                           f"productos ({max(pelados.values())}) no tienen ninguna, y allí no se puede producir ni se descuentan ingredientes. Da de alta la receta para el "
                                           "producto de cada local (o que la receta sea del producto y no del local), también en la base que ya existe.")
                        return
        except sqlite3.Error:
            continue


def plantilla_y_receta(raiz: Path, base: Path, arboles: dict[Path, ast.AST], inf) -> None:
    _sin_archivo(raiz, arboles, inf)
    _receta_de_un_local(base, inf)
