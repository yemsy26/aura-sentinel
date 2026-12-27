"""Consultas SQL escritas en el código que piden columnas que la tabla no tiene.

La panadería r9 de m4320 leía ``v.tipo`` y ``v.metodo_pago`` de ``ventas``, que no existen: Historial y Reportes daban 500,
y la prueba con el navegador se quedó sin tiempo antes de abrirlas. Aquí cada consulta se prepara (sin ejecutarla) contra
una base en memoria con las tablas de la base del proyecto y las que crea el propio código.

Y las claves que se leen de una fila sin que su consulta las traiga (m4326: ``SELECT costo`` y después
``prod["costo_promedio"]``: la consulta está bien y la pantalla da 500 igual).
"""

from __future__ import annotations

import ast
import re
import sqlite3
from collections import Counter
from pathlib import Path

from .datos_sin_alta import bases_sqlite
from .proyecto import relativa

CONSULTA = re.compile(r"(?is)\s*(?:SELECT|INSERT|UPDATE|DELETE|WITH)\b")
ESQUEMA = re.compile(r"(?is)\s*(?:CREATE\s+(?:TABLE|UNIQUE\s+INDEX|INDEX|VIEW)|ALTER\s+TABLE)\b")
TIPO = re.compile(r"(?i)(?:TEXT|INTEGER|INT|REAL|NUMERIC|BLOB|VARCHAR(?:\(\d+\))?|BOOLEAN|FLOAT|DOUBLE|DECIMAL(?:\([\d, ]+\))?"
                  r"|DATE|DATETIME|TIMESTAMP)\b.*")
COLUMNA = re.compile(r"(?i)\w+\s+" + TIPO.pattern[4:])
FALTA = re.compile(r"no such column: ([\w.]+)|table (\w+) has no column named (\w+)")
TABLAS = re.compile(r"(?i)\b(?:FROM|JOIN|UPDATE|INTO)\s+([A-Za-z_]\w*)")
PIDEN = {"uno": "fila", "fetchone": "fila", "consultar": "lista", "fetchall": "lista"}
INOFENSIVAS = {"bool", "dict", "len", "print", "str", "list", "tuple", "repr", "jsonify", "render_template"}
SUMA = re.compile(r"(?i)\bSUM\s*\(")
ALIAS = re.compile(r"(?i)\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)(?:\s+(?:AS\s+)?(?!(?:ON|WHERE|LEFT|RIGHT|FULL|INNER|OUTER|CROSS|NATURAL|JOIN|GROUP|ORDER|"
                   r"USING|LIMIT|UNION|HAVING)\b)([A-Za-z_]\w*))?")
DE_UNA = re.compile(r"(?i)(?:\b([A-Za-z_]\w*)\.)?\b((?:precio|costo)(?:_unitario)?)\b")  # lo que vale una unidad
LINEAS = ("cargos", "venta_lineas", "pedido_lineas")  # las de la base: ahí la cantidad no siempre es 1


def _textos(arboles: dict[Path, ast.AST]) -> list[tuple[Path, int, str]]:
    return [(p, n.lineno, n.value) for p, a in arboles.items() for n in ast.walk(a)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) > 12]


def _aplicar(con: sqlite3.Connection, script: str) -> None:
    for trozo in script.split(";"):
        if ESQUEMA.match(trozo):
            try:
                con.execute(trozo)
            except sqlite3.Error:
                pass  # ya existía, o no es SQLite: lo que valga se queda


def _bases(raiz: Path, esquema_codigo: list[str]) -> list[sqlite3.Connection]:
    bases = []
    for real in bases_sqlite(raiz):
        try:
            tablas = [s for (s,) in real.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
                                                 "AND type IN ('table', 'view')")]
        except sqlite3.Error:
            continue
        mem = sqlite3.connect(":memory:")
        for s in tablas:
            _aplicar(mem, s)
        bases.append(mem)
    if not bases:
        bases.append(sqlite3.connect(":memory:"))
    for mem in bases:
        for s in esquema_codigo:
            _aplicar(mem, s)
    return bases


def _migradas(arboles: dict[Path, ast.AST]) -> set[str]:
    """Columnas que el código añade al arrancar con un ALTER TABLE armado a mano («tipo TEXT», o ("tipo", "TEXT"))."""
    nombres = set()
    for a in arboles.values():
        for n in ast.walk(a):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and COLUMNA.fullmatch(n.value.strip()):
                nombres.add(n.value.split()[0].lower())
            elif isinstance(n, (ast.Tuple, ast.List)):
                textos = [e.value.strip() for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                if any(TIPO.fullmatch(t) for t in textos):
                    nombres |= {t.lower() for t in textos if re.fullmatch(r"\w+", t) and not TIPO.fullmatch(t)}
    return nombres


def _falta(con: sqlite3.Connection, consulta: str) -> str | None:
    try:
        con.execute("EXPLAIN " + consulta)
    except sqlite3.ProgrammingError:
        return None  # faltan los parámetros: la consulta se preparó bien
    except sqlite3.Error as exc:
        m = FALTA.search(str(exc))
        return (m.group(1) or f"{m.group(2)}.{m.group(3)}") if m else None
    return None


def _tienen(con: sqlite3.Connection, consulta: str) -> str:
    """Las columnas de verdad de las tablas que nombra la consulta: sin ellas se corrige a ciegas (m4326)."""
    partes = []
    for tabla in dict.fromkeys(TABLAS.findall(consulta)):
        columnas = [f[1] for f in con.execute(f"PRAGMA table_info({tabla})")]
        if columnas:
            partes.append(f"{tabla} tiene: {', '.join(columnas)}")
    return f" ({'; '.join(partes[:3])})" if partes else ""


def _consulta(nodo: ast.AST, retocan: set[str], casa: dict | None = None) -> tuple[str, str] | None:
    """(«fila» o «lista», la consulta) si el nodo pide filas con un SELECT escrito tal cual, o a una función de casa que solo lo hace."""
    if not isinstance(nodo, ast.Call):
        return None
    f = nodo.func
    if casa and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and (suya := casa.get((f.value.id, f.attr))):
        return suya
    nombre = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
    tipo = PIDEN.get(nombre)
    if nombre in ("fetchone", "fetchall"):
        nodo = f.value if isinstance(f, ast.Attribute) else None
        if not (isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "execute"):
            return None
    if not tipo or nombre in retocan or not nodo.args:
        return None
    t = nodo.args[0]
    if isinstance(t, ast.Constant) and isinstance(t.value, str) and re.match(r"(?is)\s*(?:SELECT|WITH)\b", t.value):
        return tipo, t.value
    return None


def _trae(bases: list[sqlite3.Connection], consulta: str) -> set[str]:
    consulta = consulta.strip().rstrip(";")
    nombres: set[str] = set()
    for con in bases:
        for datos in ([None] * consulta.count("?"), dict.fromkeys(re.findall(r"[:@$](\w+)", consulta))):
            try:
                cursor = con.execute(consulta, datos)  # las tablas están vacías: solo se quieren los nombres
            except sqlite3.Error:
                continue
            nombres |= {d[0].lower() for d in cursor.description or ()}
            break
    return nombres


def _solo_se_lee(ambito: ast.AST, nombre: str) -> bool:
    """Si la fila se entrega a otra función o se le llama un método, quizá gane claves: ya no la describe la consulta."""
    for n in ast.walk(ambito):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == nombre and n.attr != "keys":
            return False
        if isinstance(n, ast.Call):
            quien = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
            dados = [*n.args, *[k.value for k in n.keywords]]
            if quien not in INOFENSIVAS and any(isinstance(a, ast.Name) and a.id == nombre for a in dados):
                return False
    return True


def _de_casa(arboles: dict[Path, ast.AST], retocan: set[str]) -> dict[tuple[str, str], tuple[str, str]]:
    """{("cuentas", "cargos_de"): ("lista", "SELECT * FROM cargos …")}: las funciones cuyo cuerpo es devolver una consulta."""
    halladas: dict[tuple[str, str], set] = {}
    for p, a in arboles.items():
        for f in getattr(a, "body", []):
            if isinstance(f, ast.FunctionDef) and not f.decorator_list:
                cuerpo = f.body[1:] if ast.get_docstring(f) else f.body
                suya = _consulta(cuerpo[0].value, retocan) if len(cuerpo) == 1 and isinstance(cuerpo[0], ast.Return) else None
                halladas.setdefault((p.stem, f.name), set()).add(suya)
    return {k: next(iter(v)) for k, v in halladas.items() if len(v) == 1 and None not in v}  # dos con el mismo nombre: no se sabe


def _clave(n: ast.AST) -> str | None:
    if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
        return n.slice.value
    return None


def _sin_la_columna(bases: list[sqlite3.Connection], consultas: list[str], clave: str) -> str:
    """m4333: ``cargo["origen"]`` sobre «cargos», que no la tiene: pedirla en el SELECT daría «no such column»."""
    nombradas = list(dict.fromkeys(t for c in consultas for t in TABLAS.findall(c)))
    columnas = [{f[0].lower() for con in bases for f in con.execute("SELECT name FROM pragma_table_info(?)", (t,))}
                for t in nombradas]
    if not columnas or not all(columnas) or any(clave.lower() in c for c in columnas):  # una que no se conoce (CTE): no se sabe
        return ""
    otras = sorted({f[0] for con in bases for f in con.execute(
        "SELECT m.name FROM sqlite_master m, pragma_table_info(m.name) c WHERE m.type = 'table' AND lower(c.name) = ?",
        (clave.lower(),))})
    return (f" ({', '.join(f'«{t}»' for t in nombradas)} no tiene «{clave}»"
            + (f"; la tiene {', '.join(f'«{t}»' for t in otras[:3])}" if otras else "") + ")")


def _claves_ajenas(raiz: Path, arboles: dict[Path, ast.AST], bases: list[sqlite3.Connection],
                   sueltos: set[str]) -> tuple[list[str], list[str]]:
    """(las que basta pedir en el SELECT, las que la tabla no tiene)."""
    retocan = {f.name for a in arboles.values() for f in ast.walk(a)  # un «uno» que añade claves a la fila no cuenta
               if isinstance(f, ast.FunctionDef) and f.name in PIDEN and any(
                   isinstance(n, ast.Dict) or (isinstance(n, ast.Subscript) and not isinstance(n.ctx, ast.Load))
                   or (isinstance(n, ast.Attribute) and n.attr in ("update", "setdefault")) for n in ast.walk(f))}
    vistos: dict[tuple, tuple[str, str]] = {}
    de_casa = _de_casa(arboles, retocan)
    for p, arbol in arboles.items():
        importados = {a.asname or a.name for n in ast.walk(arbol) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        casa = {k: v for k, v in de_casa.items() if k[0] in importados}
        for fn in ast.walk(arbol):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            puestas = {(_clave(n) or "").lower() for n in ast.walk(fn) if _clave(n) and not isinstance(n.ctx, ast.Load)}

            def mirar(ambito, variable, columnas, consultas):
                for n in ast.walk(ambito):
                    clave = _clave(n)
                    if clave is None or not (isinstance(n.value, ast.Name) and n.value.id == variable):
                        continue
                    if columnas and clave.lower() not in columnas | sueltos | puestas:
                        texto = (f'{relativa(p, raiz)}:{n.lineno} — lee {variable}["{clave}"], pero su consulta solo trae: '
                                 f'{", ".join(sorted(columnas))}')
                        vistos[(p, n.lineno, clave)] = (texto, _sin_la_columna(bases, consultas, clave))

            escritas = Counter(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
            asignadas: dict[str, list] = {}
            for n in ast.walk(fn):
                if (isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                        and (c := _consulta(n.value, retocan, casa))):
                    asignadas.setdefault(n.targets[0].id, []).append((c[0], _trae(bases, c[1]), c[1]))
            parametros = {a.arg for a in ast.walk(fn) if isinstance(a, ast.arg)}
            seguras = {v: (a[0][0], set().union(*[cols for _, cols, _ in a]), [q for _, _, q in a]) for v, a in asignadas.items()
                       if v not in parametros and escritas[v] == len(a) and all(cols for _, cols, _ in a)
                       and len({t for t, _, _ in a}) == 1}
            for v, (tipo, columnas, consultas) in seguras.items():
                if tipo == "fila" and _solo_se_lee(fn, v):
                    mirar(fn, v, columnas, consultas)
            for n in ast.walk(fn):
                if isinstance(n, (ast.For, ast.AsyncFor)):
                    bucles = [(n.target, n.iter)]
                elif isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                    bucles = [(g.target, g.iter) for g in n.generators]
                else:
                    continue
                for objetivo, fuente in bucles:
                    if not isinstance(objetivo, ast.Name):
                        continue
                    if isinstance(fuente, ast.Name):
                        tipo, columnas, consultas = (seguras.get(fuente.id, ("", set(), [])) if _solo_se_lee(fn, fuente.id)
                                                     else ("", set(), []))
                    elif c := _consulta(fuente, retocan, casa):
                        tipo, columnas, consultas = c[0], _trae(bases, c[1]), [c[1]]
                    else:
                        continue
                    veces = sum(isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store) and x.id == objetivo.id
                                for x in ast.walk(n))
                    if tipo == "lista" and veces == 1 and _solo_se_lee(n, objetivo.id):
                        mirar(n, objetivo.id, columnas, consultas)
    return [t for t, falta in vistos.values() if not falta], [t + falta for t, falta in vistos.values() if falta]


def _argumento(t: str, desde: int) -> str:
    """Lo que va dentro del paréntesis que ya se abrió."""
    hondo = 1
    for i in range(desde, len(t)):
        hondo += {"(": 1, ")": -1}.get(t[i], 0)
        if not hondo:
            return t[desde:i]
    return ""


def _sumas_sin_cantidad(raiz: Path, arboles: dict[Path, ast.AST], bases: list[sqlite3.Connection], inf) -> None:
    """m4333: el informe del taller sumaba ``cargo.precio``: tres repuestos a 10 contaban como 10."""
    graves, dudas = {}, {}
    for p, linea, t in _textos(arboles):
        if not SUMA.search(t) or re.search(r"(?i)producto_id\s+IS\s+NULL", t):  # solo servicios: van de uno en uno
            continue
        tablas: dict[str, set[str]] = {}
        for tabla, alias in ALIAS.findall(t):
            for nombre in {tabla, alias or tabla}:
                tablas.setdefault(nombre.lower(), set()).add(tabla.lower())
        sola = len(ALIAS.findall(t)) == 1 == len(re.findall(r"(?i)\bSELECT\b", t)) and not re.search(r"(?i)\bFROM\s+\w+(?:\s+\w+)?\s*,", t)
        for m in SUMA.finditer(t):
            dentro = _argumento(t, m.end())
            precio = DE_UNA.search(dentro)
            if not precio or re.search(r"(?i)cantidad|\bcant\b|unidades|\bqty\b|quantity", dentro):
                continue
            posibles = tablas.get(precio[1].lower(), set()) if precio[1] else set().union(*tablas.values()) if sola else set()
            if len(posibles) != 1:
                continue
            tabla = next(iter(posibles))
            columnas = {f[1].lower() for con in bases for f in con.execute(f"PRAGMA table_info({tabla})")}
            if not {"cantidad", precio[2].lower()} <= columnas:
                continue
            de = f"{precio[1]}." if precio[1] else ""
            donde = f"{relativa(p, raiz)}:{linea + t[:m.start()].count(chr(10))}"
            (graves if tabla in LINEAS else dudas)[donde] = f"{donde} SUM({dentro.strip()}) sobre «{tabla}»: SUM({de}cantidad * {de}{precio[2]})"
    mensaje = ("Se suma lo que vale una unidad sin multiplicar por la cantidad, así que 3 unidades a 10 cuentan como 10 y el total sale mal: "
               "{}. Multiplica dentro del SUM como se indica y comprueba el total con una cantidad mayor que 1")
    if graves:
        inf.errores.append(mensaje.format("; ".join(list(graves.values())[:6])))
    if dudas:
        inf.aviso_arriba(mensaje.format("; ".join(list(dudas.values())[:6])))


def consultas_rotas(raiz: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    textos = _textos(arboles)
    if not any("sqlite" in t.lower() for _, _, t in textos) and not any(isinstance(n, ast.alias) and "sqlite" in n.name
                                                                         for a in arboles.values() for n in ast.walk(a)):
        return
    esquema = sql + [t for _, _, t in textos if ESQUEMA.match(t)]
    bases = _bases(raiz, esquema)
    if not any(b.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0] for b in bases):
        return
    sueltos = _migradas(arboles)
    vistos = []
    # «"SELECT g.total " + desde»: sin su FROM es solo un trozo de la consulta, no se sabe a qué tabla pide nada
    trozos = {(p, n.lineno, n.value) for p, a in arboles.items() for b in ast.walk(a)
              if isinstance(b, ast.BinOp) and isinstance(b.op, ast.Add) for n in (b.left, b.right)
              if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    for p, linea, t in textos:
        if not CONSULTA.match(t) or "{" in t or "%s" in t or ((p, linea, t) in trozos and not re.search(r"(?i)\bFROM\b", t)):
            continue
        faltan = [_falta(b, t.strip().rstrip(";")) for b in bases]
        if not all(faltan):
            continue
        columna = faltan[0]
        if columna.split(".")[-1].lower() in sueltos:
            continue
        vistos.append(f"{relativa(p, raiz)}:{linea} — esta consulta pide la columna «{columna}», que la tabla no tiene: al usarla, "
                      f"la página o la API responde 500{_tienen(bases[0], t)}")
    solo_codigo = sqlite3.connect(":memory:")  # una base vieja en el disco no tiene lo que el código crea ya
    for texto in esquema:
        _aplicar(solo_codigo, texto)
    ajenas, ausentes = _claves_ajenas(raiz, arboles, [*bases, solo_codigo], sueltos)
    _sumas_sin_cantidad(raiz, arboles, [*bases, solo_codigo], inf)
    for b in [*bases, solo_codigo]:
        b.close()
    if ajenas:
        inf.errores.append("Se leen de una fila columnas que su consulta no trae (falla al usarse: 500): "
                           + "; ".join(ajenas[:6]) + ". Pide la columna en el SELECT, con el nombre que tiene en la tabla, o lee "
                           "la que sí trae")
    if ausentes:
        inf.errores.append("Se leen de una fila columnas que la tabla de su consulta no tiene (falla al usarse: 500): "
                           + "; ".join(ausentes[:6]) + ". No las pidas tal cual en el SELECT (daría «no such column»): lee la que "
                           "sí trae, tráela de la tabla que la tiene con un JOIN o con su propia consulta, calcúlala con «AS "
                           "nombre» o quita la lectura")
    if vistos:
        inf.errores.append("Consultas a columnas que no existen: " + "; ".join(vistos[:6])
                           + ". Usa los nombres de columna que tiene la tabla de verdad (mira el CREATE TABLE) o añade la columna "
                           "con su migración, y abre esa pantalla para comprobarlo")
