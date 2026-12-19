"""Datos que el sistema necesita y que nadie puede crear (m4311).

El caso: un punto de venta con su pantalla de vender, su base y sus pruebas en verde... y ninguna forma de dar de alta un
producto, ni pantalla, ni ruta, ni datos iniciales. La venta es imposible y todo lo demás «funciona».

Se leen las tablas del proyecto (modelos de SQLAlchemy o CREATE TABLE) y quién mete filas en cada una. Ante la duda no marca:
cualquier uso de un modelo que no sea claramente de lectura cuenta como alta posible, y un INSERT con la tabla en una
variable apaga el detector entero.
"""
from __future__ import annotations

import ast
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .proyecto import archivos, relativa

INSERTA = re.compile(r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO)\s+[\"'`\[]?(\w+)?", re.IGNORECASE)
CREA_TABLA = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?(\w+)[\"'`\]]?\s*\(", re.IGNORECASE)
REFERENCIA = re.compile(r"\bREFERENCES\s+[\"'`\[]?(\w+)", re.IGNORECASE)
# Carga de datos que no se puede seguir leyendo: con esto no se sabe quién llena las tablas.
CARGA_OPACA = re.compile(r"\.to_sql\(|\bbulk_(?:insert|save)_|automap_base|metadata\.(?:tables|sorted_tables)|\.copy_from\("
                         r"|\bglobals\(\)\[|\bgetattr\(\s*(?:models|modelos)\b|\.executescript\(\s*(?:open|Path|\w+\.read)")
# Llamadas que reciben un modelo solo para leerlo.
LEEN = {"query", "get", "get_or_404", "one_or_404", "select", "select_from", "join", "outerjoin", "isinstance", "issubclass",
        "delete", "update", "exists", "aliased", "with_entities", "relationship", "joinedload", "count", "add_columns",
        "add_entity", "with_only_columns", "db_get", "scalar", "refresh"}


@dataclass
class Tabla:
    nombre: str
    donde: str  # archivo:línea
    modelo: str = ""
    necesita: dict[str, bool] = field(default_factory=dict)  # tabla a la que apunta -> obligatoria
    leida: bool = False
    altas: list[tuple[Path, int]] = field(default_factory=list)  # archivo y línea de cada sitio donde se crean filas

    @property
    def creada(self) -> bool:
        return bool(self.altas)


def es_prueba(p: Path, raiz: Path) -> bool:
    partes = p.relative_to(raiz).parts
    return p.name.startswith("test") or p.stem.endswith(("_test", ".test", ".spec")) or bool({"tests", "test"} & set(partes))


def _serpiente(nombre: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", nombre).lower()


def _modelo(clase: ast.ClassDef) -> str | None:
    """El nombre de la tabla de un modelo de SQLAlchemy; None si la clase no es un modelo."""
    tabla, columnas = "", False
    for n in clase.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            destino = n.targets[0] if isinstance(n, ast.Assign) else n.target
            nombre = destino.id if isinstance(destino, ast.Name) else ""
            if nombre == "__abstract__":
                return None
            if nombre == "__tablename__" and isinstance(n.value, ast.Constant):
                tabla = str(n.value.value)
            if n.value is not None and re.search(r"\b(Column|mapped_column)\(", ast.unparse(n.value)):
                columnas = True
    if not columnas or not clase.bases:
        return None
    return (tabla or _serpiente(clase.name)).lower()


def _apunta(clase: ast.ClassDef) -> list[tuple[str, bool]]:
    """Las tablas (o modelos) a las que apuntan las claves foráneas de la clase, y si son obligatorias."""
    res = []
    for n in clase.body:
        for c in ast.walk(n):
            if isinstance(c, ast.Call) and re.search(r"\bForeignKey$", ast.unparse(c.func)) and c.args:
                a = c.args[0]
                destino = str(a.value).split(".")[-2 if "." in str(a.value) else 0] if isinstance(a, ast.Constant) else (
                    "@" + a.value.id if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name) else "")
                if destino:
                    res.append((destino, bool(re.search(r"nullable\s*=\s*False", ast.unparse(n)))))
    return res


def _padres(arbol: ast.AST) -> dict[ast.AST, ast.AST]:
    return {h: n for n in ast.walk(arbol) for h in ast.iter_child_nodes(n)}


def _es_anotacion(n: ast.AST, padres: dict) -> bool:
    while (p := padres.get(n)) is not None and isinstance(p, (ast.Subscript, ast.BinOp, ast.Tuple, ast.arg, ast.AnnAssign,
                                                               ast.FunctionDef, ast.AsyncFunctionDef)):
        if isinstance(p, (ast.arg, ast.AnnAssign)):
            return p.annotation is n
        if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return p.returns is n
        n = p
    return False


def _uso(n: ast.AST, padres: dict, columnas: set[str]) -> str:
    """Qué hace el código con el modelo en este punto: "lee", "nada" o "crea" (todo lo que no sea claramente leer)."""
    p = padres.get(n)
    if isinstance(p, ast.Attribute):
        return "lee" if p.attr == "query" or p.attr in columnas else "crea"
    if _es_anotacion(n, padres):
        return "nada"
    if isinstance(p, ast.Call) and p.func is not n:
        f = p.func
        return "lee" if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")) in LEEN else "crea"
    return "crea"


def _leer_python(raiz: Path, rutas: list[Path]) -> dict[str, Tabla] | None:
    """Las tablas de los modelos con sus usos; None si algún archivo no se puede leer."""
    arboles = []
    for p in rutas:
        try:
            arboles.append((p, ast.parse(p.read_text(encoding="utf-8", errors="replace"))))
        except (SyntaxError, ValueError):
            return None
    tablas: dict[str, Tabla] = {}
    columnas: dict[str, set[str]] = {}
    clases = [(p, n) for p, a in arboles for n in ast.walk(a) if isinstance(n, ast.ClassDef)]
    for p, c in clases:
        if not (tabla := _modelo(c)):
            continue
        t = tablas[tabla] = Tabla(tabla, f"{relativa(p, raiz)}:{c.lineno}", c.name)
        columnas[c.name] = {d.id for n in c.body if isinstance(n, (ast.Assign, ast.AnnAssign))
                            for d in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(d, ast.Name)}
        for destino, obliga in _apunta(c):
            t.necesita[destino] = obliga or t.necesita.get(destino, False)
    por_modelo = {t.modelo: t for t in tablas.values()}
    for t in tablas.values():  # ForeignKey(Producto.id) apunta al modelo, no a la tabla
        t.necesita = {(por_modelo[d[1:]].nombre if d[1:] in por_modelo else "") if d.startswith("@") else d.lower(): o
                      for d, o in t.necesita.items()}
    for p, arbol in arboles:
        padres = _padres(arbol)
        for n in ast.walk(arbol):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:  # con otro nombre no se siguen sus usos
                    if a.asname and a.asname != a.name and a.name in por_modelo:
                        por_modelo[a.name].altas.append((p, n.lineno))
                continue
            nombre = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) else ""
            if nombre not in por_modelo or not isinstance(n.ctx, ast.Load):
                continue
            if isinstance(n, ast.Attribute) and n.value.id in por_modelo:
                continue  # Venta.Producto: una columna o relación de otro modelo
            uso = _uso(n, padres, columnas[nombre])
            if uso == "crea":
                por_modelo[nombre].altas.append((p, n.lineno))
            por_modelo[nombre].leida |= uso == "lee"
    return tablas


def _cuerpo(texto: str, desde: int) -> str:
    """Lo que va dentro del paréntesis que se abre justo antes de `desde`."""
    nivel = 1
    for i in range(desde, min(len(texto), desde + 8000)):
        nivel += {"(": 1, ")": -1}.get(texto[i], 0)
        if not nivel:
            return texto[desde:i]
    return texto[desde:desde + 8000]


def _leer_sql(raiz: Path, textos: dict[Path, str], tablas: dict[str, Tabla]) -> None:
    for p, texto in textos.items():
        for m in CREA_TABLA.finditer(texto):
            nombre = m.group(1).lower()
            t = tablas.setdefault(nombre, Tabla(nombre, f"{relativa(p, raiz)}:{texto.count(chr(10), 0, m.start()) + 1}"))
            cuerpo = _cuerpo(texto, m.end())
            for r in REFERENCIA.finditer(cuerpo):
                destino = r.group(1).lower()
                # «producto_id INTEGER NOT NULL REFERENCES productos(id)» o «FOREIGN KEY (producto_id) REFERENCES productos(id)»
                linea = cuerpo[cuerpo.rfind(",", 0, r.start()) + 1:r.end()]
                if col := re.search(r"FOREIGN\s+KEY\s*\(\s*[\"'`\[]?(\w+)", linea, re.IGNORECASE):
                    linea = next((c for c in cuerpo.split(",") if re.match(rf"\s*[\"'`\[]?{col.group(1)}\b", c)), "")
                obliga = bool(re.search(r"\bNOT\s+NULL\b", linea, re.IGNORECASE))
                t.necesita[destino] = obliga or t.necesita.get(destino, False)
    for t in tablas.values():
        lee = re.compile(rf"\b(?:FROM|JOIN)\s+[\"'`\[]?{re.escape(t.nombre)}\b", re.IGNORECASE)
        t.leida = t.leida or any(lee.search(x) for x in textos.values())


def _filas(raiz: Path, tablas: set[str]) -> dict[str, int]:
    """Filas que ya trae cada tabla en las bases SQLite del proyecto."""
    res: dict[str, int] = {}
    for p in archivos(raiz, ".db", ".sqlite", ".sqlite3"):
        try:
            wal = p.with_name(p.name + "-wal")  # sin él, immutable: leer una base en modo WAL deja archivos al lado
            modo = "mode=ro" if wal.exists() and wal.stat().st_size else "mode=ro&immutable=1"
            con = sqlite3.connect(f"{p.resolve().as_uri()}?{modo}", uri=True, timeout=1)
        except sqlite3.Error:
            continue
        try:
            hay = {n.lower(): n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for t in tablas & set(hay):
                res[t] = max(res.get(t, 0), con.execute(f'SELECT COUNT(*) FROM "{hay[t]}"').fetchone()[0])
        except sqlite3.Error:
            pass
        finally:
            con.close()
    return res


def tablas_y_altas(raiz: Path, base: Path) -> dict[str, Tabla] | None:
    """Las tablas del proyecto con los sitios donde se crean filas; None si leyendo el código no se puede saber."""
    rutas = [p for p in archivos(base, ".py", ".sql", ".js", ".mjs", ".ts") if not es_prueba(p, base)]
    textos = {p: p.read_text(encoding="utf-8", errors="replace") for p in rutas if p.stat().st_size < 2_000_000}
    if any(CARGA_OPACA.search(x) for x in textos.values()):
        return None
    tablas = _leer_python(base, [p for p in rutas if p.suffix.lower() == ".py"])
    if tablas is None:
        return None
    _leer_sql(raiz, textos, tablas)
    for p, texto in textos.items():
        for m in INSERTA.finditer(texto):
            if not m.group(1):
                return None  # la tabla va en una variable: no sé cuáles se llenan
            if m.group(1).lower() in tablas:
                tablas[m.group(1).lower()].altas.append((p, texto.count("\n", 0, m.start()) + 1))
    return tablas


def datos_sin_alta(raiz: Path, base: Path, inf) -> None:
    tablas = tablas_y_altas(raiz, base)
    if tablas is None:
        return
    sin_alta = {n for n, t in tablas.items() if not t.creada}
    if not sin_alta or len(sin_alta) == len(tablas):  # no crea nada: solo lee una base ajena
        return
    filas = _filas(base, sin_alta)
    for n in sorted(sin_alta):
        t = tablas[n]
        nombre = f"«{n}»" + (f" ({t.modelo})" if t.modelo else "")
        piden = sorted(h.nombre for h in tablas.values() if h.creada and h.necesita.get(n))
        if filas.get(n):
            if piden:
                inf.aviso_arriba(f"{t.donde}: nada en el código crea filas en {nombre}: solo existen las {filas[n]} que ya trae la "
                                 f"base, y {', '.join(piden)} las necesita. Quien lo use no podrá añadir más: falta su pantalla de alta.")
        elif piden:
            inf.errores.append(
                f"{t.donde}: {nombre} está vacía y NADIE puede llenarla: ni pantalla, ni ruta, ni datos iniciales crean una fila. "
                f"{', '.join(piden)} la necesita{'n' if len(piden) > 1 else ''} (clave obligatoria), así que esa parte del sistema es "
                "IMPOSIBLE de usar aunque las páginas abran. Añade su pantalla de alta (formulario + ruta que guarde), enlázala en "
                "el menú y haz el recorrido completo: crear el dato y usarlo.")
        elif t.leida:
            inf.aviso_arriba(f"{t.donde}: {nombre} se consulta pero nada crea filas en ella: lo que la usa siempre la verá vacía. "
                             "Añade su pantalla de alta, o quita lo que la consulta si sobra.")
