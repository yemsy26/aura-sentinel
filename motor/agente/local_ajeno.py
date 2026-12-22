"""Rutas que guardan en el local que trae la petición sin mirar de cuál es quien la manda (panadería m4323).

En la panadería r11 cada empleado pertenece a un local (``current_user.local_id``), pero ventas, producción, mermas y cierres
leían ``local_id`` del formulario y lo guardaban tal cual: el cajero del Centro podía vender, producir o cerrar la caja del Norte
con solo cambiar un campo. La lista de locales de la pantalla estaba filtrada; la ruta que guarda, no.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .local_unico import LOCALES, Funcion
from .otro_local import SOLO_DUENO, alcance, de_local
from .pedidos_mal import de_la_peticion
from .proyecto import relativa
from .sin_pantalla import rutas_de

SUYO = r"\w*(?:local|sucursal|tienda|sede|branch|store|er[ií]a)\w*"
DEL_USUARIO = re.compile(rf"(?i)\b(?:current_user|g\.user|session|usuario|user)(?:\.get\(\s*['\"]|\[\s*['\"]|\.)\s*{SUYO}")
ESCRIBE = re.compile(r"(?is)^\s*(?:INSERT|UPDATE|REPLACE)\b")
SOLO_ADMIN = re.compile(r"(?i)\bnot\s+[\w.]*(?:admin|due[nñ]o|owner|super)\w*|\brol\w*\s*!=\s*['\"](?:admin|due[nñ]o|owner)")


def _es_local(nombre: str) -> bool:
    return de_local(nombre) or bool(LOCALES.fullmatch(nombre))


def _nombres(e: ast.AST) -> set[str]:
    return {x.id for x in ast.walk(e) if isinstance(x, ast.Name)}


def _solo_dueno(f: ast.AST) -> bool:
    """Decorador de rol solo para el dueño, o un «si no es admin, fuera» a la entrada."""
    for d in f.decorator_list:
        nombre = ast.unparse(d.func if isinstance(d, ast.Call) else d).split(".")[-1]
        if re.search(r"(?i)rol|role|permis|requiere|required|acceso|admin|due[nñ]o|owner", nombre) and not re.search(r"(?i)login|route|auth_req", nombre):
            roles = re.findall(r"['\"](\w+)['\"]", ast.unparse(d))
            if (roles and all(SOLO_DUENO.fullmatch(x) for x in roles)) or (not roles and SOLO_DUENO.search(nombre)):
                return True
    for s in f.body[:3]:
        if isinstance(s, ast.If) and SOLO_ADMIN.search(ast.unparse(s.test)) and any(isinstance(x, (ast.Return, ast.Raise)) for x in s.body[-1:]):
            return True
    return False


def _candidatas(f: ast.AST, sucias: set[str]) -> set[str]:
    """Nombres con el local que llega en la petición (`local_id = request.form[...]`, `sucursal = datos.get("sucursal_id")`)."""
    ids = {x for x in sucias if _es_local(x)}
    for n in ast.walk(f):
        if isinstance(n, ast.Assign):
            claves = {c.value for c in ast.walk(n.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)}
            if any(_es_local(k) for k in claves):
                ids |= {d.id for d in n.targets if isinstance(d, ast.Name) and d.id in sucias}
    return ids


def _escrituras(f: ast.AST, x: str) -> list[ast.Call]:
    """Los INSERT/UPDATE (o el modelo creado con ``local_id=x``) que reciben ese nombre tal cual."""
    r = []
    for c in (n for n in ast.walk(f) if isinstance(n, ast.Call)):
        if isinstance(c.func, ast.Attribute) and c.func.attr in ("execute", "executemany") and len(c.args) > 1 and isinstance(c.args[1], (ast.Tuple, ast.List)):
            sql = c.args[0].value if isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str) else ""
            if ESCRIBE.search(sql) and any(x in _nombres(e) and not DEL_USUARIO.search(ast.unparse(e)) for e in c.args[1].elts):
                r.append(c)
        elif isinstance(c.func, ast.Name) and c.func.id[:1].isupper() and any(k.arg and _es_local(k.arg) and x in _nombres(k.value) for k in c.keywords):
            r.append(c)
    return r


def _suyo(e: ast.AST, funciones: dict[str, ast.AST], propios: set[str]) -> bool:
    """¿La expresión trae el local de quien pide (directo, de un nombre que ya lo tiene o de una función de casa que lo lee)?"""
    if DEL_USUARIO.search(ast.unparse(e)) or _nombres(e) & propios:
        return True
    return any((h := funciones.get(c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", ""))) is not None and DEL_USUARIO.search(ast.unparse(h))
               for c in ast.walk(e) if isinstance(c, ast.Call))


def _vigilado(x: str, nodos: list[ast.AST], funciones: dict[str, ast.AST]) -> bool:
    """¿Se compara con el local de quien lo pide, se pisa con el suyo o se pasa a quien lo comprueba?"""
    propios: set[str] = set()
    for _ in range(2):
        propios |= {d.id for g in nodos for n in ast.walk(g) if isinstance(n, ast.Assign) and n.targets and _suyo(n.value, funciones, propios)
                    and not re.search(r"\brequest\.|get_json", ast.unparse(n.value)) for d in n.targets if isinstance(d, ast.Name) and d.id != x}
    for g in nodos:
        for n in ast.walk(g):
            if isinstance(n, ast.Compare) and x in _nombres(n) and _suyo(n, funciones, propios - {x}):
                return True
            if isinstance(n, ast.Assign) and any(isinstance(d, ast.Name) and d.id == x for d in n.targets):
                v = n.value
                if isinstance(v, ast.BoolOp) and isinstance(v.op, ast.Or):
                    partes = [v.values[0]]  # «lo suyo or lo que llegue»: manda el suyo
                elif isinstance(v, ast.IfExp):
                    partes = [v.test, v.body]  # «suyo if no es dueño else lo que llegue»
                else:
                    partes = [v]
                if any(_suyo(q, funciones, propios) and not re.search(r"\brequest\.|get_json", ast.unparse(q)) for q in partes):
                    return True
            if isinstance(n, ast.Call) and x in {y for a in [*n.args, *(k.value for k in n.keywords)] for y in _nombres(a)}:
                h = funciones.get(n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", ""))
                if h is not None and h is not nodos[0] and DEL_USUARIO.search(ast.unparse(h)) and not _escrituras(h, "\0"):
                    return True
    return False


def local_ajeno(raiz: Path, arboles: dict[Path, ast.AST], inf) -> None:
    codigo = "\n".join(ast.unparse(a) for a in arboles.values())
    if not (usuario := DEL_USUARIO.search(codigo)):
        return  # los usuarios no pertenecen a un local: elegirlo en el formulario es lo normal
    funciones = {f.name: f for a in arboles.values() for f in ast.walk(a) if isinstance(f, Funcion)}
    donde = {id(f): p for p, a in arboles.items() for f in ast.walk(a) if isinstance(f, Funcion)}
    hallazgos: list[tuple[Path, int, str, str]] = []
    for r in rutas_de(arboles):
        f = r.funcion
        if not re.search(r"\brequest\.|get_json", ast.unparse(f)) or _solo_dueno(f):
            continue
        nodos = alcance(f, funciones)
        for x in sorted(_candidatas(f, de_la_peticion(f, {a.arg for a in f.args.args}))):
            if (w := _escrituras(f, x)) and not _vigilado(x, nodos, funciones):
                hallazgos.append((donde.get(id(f), r.donde), w[0].lineno, f.name, x))
                break
    if hallazgos:
        p, linea, _, _ = hallazgos[0]
        lista = ", ".join(f"{n}() con «{x}»" for _, _, n, x in hallazgos[:6])
        inf.errores.append(f"{relativa(p, raiz)}:{linea} — {len(hallazgos)} ruta(s) guardan en el local que llega en la petición sin comprobar que sea el de "
                           f"quien la manda ({lista}), aunque cada usuario pertenece a un local («{usuario.group(0)[:50]}»): quien cambie ese campo registra "
                           "ventas, producción, mermas o cierres en otro local. Si no es el dueño, usa el local del usuario (o recházalo con 403 y un mensaje "
                           "claro) en vez de fiarte del campo; pruébalo entrando con un empleado de un local y mandando el id de otro")
