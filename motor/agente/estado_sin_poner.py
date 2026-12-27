"""Un estado que el programa pregunta pero nadie pone (alquiler de eventos, 12-27): las reservas admitían 'cerrada', la
devolución solo se podía registrar en una cerrada y ninguna ruta cerraba; la prueba lo ponía con un UPDATE a mano y
pasaba. Solo se miran las columnas con sus valores declarados en un CHECK, y ante la duda no se dice nada."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .datos_sin_alta import es_prueba
from .proyecto import archivos, relativa

CREAR = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`\[]?(\w+)[\"`\]]?\s*\(", re.I)
VALORES = re.compile(r"\bCHECK\s*\(\s*(\w+)\s+IN\s*\(([^()]*)\)", re.I)
LITERAL = re.compile(r"'([^']*)'")
CAMBIA = re.compile(r"\bUPDATE\s+(?:OR\s+\w+\s+)?[\"`\[]?(\w+|\{\})[\"`\]]?\s+SET\b(.*?)(?=;|\bUPDATE\b|\Z)", re.I | re.S)
INSERTA = re.compile(r"\b(?:INSERT(?:\s+OR\s+\w+)?|REPLACE)\s+INTO\s+[\"`\[]?(\w+|\{\})[\"`\]]?\s*(?:\(([^()]*)\))?(.*?)(?=;|\bINSERT\b|\Z)",
                     re.I | re.S)
ESCRIBEN = ("update", "values", "insert", "create", "actualizar", "insertar", "crear", "guardar")
FORMULARIO = re.compile(r"<form\b[^>]*>.*?</form>", re.I | re.S)


def _leer(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace") if p.stat().st_size < 400_000 else ""
    except OSError:
        return ""


def _partes(texto: str) -> list[str]:
    """Separa por las comas que no están dentro de comillas ni paréntesis; corta donde se cierra uno que no se abrió."""
    partes, actual, hondo, comilla = [], "", 0, ""
    for c in texto:
        if comilla:
            comilla = "" if c == comilla else comilla
        elif c in "'\"":
            comilla = c
        elif c == "(":
            hondo += 1
        elif c == ")":
            if not hondo:
                break
            hondo -= 1
        elif c == "," and not hondo:
            partes.append(actual.strip())
            actual = ""
            continue
        actual += c
    return [*partes, actual.strip()]


def _hasta_where(trozo: str) -> str:
    """Lo que va antes del WHERE de fuera: el de una subconsulta no cierra el SET."""
    for m in re.finditer(r"\bWHERE\b", trozo, re.I):
        antes = trozo[:m.start()]
        if antes.count("(") <= antes.count(")"):
            return antes
    return trozo


def _es_filtro(formulario: str) -> bool:
    """Un formulario que solo busca: GET, o sin método y sin nada que lo mande desde JavaScript."""
    metodo = re.search(r"method\s*=\s*[\"']?(\w+)", formulario, re.I)
    if metodo:
        return metodo.group(1).lower() == "get"
    return not re.search(r"\bonsubmit\b|\bid\s*=", formulario.split(">", 1)[0], re.I)


def _cadenas(arbol: ast.AST):
    """Las cadenas del código con su línea; en una f-string, lo que se rellena queda como {}."""
    dentro = {id(v) for n in ast.walk(arbol) if isinstance(n, ast.JoinedStr) for v in n.values}
    for n in ast.walk(arbol):
        if isinstance(n, ast.JoinedStr):
            yield "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in n.values), n.lineno
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in dentro:
            yield n.value, n.lineno


def _sin_notas(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def _declarados(sqls: list[str]) -> tuple[dict, set]:
    """{(tabla, columna): valores del CHECK} y los (tabla, columna, valor) que entran solos por DEFAULT."""
    valores, de_serie = {}, set()
    for sql in sqls:
        for m in CREAR.finditer(sql):
            tabla = m.group(1).lower()
            for definicion in _partes(sql[m.end():]):
                nombre = re.match(r"[\"`\[]?(\w+)", definicion)
                defecto = re.search(r"\bDEFAULT\s+'([^']*)'", definicion, re.I)
                if nombre and defecto:
                    de_serie.add((tabla, nombre.group(1).lower(), defecto.group(1)))
                for c in VALORES.finditer(definicion):
                    valores[tabla, c.group(1).lower()] = set(LITERAL.findall(c.group(2)))
    return valores, de_serie


def _escrituras(sql: str) -> tuple[set, set]:
    """Lo que una sentencia escribe a la vista, y dónde escribe algo que solo se sabe al ejecutar (* = cualquiera)."""
    fijos, abiertos = set(), set()

    def apunta(tabla: str, columna: str, valor: str) -> None:
        fijos.update((tabla, columna, v) for v in LITERAL.findall(valor))
        if not re.fullmatch(r"'[^']*'|\d+|NULL", valor.strip(), re.I):
            abiertos.add((tabla, columna))

    def poner(tabla: str, trozo: str) -> None:
        for parte in _partes(_hasta_where(trozo)):
            m = re.match(r"[\"`\[]?(\w+)[\"`\]]?\s*=(.*)", parte, re.S)
            if m:
                apunta(tabla, m.group(1).lower(), m.group(2))
            else:  # la columna se arma al ejecutar
                abiertos.add((tabla, "*"))

    for m in CAMBIA.finditer(sql):
        poner("*" if m.group(1) == "{}" else m.group(1).lower(), m.group(2))
    for m in INSERTA.finditer(sql):
        tabla, cuerpo = "*" if m.group(1) == "{}" else m.group(1).lower(), m.group(3)
        conflicto = re.search(r"\bDO\s+UPDATE\s+SET\b(.*)", cuerpo, re.I | re.S)
        if conflicto:
            poner(tabla, conflicto.group(1))
        if m.group(2) is None:
            abiertos.add((tabla, "*"))
            continue
        columnas = [c.strip(" \t\r\n\"`[]").lower() for c in m.group(2).split(",")]
        filas = re.match(r"\s*VALUES\s*\(", cuerpo, re.I)
        if not filas:
            abiertos.update((tabla, c) for c in columnas)
            continue
        resto = cuerpo[filas.end():]
        while resto is not None:
            puestos = _partes(resto)
            if len(puestos) != len(columnas):
                abiertos.add((tabla, "*"))
                break
            for columna, valor in zip(columnas, puestos):
                apunta(tabla, columna, valor)
            otra = re.search(r"\)\s*,\s*\(", resto)
            resto = resto[otra.end():] if otra else None
    return fijos, abiertos


def _nombre(n: ast.AST) -> str:
    return n.attr if isinstance(n, ast.Attribute) else n.id if isinstance(n, ast.Name) else ""


def _por_objetos(arbol: ast.AST) -> tuple[set, set]:
    """Lo que se escribe sin SQL a mano: x.estado = …, Reserva(estado=…), actualizar({"estado": …}), setattr."""
    fijos, abiertos = set(), set()

    def apunta(columna: str, valor: ast.AST | None) -> None:
        if isinstance(valor, ast.Constant) and isinstance(valor.value, str):
            fijos.add(("*", columna.lower(), valor.value))
        else:
            abiertos.add(("*", columna.lower()))

    for n in ast.walk(arbol):
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            for destino in getattr(n, "targets", None) or [n.target]:
                if isinstance(destino, ast.Attribute):
                    apunta(destino.attr, n.value)
                elif isinstance(destino, ast.Subscript) and isinstance(destino.slice, ast.Constant):
                    apunta(str(destino.slice.value), n.value)
        elif isinstance(n, ast.Call):
            quien = _nombre(n.func)
            escribe = quien[:1].isupper() or quien.startswith(ESCRIBEN)
            if quien == "setattr" and len(n.args) == 3 and isinstance(n.args[1], ast.Constant):
                apunta(str(n.args[1].value), n.args[2])
            for k in n.keywords:
                if escribe and k.arg:
                    apunta(k.arg, k.value)
            for a in n.args:
                if escribe and isinstance(a, ast.Dict):
                    for clave, valor in zip(a.keys, a.values):
                        if isinstance(clave, ast.Constant):
                            apunta(str(clave.value), valor)
        elif isinstance(n, ast.Dict):
            for clave, valor in zip(n.keys, n.values):
                if isinstance(clave, ast.Constant) and isinstance(valor, ast.Constant) and isinstance(valor.value, str):
                    fijos.add(("*", str(clave.value).lower(), valor.value))
    return fijos, abiertos


def _puede_llegar(valor: str, arboles: dict, pantallas: dict) -> bool:
    """¿Aparece el valor en un sitio desde el que se podría mandar a guardar? Compararlo no cuenta."""
    for arbol in arboles.values():
        comparados = {id(x) for n in ast.walk(arbol) if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.Eq, ast.NotEq))
                      for x in (n.left, *n.comparators)}
        if any(isinstance(n, ast.Constant) and n.value == valor and id(n) not in comparados for n in ast.walk(arbol)):
            return True
    citado = rf"[\"']{re.escape(valor)}[\"']"
    for texto in pantallas.values():
        texto = FORMULARIO.sub(lambda m: "" if _es_filtro(m.group()) else m.group(), texto)
        if re.search(citado, re.sub(rf"[=!]=+\s*{citado}", "", texto)):
            return True
    return False


def _consultas(columna: str, valor: str, arboles: dict, pantallas: dict) -> list[tuple[Path, int]]:
    col, v = re.escape(columna), re.escape(valor)
    en_sql = re.compile(rf"\b{col}\s*(?:==?|!=|<>)\s*'{v}'|\b{col}\s+(?:NOT\s+)?IN\s*\([^)]*'{v}'", re.I)
    en_pantalla = re.compile(rf"\b{col}\b[\"'\]]{{0,2}}\s*[=!]=+\s*[\"']{v}[\"']")
    donde = []
    for p, arbol in arboles.items():
        for n in ast.walk(arbol):
            if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.Eq, ast.NotEq)):
                lados = (n.left, n.comparators[0])
                if (any(isinstance(x, ast.Constant) and x.value == valor for x in lados)
                        and any(re.search(rf"\b{col}\b", ast.unparse(x)) for x in lados if not isinstance(x, ast.Constant))):
                    donde.append((p, n.lineno))
        for texto, linea in _cadenas(arbol):
            sin_poner = re.sub(r"\bSET\b.*?(?=\bWHERE\b|\Z)|\bCHECK\s*\([^()]*\([^()]*\)\s*\)", " ", _sin_notas(texto), flags=re.I | re.S)
            if re.search(r"\b(?:SELECT|UPDATE|DELETE|WHERE)\b", sin_poner, re.I) and en_sql.search(sin_poner):
                donde.append((p, linea))
    for p, texto in pantallas.items():
        donde.extend((p, texto.count("\n", 0, m.start()) + 1) for m in en_pantalla.finditer(texto))
    return sorted(set(donde))


def estado_sin_poner(raiz: Path, base: Path, arboles: dict, sql: list[str], pantallas: dict, inf) -> None:
    sqls = [_sin_notas(t) for t in sql] + [_sin_notas(t) for a in arboles.values() for t, _ in _cadenas(a)]
    valores, de_serie = _declarados(sqls)
    if not valores:
        return
    fijos, abiertos = set(), set()
    for f, a in [*map(_escrituras, sqls), *map(_por_objetos, arboles.values())]:
        fijos |= f
        abiertos |= a
    forzados = {}
    for p in archivos(base, ".py"):
        if not es_prueba(p, raiz):
            continue
        try:
            arbol = ast.parse(_leer(p))
        except (SyntaxError, ValueError, RecursionError):
            continue
        for texto, linea in _cadenas(arbol):
            for escrito in _escrituras(_sin_notas(texto))[0]:
                forzados.setdefault(escrito, f"{relativa(p, raiz)}:{linea}")
    hallados = 0
    for (tabla, columna), posibles in sorted(valores.items()):
        for valor in sorted(posibles):
            if any((t, columna, valor) in fijos for t in (tabla, "*")) or (tabla, columna, valor) in de_serie:
                continue
            al_ejecutar = any((t, c) in abiertos for t in (tabla, "*") for c in (columna, "*"))
            if al_ejecutar and _puede_llegar(valor, arboles, pantallas):
                continue
            consultas = _consultas(columna, valor, arboles, pantallas)
            otras = [re.sub(r"(es|s)$", "", t) for (t, c), v in valores.items() if c == columna and valor in v and t != tabla]
            if otras:  # el mismo valor en otra tabla: solo cuenta lo que habla claramente de esta
                suya = re.sub(r"(es|s)$", "", tabla)
                consultas = [(p, n) for p, n in consultas
                             for t in [_leer(p).lower()] if suya in t and not any(o in t for o in otras)]
            prueba = forzados.get((tabla, columna, valor))
            if not consultas and not prueba:
                continue
            sitios = ", ".join(f"{relativa(p, raiz)}:{n}" for p, n in consultas[:3])
            pregunta = f" Se pregunta en {sitios}: lo que depende de ese estado no se puede usar nunca." if sitios else ""
            trampa = f" La prueba {prueba} lo pone a mano con SQL, por eso pasa." if prueba else ""
            inf.errores.append(f"{sitios.split(', ')[0] or prueba} — Nada en el programa pone {tabla}.{columna} = '{valor}'.{pregunta}{trampa} "
                               f"Añade la acción (ruta y botón) que deja el registro en '{valor}' y que la prueba pase por ella, sin SQL.")
            hallados += 1
            if hallados == 4:
                return
