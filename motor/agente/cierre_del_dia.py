"""El cierre de caja del día que se repite, las ventas que entran después y los encargos sin cobrar (panadería m4319).

El cierre suma las ventas del día por la fecha y lo guarda, pero nada impedía cerrar otra vez ese día (las mismas ventas en dos
cierres) ni vender después de cerrar (esas ventas no salen en ningún cierre); y sumaba todos los encargos del día menos los
cancelados, aunque estuvieran sin entregar ni cobrar. Ante la duda no se dice nada: si hay turnos o aperturas, una
restricción UNIQUE o cualquier consulta del cierre por fecha, se da por comprobado.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

from .datos_sin_alta import bases_sqlite
from .local_unico import LOCALES
from .modelos_orm import altas_de, modelos_de
from .otro_local import alcance, suciedad, sucio
from .pedido_web import entre_parentesis
from .proyecto import relativa
from .sin_pantalla import rutas_de
from .stock_comun import columnas

CIERRE = re.compile(r"(?:cierres?|arqueos?|cortes?)_?(?:(?:de_?)?caja)?|cash_?(?:closes?|closings?|counts?)", re.IGNORECASE)
TURNO = re.compile(r"turno|apertura|abiert|hora_cierre|fecha_cierre|estado|shift|sesion|session|opened", re.IGNORECASE)
VENTA = re.compile(r"ventas?|sales?", re.IGNORECASE)
ENCARGO = re.compile(r"pedidos?|encargos?|orders?", re.IGNORECASE)
COBRO = re.compile(r"pagad|cobrad|anticipo|abono|pago|paid|payment|deposit|sena|seña", re.IGNORECASE)
ENTREGADO = re.compile(r"""["'](?:entregad[oa]s?|recogid[oa]s?|delivered|picked_?up|completad[oa]s?)["']""", re.IGNORECASE)
POR_FECHA = r"(?:WHERE|AND|ON)(?:(?!ORDER|GROUP|LIMIT)[^;\"'])*?\bfecha\w*\)?\s*(?:=|>=|<=|BETWEEN\b|LIKE\b|IN\b)"
ESPERADO = re.compile(r"(?i)ventas?(?:_\w+)?|total_(?:esperado|sistema|ventas?|calculado)|esperado\w*|expected\w*|sales\w*")
LEE_FECHA = {"fromisoformat", "strptime", "parse", "datetime", "date", "fromtimestamp", "to_datetime"}
HOY = re.compile(r"(?i)\b(?:today|hoy|now|utcnow|curdate)\b")
SOLO_CANCELADO = re.compile(r"""(?is)estado\s*(?:!=|<>)\s*['"]cancel\w*['"]|estado\s+NOT\s+IN\s*\(\s*['"]cancel\w*['"]\s*\)""")


def _funciones(arboles: dict[Path, ast.AST]) -> list[tuple[Path, ast.AST, str]]:
    res = []
    for p, arbol in arboles.items():
        lineas = p.read_text(encoding="utf-8", errors="replace").splitlines()
        res += [(p, f, "\n".join(lineas[f.lineno - 1:f.end_lineno])) for f in ast.walk(arbol)
                if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return res


def _guardados(t: str, clase: str | None, funciones: list[tuple[Path, ast.AST, str]], arboles: dict[Path, ast.AST]):
    """(archivo, función, columna, funciones que se ejecutan) de cada columna del cierre que se guarda con datos de la petición."""
    nombres, donde = {f.name: f for _, f, _ in funciones}, {id(f): p for p, f, _ in funciones}
    guarda = re.compile(rf"(?is)INSERT\s+INTO\s+[\"'`\[]?{re.escape(t)}\b[\"'`\]]?\s*\(([^)]*)\)")
    for r in rutas_de(arboles):
        if not re.search(r"\brequest\.|get_json", ast.unparse(r.funcion)):
            continue
        nodos = alcance(r.funcion, nombres)
        sucias = suciedad(nodos)
        for g in nodos:
            for c in (x for x in ast.walk(g) if isinstance(x, ast.Call)):
                pares = []
                if c.args and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str) and (m := guarda.search(c.args[0].value)) \
                        and len(c.args) > 1 and isinstance(c.args[1], (ast.Tuple, ast.List)):
                    pares = list(zip([x.strip().strip("\"'`[]").lower() for x in m.group(1).split(",")], c.args[1].elts))
                elif clase and (c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", None)) == clase:
                    pares = [(k.arg.lower(), k.value) for k in c.keywords if k.arg]
                for col, valor in pares:
                    if sucio(valor, sucias.get(id(g), set())):
                        yield donde.get(id(g)), g, col, nodos


def _tecleado(t: str, clase: str | None, funciones: list[tuple[Path, ast.AST, str]], arboles: dict[Path, ast.AST]):
    """(archivo, función, columna) si el cierre guarda lo vendido tal como llega en la petición (panadería m4320): lo que
    «espera» la caja lo teclea quien cierra y el cierre siempre cuadra."""
    for p, g, col, _ in _guardados(t, clase, funciones, arboles):
        if ESPERADO.fullmatch(col) and not re.search(r"(?i)contad|counted|real", col):
            return p, g, col
    return None


def _fecha_libre(t: str, clase: str | None, funciones: list[tuple[Path, ast.AST, str]], arboles: dict[Path, ast.AST]):
    """(archivo, función, columna) si el cierre guarda la fecha que llega en la petición sin convertirla ni compararla con hoy
    (panadería m4323: «xx» y 2030-01-01 se guardaban como cierre)."""
    for p, g, col, nodos in _guardados(t, clase, funciones, arboles):
        if not re.fullmatch(r"(?i)fecha\w*|date\w*", col):
            continue
        llamadas = [c for n in nodos for c in ast.walk(n) if isinstance(c, ast.Call)]
        lee = any((c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", "")) in LEE_FECHA for c in llamadas)
        contra_hoy = any(isinstance(c, ast.Compare) and HOY.search(ast.unparse(c)) for n in nodos for c in ast.walk(n))
        if not (lee and contra_hoy):
            return p, g, col
    return None


def _cadenas(f: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(f) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _esquema(base: Path, tabla: str, todo: str) -> str:
    """Cómo se crea la tabla y sus índices, en la base y en el código."""
    res = []
    for con in bases_sqlite(base):
        try:
            res += [s for (s,) in con.execute("SELECT sql FROM sqlite_master WHERE lower(tbl_name) = ? AND sql IS NOT NULL", (tabla,))]
        except sqlite3.Error:
            continue
    res += [entre_parentesis(todo, m.end()) for m in re.finditer(rf"(?i)CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?{re.escape(tabla)}\b[^(]*\(", todo)]
    res += re.findall(rf"(?i)CREATE\s+UNIQUE\s+INDEX[^;\"']*?\bON\s+[\"'`\[]?{re.escape(tabla)}\b", todo)
    return "\n".join(res)


def cierre_del_dia(raiz: Path, base: Path, arboles: dict[Path, ast.AST], sql: list[str], inf) -> None:
    funciones = _funciones(arboles)
    todo = "\n".join([*(t for _, _, t in funciones), *sql])
    cols, _ = columnas(base, [todo], arboles)
    clases = {c: set(map(str.lower, campos)) for c, campos in modelos_de(arboles).items()}
    altas = altas_de(arboles, modelos_de(arboles))
    for t in sorted(cols):
        if not CIERRE.fullmatch(t) or not any(c.startswith(("fecha", "date")) for c in cols[t]) \
                or any(TURNO.search(c) for c in cols[t]):
            continue
        clase = next((c for c in clases if c.lower() == t or c.lower() == t.replace("_", "")), None) \
            or next((c.name for q in arboles.values() for c in ast.walk(q) if isinstance(c, ast.ClassDef)
                     and c.name.lower().replace("s", "") == t.replace("_", "").replace("s", "")), None)
        nombres = [re.escape(t)] + ([re.escape(clase)] if clase else [])
        guarda = re.compile(rf"(?is)INSERT\s+INTO\s+[\"'`\[]?{re.escape(t)}\b")
        cierres = [(p, f, texto) for p, f, texto in funciones
                   if (any(guarda.search(s) for s in _cadenas(f)) or clase and any(a[1] in ast.walk(f) for a in altas if a[0] == clase))
                   and re.search(r"(?i)\bsum\s*\(", texto) and any(VENTA.search(s) and re.search(r"(?i)fecha|date", s) for s in _cadenas(f))]
        tecleado = _tecleado(t, clase, funciones, arboles)
        libre = _fecha_libre(t, clase, funciones, arboles)
        if not cierres and not tecleado and not libre:
            continue
        p, f = (tecleado or libre)[:2] if tecleado or libre else cierres[0][:2]
        donde = f"{relativa(p, raiz)}:{f.lineno}"
        mirado = re.search(rf"(?is)\bFROM\s+[\"'`\[]?{re.escape(t)}\b[^;\"']*?{POR_FECHA}", todo) or \
            re.search(r"(?i)UNIQUE", _esquema(base, t, todo)) or re.search(r"(?i)UniqueConstraint\([^)]*fecha", todo) or \
            re.search(rf"(?is)INSERT\s+OR\s+(?:IGNORE|REPLACE)\s+INTO\s+\W?{re.escape(t)}\b|\b{re.escape(t)}\b[^\"']*ON\s+CONFLICT", todo) or \
            clase and re.search(rf"(?s)\b{re.escape(clase)}\.(?:query\.filter_by\([^)]*\bfecha|fecha\w*\s*(?:==|>=|<=|\.between))", todo)
        fallos = []
        if tecleado:
            fallos.append(f"el cierre de caja guarda «{tecleado[2]}» tal como lo teclea quien cierra ({f.name}() lo recibe de la petición): no se "
                          "suma de las ventas guardadas, así lo guardado puede no tener nada que ver con lo vendido (99999 frente a 7,5 vendidos). Calcula lo esperado con SUM de las ventas "
                          "de ese local y día y pide a quien cierra solo lo contado")
        if not mirado:
            de = "ese local" if any(LOCALES.fullmatch(re.sub(r"^id_|_id$", "", c)) for c in cols[t]) else "ese día"
            fallos.append(f"el cierre de caja se puede hacer dos veces el mismo día: {f.name}() suma las ventas del día por fecha y guarda el "
                          f"cierre sin mirar si {de} ya cerró hoy, así las mismas ventas salen en dos cierres. Antes de guardar, comprueba que no "
                          "hay otro cierre de ese local y día (o pon UNIQUE(local, fecha))")
        if libre:
            fallos.append(f"el cierre guarda la fecha tal como llega en la petición: {libre[1].name}() no la convierte con date.fromisoformat/strptime "
                          "ni la compara con hoy, así un cierre de «xx» o de una fecha futura se guarda y no corresponde a ningún día. Valida que sea "
                          "una fecha real y no posterior a hoy y rechaza con 400 y un mensaje claro la que no lo sea")
        vende = re.compile(r"(?is)INSERT\s+INTO\s+[\"'`\[]?(?:ventas?|sales?)\b")
        ventas = [(q, g, x) for q, g, x in funciones if g is not f and not re.search(r"(?i)(?:^|[\\/_.])tests?(?:[\\/_.]|$)", f"{relativa(q, raiz)}/{g.name}")
                  and any(vende.search(s) for s in _cadenas(g))]
        cuidado = re.compile(rf"(?i)\b(?:{'|'.join(nombres)})\b|cierre|cerrad|closed|caja_abierta")
        reabre = re.search(rf"(?is)INSERT\s+OR\s+(?:IGNORE|REPLACE)\s+INTO\s+\W?{re.escape(t)}\b|ON\s+CONFLICT|UPDATE\s+\W?{re.escape(t)}\b", todo)
        al_dia = {id(g): "\n".join([x, *(ast.unparse(n) for n in alcance(g, {h.name: h for _, h, _ in funciones}))]) for q, g, x in ventas}
        if ventas and not reabre and not any(cuidado.search(al_dia[id(g)]) for q, g, x in ventas):
            q, g, _ = ventas[0]
            fallos.append(f"{g.name}() ({relativa(q, raiz)}:{g.lineno}) sigue aceptando ventas de ese día después del cierre: no salen en "
                          "ningún cierre. Al vender, rechaza la venta si la caja de ese local ya cerró hoy")
        for s in _cadenas(f):
            m = re.search(r"(?is)\bsum\s*\([^)]*\)[^;]*?\bFROM\s+[\"'`\[]?(\w+)", s)
            e = m and m.group(1).lower()
            if not e or not ENCARGO.fullmatch(e) or e not in cols or "estado" not in cols[e] or any(COBRO.search(c) for c in cols[e]):
                continue
            estados = len(re.findall(r"(?i)\bestado\b", s))
            if estados > 1 or estados == 1 and not SOLO_CANCELADO.search(s) or not ENTREGADO.search(todo):
                continue
            fallos.append(f"el cierre cuenta encargos sin entregar ni cobrar: {f.name}() suma {e} del día menos los cancelados, pero {e} no guarda "
                          "ningún cobro y pasa por otros estados hasta entregarse: la caja espera dinero que no ha entrado. Suma solo lo cobrado "
                          "(encargos entregados o con su pago apuntado) el día en que se cobra")
            break
        if fallos:
            inf.errores.append(f"{donde} — " + "; ".join(x[0].upper() + x[1:] if i == 0 else x for i, x in enumerate(fallos)))
        return
