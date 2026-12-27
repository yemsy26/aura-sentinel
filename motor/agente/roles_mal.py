"""Roles que la base de datos no admite. En m4336 el modelo cambió la clave «operario» de ROLES por «produccion»:
crear un mecánico daba «Elige un rol de la lista» y las consultas `rol = 'produccion'` no encontraban a nadie.
La lista de verdad es el CHECK (rol IN (...)) del esquema; sin él no se juzga nada."""

import ast
import re
from pathlib import Path

from .datos_sin_alta import es_prueba
from .proyecto import archivos, relativa

CHECK = re.compile(r"(?is)\bCHECK\s*\(\s*[\"`\[]?(?:rol|role)[\"`\]]?\s+IN\s*\(([^()]*)\)")
COLUMNA = re.compile(r"(?i)(?<![\w.])[\"`\[]?(?:rol|role)[\"`\]]?\s+(?:TEXT|VARCHAR|CHAR)\b")
VALOR = re.compile(r"""['"]([^'"{}%]*)['"]""")
ES_SQL = re.compile(r"(?i)\b(?:SELECT|UPDATE|DELETE|WHERE)\b")
SQL_IGUAL = re.compile(r"(?i)(?<![\w:])(?:\w+\.)?(?:rol|role)\s*(?:=|!=|<>)\s*'([^']*)'")
SQL_EN = re.compile(r"(?i)(?<![\w:])(?:\w+\.)?(?:rol|role)\s+(?:NOT\s+)?IN\s*\(((?:\s*'[^']*'\s*,?)+)\)")
JINJA_IGUAL = re.compile(r"""\b(?:rol|role)\b\s*(?:==|!=)\s*['"]([^'"]*)['"]""")
JINJA_EN = re.compile(r"""\b(?:rol|role)\b\s+(?:not\s+)?in\s*[\(\[]([^\)\]]*)[\)\]]""")
SELECTOR = re.compile(r"""(?is)<select[^>]*\bname\s*=\s*['"](?:rol|role)['"][^>]*>(.*?)</select>""")
OPCION = re.compile(r"""(?i)<option[^>]*\bvalue\s*=\s*['"]([^'"{}]*)['"]""")
PIDE_ROLES = re.compile(r"def\s+(exige|puede|autorizar)\s*\([^)]*\*\s*roles\b")
GENERICOS = {"", "todos", "todas", "all", "ninguno"}  # filtros de una lista, no roles


def _leer(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def _linea(texto: str, i: int) -> int:
    return texto.count("\n", 0, i) + 1


def _admitidos(codigos: dict[Path, str]) -> tuple[set[str], Path | None, int]:
    """Los roles de los CHECK y dónde está el primero; nada si alguna columna de rol no lleva CHECK."""
    admitidos, donde, linea, columnas, checks = set(), None, 0, 0, 0
    for p, texto in codigos.items():
        if p.suffix not in (".sql", ".py"):
            continue
        columnas += len(COLUMNA.findall(texto))
        for m in CHECK.finditer(texto):
            checks += 1
            admitidos |= set(VALOR.findall(m[1]))
            if donde is None:
                donde, linea = p, _linea(texto, m.start())
    return (admitidos, donde, linea) if checks and columnas <= checks else (set(), None, 0)


def _textos(nodo) -> list[str]:
    if isinstance(nodo, ast.Constant):
        return [nodo.value] if isinstance(nodo.value, str) else []
    if isinstance(nodo, (ast.Tuple, ast.List, ast.Set)):
        return [t for e in nodo.elts for t in _textos(e)]
    return []


def _es_rol(nodo) -> bool:
    """`rol`, `x.rol`, `fila["rol"]`, `fila.get("rol")`."""
    nombres = ("rol", "role")
    if isinstance(nodo, ast.Name):
        return nodo.id in nombres
    if isinstance(nodo, ast.Attribute):
        return nodo.attr in nombres
    if isinstance(nodo, ast.Subscript):
        return _textos(nodo.slice) in ([n] for n in nombres)
    if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "get" and nodo.args:
        return _textos(nodo.args[0]) in ([n] for n in nombres)
    return False


def _lista_de_roles(n: ast.Assign, admitidos: set[str]) -> list[str]:
    """Las claves de `ROLES = {...}` o de `ROLES = (...)`; solo si alguna es un rol de verdad (si no, es otra cosa)."""
    if not any(isinstance(t, ast.Name) and t.id.endswith("ROLES") for t in n.targets):
        return []
    v = n.value
    if isinstance(v, ast.Dict):
        claves = [t for k in v.keys if k is not None for t in _textos(k)]
    elif isinstance(v, (ast.Tuple, ast.List, ast.Set)):
        claves = [t for e in v.elts for t in _textos(e)[:1]]
    else:
        return []
    return claves if admitidos & set(claves) else []


def _en_python(texto: str, admitidos: set[str], piden: set[str]):
    try:
        arbol = ast.parse(texto)
    except (SyntaxError, ValueError):
        return
    for n in ast.walk(arbol):
        if isinstance(n, ast.Assign):
            yield from ((v, n.lineno) for v in _lista_de_roles(n, admitidos))
        elif isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
            if _es_rol(n.left):
                yield from ((v, n.lineno) for v in _textos(n.comparators[0]))
        elif isinstance(n, ast.Call):
            nombre = getattr(n.func, "id", getattr(n.func, "attr", ""))
            if nombre in piden:
                yield from ((v, n.lineno) for a in n.args for v in _textos(a))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and ES_SQL.search(n.value):
            yield from ((v, n.lineno) for v, _ in _en_sql(n.value))


def _en_sql(texto: str):
    for m in SQL_IGUAL.finditer(texto):
        yield m[1], _linea(texto, m.start())
    for m in SQL_EN.finditer(texto):
        yield from ((v, _linea(texto, m.start())) for v in VALOR.findall(m[1]))


def _en_plantilla(texto: str, piden: set[str]):
    for m in JINJA_IGUAL.finditer(texto):
        yield m[1], _linea(texto, m.start())
    listas = [JINJA_EN] + ([re.compile(rf"\b(?:{'|'.join(piden)})\(([^()]*)\)")] if piden else [])
    for patron in listas:
        for m in patron.finditer(texto):
            yield from ((v, _linea(texto, m.start())) for v in VALOR.findall(m[1]))
    for s in SELECTOR.finditer(texto):
        for m in OPCION.finditer(s[1]):
            yield m[1], _linea(texto, s.start(1) + m.start())


def roles_mal(raiz: Path, inf) -> None:
    codigos = {p: _leer(p) for p in archivos(raiz, ".sql", ".py", ".html", ".htm") if not es_prueba(p, raiz)}
    admitidos, esquema, linea_check = _admitidos(codigos)
    if not admitidos:
        return
    piden = {m[1] for p, t in codigos.items() if p.suffix == ".py" for m in PIDE_ROLES.finditer(t)}
    malos: dict[str, list[str]] = {}
    for p, texto in codigos.items():
        if p.suffix == ".py":
            usos = _en_python(texto, admitidos, piden)
        elif p.suffix == ".sql":
            usos = _en_sql(texto)
        else:
            usos = _en_plantilla(texto, piden)
        for valor, linea in usos:
            if valor not in admitidos and valor.lower() not in GENERICOS:
                sitio = f"{relativa(p, raiz)}:{linea}"
                if sitio not in malos.setdefault(valor, []):
                    malos[valor].append(sitio)
    for valor, sitios in malos.items():
        otros = f" (también en {', '.join(sitios[1:5])})" if sitios[1:] else ""
        inf.errores.append(
            f"{sitios[0]} — El rol «{valor}» no existe: la base de datos solo admite {', '.join(sorted(admitidos))} "
            f"({relativa(esquema, raiz)}:{linea_check}), así que no se puede guardar a nadie con «{valor}» ni buscar "
            f"por él{otros}. Para cambiar cómo se llama un rol en pantalla cambia solo el texto, no la clave; un rol "
            "nuevo de verdad va también en ese CHECK y en la lista de roles que revisa el programa.")
