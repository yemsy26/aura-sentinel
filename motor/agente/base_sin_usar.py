"""Sobre la base de negocio, lo propio tiene que cobrar y gastar con las funciones de la base.

m4327 (taller sobre la base): las facturas cobradas no entraban en la caja, los repuestos no bajaban del inventario y la
portada seguía siendo la de la panadería. La app arrancaba y nada daba error.
"""
import ast
import re
from pathlib import Path

from .base_negocio import ORIGEN
from .datos_sin_alta import es_prueba
from .proyecto import archivos, relativa
from .sin_pantalla import de_la_base, rutas_de

COBRAN = {"caja.gasto_o_ingreso", "ventas.registrar", "ventas.vender", "ventas.anular", "pedidos.crear",
          "pedidos.entregar", "pedidos.cancelar", "cuentas.abonar", "cuentas.devolver_de_mas", "cuentas.anular"}
MUEVEN = {"inventario.mover", "inventario.comprar", "inventario.producir", "inventario.merma", "inventario.ajustar",
          "ventas.registrar", "ventas.vender", "ventas.anular", "pedidos.entregar", "cuentas.cargar_producto",
          "cuentas.quitar", "cuentas.anular"}
VENDEN = {"ventas.registrar", "ventas.vender", "pedidos.entregar",  # lo que llega a la portada de la base
          "cuentas.abrir", "cuentas.cargar", "cuentas.cargar_producto", "cuentas.abonar"}
CON_CUENTAS = (
    "No lleves tus propias facturas ni pagos: la cuenta de cliente de la base ya lo hace. `from nucleo import cuentas`; "
    "`cuenta_id = cuentas.abrir(sucursal_actual(), current_user.id, cliente, origen=\"orden\", origen_id=orden_id)` y "
    "`redirect(url_for(\"cuentas.detalle\", cuenta_id=cuenta_id))`: en esa pantalla ya se cargan repuestos y mano de obra "
    "y se cobra (o cuentas.cargar / cargar_producto / abonar). El dinero que sale (a un proveedor) es "
    "caja.anotar(..., \"gasto\", -monto, ...). Pruébalo: cobra y mira Caja e Informes")

SQL_CAJA = re.compile(r"\bINSERT\s+INTO\s+caja_movimientos\b", re.IGNORECASE)
SQL_STOCK = re.compile(r"\b(?:UPDATE|INSERT(?:\s+OR\s+\w+)?\s+INTO)\s+(?:existencias|movimientos)\b", re.IGNORECASE)
ALTA = re.compile(r"\bINSERT(?:\s+OR\s+\w+)?\s+INTO\s+(\w+)\s*\(([^)]*)\)", re.IGNORECASE)
TABLA_DE_COBROS = re.compile(r"cobro|pago|abono|recibo", re.IGNORECASE)
CATALOGO = re.compile(r"medio|forma|metodo|tipo|plan|concepto", re.IGNORECASE)
CON_MONTO = re.compile(r"\b(?:monto|importe|total|valor|pagado|cantidad_pagada)\b", re.IGNORECASE)
MARCA_PAGADO = re.compile(r"\bUPDATE\s+(\w+)\s+SET\b(?:(?!\bWHERE\b)[^;])*?\b(?:pagado|abonado|cobrado|anticipo)\s*=(?!\s*0\b)",
                          re.IGNORECASE)
CANCELADO = re.compile(r"""["'](?:cancelad|anulad)[oa]["']""", re.IGNORECASE)
REPUESTO = {"repuesto", "repuestos", "insumo", "pieza", "producto"}  # como valor suelto: «tipo» del formulario
ANTICIPO = re.compile(r"\banticipo\b", re.IGNORECASE)
FACTURA = re.compile(r"factura", re.IGNORECASE)
CON_TOTAL = re.compile(r"total|monto|importe", re.IGNORECASE)
COMPRAS = re.compile(r"compra|proveedor", re.IGNORECASE)
TABLA_DE_TRABAJO = re.compile(r"orden|trabajo|repar|servicio|cita|factura|repuesto", re.IGNORECASE)
CON_PRODUCTO = re.compile(r"\b(?:producto|insumo|repuesto|articulo|pieza)_id\b", re.IGNORECASE)
NO_GASTA = re.compile(r"presupuesto|cotiza|proforma|carrito|receta|combo|kit|paquete|composi|plantilla|compatib",
                      re.IGNORECASE)
DE_LA_BASE = {"existencias", "movimientos", "pedido_lineas"}  # los pedidos no descuentan hasta que se entregan
DE_NUCLEO = ("caja.", "cuentas.", "datos.", "inventario.", "pedidos.", "ventas.")


def _tipo_de_caja(n: ast.Call) -> str | None:
    """El `tipo` de un caja.anotar escrito tal cual; None si va en una variable."""
    valor = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == "tipo"), None)
    return valor.value if isinstance(valor, ast.Constant) else None


class _Funcion:
    def __init__(self, f: ast.AST, p: Path, alias: dict[str, str]):
        self.nombre, self.p = f.name, p
        self.nodo, self.alias = f, alias
        llamadas = [n for n in ast.walk(f) if isinstance(n, ast.Call)]
        nombres = [(_de_nucleo(ast.unparse(n.func), alias), n) for n in llamadas]
        self.llama = {x for x, _ in nombres}
        self.colas = {x.rsplit(".", 1)[-1] for x in self.llama}
        caja = [(x, _tipo_de_caja(n), n.lineno) for x, n in nombres if x in ("caja.anotar", "caja._anotar")]
        # Lo que la caja rechaza al ejecutarse (cobros) o lo que solo nucleo/ puede llamar.
        self.rechazadas = [(t, linea) for x, t, linea in caja if x == "caja._anotar" or t not in (None, "gasto", "ingreso")]
        self.gasta = any(x == "caja.anotar" and t in (None, "gasto") for x, t, _ in caja)
        self.textos = [(n.value, n.lineno) for n in ast.walk(f) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.sql = " ".join(t for t, _ in self.textos)


def _alias(arbol: ast.AST) -> dict[str, str]:
    """Cómo se llama en este archivo cada módulo o función de nucleo/."""
    res = {}
    for n in ast.walk(arbol):
        if isinstance(n, ast.ImportFrom) and n.module == "nucleo":
            res.update({a.asname or a.name: a.name for a in n.names})
        elif isinstance(n, ast.ImportFrom) and (n.module or "").startswith("nucleo."):
            res.update({a.asname or a.name: f"{n.module[7:]}.{a.name}" for a in n.names})
        elif isinstance(n, ast.Import):
            res.update({a.asname: a.name[7:] for a in n.names if a.asname and a.name.startswith("nucleo.")})
    return res


def _de_nucleo(nombre: str, alias: dict[str, str]) -> str:
    if nombre.startswith("nucleo."):
        return nombre[7:]
    cabeza, punto, cola = nombre.partition(".")
    return alias.get(cabeza, cabeza) + punto + cola


def _cierre(funciones: list[_Funcion], sirve) -> set[_Funcion]:
    """Las que lo hacen, ellas mismas o alguna función a la que llaman."""
    hacen = {f for f in funciones if sirve(f)}
    while True:
        nombres = {f.nombre for f in hacen}
        mas = {f for f in funciones if f not in hacen and f.colas & nombres}
        if not mas:
            return hacen
        hacen |= mas


def _bytes(p: Path) -> bytes:
    return p.read_bytes().replace(b"\r\n", b"\n")


def _propias(raiz: Path) -> tuple[list[_Funcion], list[str]]:
    """Las funciones y el código de lo que no es la base tal como se copió."""
    funciones, codigo = [], []
    for p in archivos(raiz, ".py"):
        origen = ORIGEN / p.relative_to(raiz)
        if es_prueba(p, raiz) or (origen.is_file() and _bytes(p) == _bytes(origen)):
            continue
        try:
            texto = p.read_text(encoding="utf-8", errors="replace")
            arbol = ast.parse(texto)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        alias = _alias(arbol)
        codigo.append(texto)
        funciones += [_Funcion(f, p, alias) for f in ast.walk(arbol) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)]
    return funciones, codigo


def _cobros(f: _Funcion) -> list[tuple[str, int]]:
    res = []
    for texto, linea in f.textos:
        res += [(m.group(1), linea) for m in ALTA.finditer(texto)
                if TABLA_DE_COBROS.search(m.group(1)) and not CATALOGO.search(m.group(1)) and CON_MONTO.search(m.group(2))]
        res += [(m.group(1), linea) for m in ALTA.finditer(texto)
                if ANTICIPO.search(m.group(2)) and not NO_GASTA.search(m.group(1))]
        res += [(m.group(1), linea) for m in MARCA_PAGADO.finditer(texto)]
    return res


def _lineas_con_producto(f: _Funcion) -> list[tuple[str, int]]:
    return [(m.group(1), linea) for texto, linea in f.textos for m in ALTA.finditer(texto)
            if CON_PRODUCTO.search(m.group(2)) and re.search(r"\bcantidad\b", m.group(2), re.IGNORECASE)
            and m.group(1).lower() not in DE_LA_BASE and not NO_GASTA.search(m.group(1))]


def _datos(n: ast.AST) -> set[str]:
    """Las variables que entran en una expresión, sin los nombres de lo que se llama ni lo que trae la petición."""
    if isinstance(n, ast.Name):
        return {n.id} - {"request", "session", "current_user"}
    if isinstance(n, ast.Call):
        hijos = [*n.args, *(k.value for k in n.keywords)]
        if isinstance(n.func, ast.Attribute) and n.func.attr == "get":  # fila.get("producto_id")
            hijos.append(n.func.value)
    else:
        hijos = list(ast.iter_child_nodes(n))
    return set().union(*map(_datos, hijos))


def _arg(n: ast.Call, i: int, nombre: str) -> list[ast.expr]:
    return n.args[i:i + 1] or [k.value for k in n.keywords if k.arg == nombre]


def _resta(n: ast.Call) -> bool:
    """Un inventario.mover que saca (`-cantidad`): el que devuelve no descuenta dos veces nada."""
    return any(isinstance(x, ast.UnaryOp) and isinstance(x.op, ast.USub)
               for c in _arg(n, 2, "cantidad") for x in ast.walk(c))


def _una_u_otra(f: ast.AST, a: ast.AST, b: ast.AST) -> bool:
    """Las dos llamadas nunca corren juntas: están en ramas distintas de un if, o una en una rama que ya sale."""
    for n in ast.walk(f):
        if not isinstance(n, ast.If):
            continue
        ramas = [(r, {id(x) for s in r for x in ast.walk(s)}) for r in (n.body, n.orelse)]
        for x, y in ((a, b), (b, a)):
            if id(x) in ramas[0][1] and id(y) in ramas[1][1]:
                return True
            if any(id(x) in suyas and isinstance(r[-1], (ast.Return, ast.Raise, ast.Continue)) and y.lineno > n.end_lineno
                   for r, suyas in ramas):
                return True
    return False


def _misma_pieza(f: _Funcion, mueven: set[str], cargan: set[str]) -> bool:
    """La misma pieza llega a la cuenta y además sale del inventario aparte. `mueven` y `cargan` son los ayudantes propios."""
    viene: dict[str, set[str]] = {}  # producto = inventario.producto(pid), pid = fila["producto_id"]
    for n in ast.walk(f.nodo):
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and (
                isinstance(n.value, (ast.Name, ast.Subscript))
                or isinstance(n.value, ast.Call) and _de_nucleo(ast.unparse(n.value.func), f.alias) == "inventario.producto"):
            viene.setdefault(n.targets[0].id, set()).update(_datos(n.value))

    def pieza(exprs: list[ast.expr]) -> set[str]:
        vistas = set().union(*map(_datos, exprs))
        cola = list(vistas)
        while cola:
            mas = viene.get(cola.pop(), set()) - vistas
            vistas |= mas
            cola += mas
        return vistas

    al_mover, al_cargar = [], []  # (llamada, de qué pieza, si es la función de la base y no un ayudante)
    for n in ast.walk(f.nodo):
        if not isinstance(n, ast.Call):
            continue
        x = _de_nucleo(ast.unparse(n.func), f.alias)
        todo = [*n.args, *(k.value for k in n.keywords)]
        propia = "" if x.startswith(DE_NUCLEO) else x.rsplit(".", 1)[-1]
        if x == "inventario.mover" and _resta(n):
            al_mover.append((n, pieza(_arg(n, 1, "producto_id")), True))
        elif x == "cuentas.cargar_producto":
            al_cargar.append((n, pieza(_arg(n, 2, "producto_id")), True))
        elif x == "cuentas.cargar":  # con el nombre o el precio del producto
            al_cargar.append((n, pieza(_arg(n, 2, "concepto") + _arg(n, 3, "precio")), True))
        elif propia in mueven:
            al_mover.append((n, pieza(todo), False))
        elif propia in cargan:
            al_cargar.append((n, pieza(todo), False))
    return any((uno or otro) and a & b and not _una_u_otra(f.nodo, m, c) for m, a, uno in al_mover for c, b, otro in al_cargar)


def _carga_de_la_tabla(f: _Funcion, lee: re.Pattern, lectoras: set[str]) -> bool:
    """`for x in consultar("SELECT … FROM tabla"): cuentas.cargar_producto(…, x["producto_id"], …)`."""
    filas: set[str] = set()
    for _ in range(3):  # filas = consultar(…); for x in filas; y = x["producto_id"]
        for n in ast.walk(f.nodo):
            if isinstance(n, ast.Assign):
                fuente, destinos = n.value, n.targets
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                fuente, destinos = n.iter, [n.target]
            else:
                continue
            if any(isinstance(x, ast.Constant) and isinstance(x.value, str) and lee.search(x.value)
                   or isinstance(x, ast.Name) and x.id in filas
                   or isinstance(x, ast.Call) and ast.unparse(x.func).rsplit(".", 1)[-1] in lectoras
                   for x in ast.walk(fuente)):
                filas |= {x.id for d in destinos for x in ast.walk(d) if isinstance(x, ast.Name)}
    return any(isinstance(n, ast.Call) and _de_nucleo(ast.unparse(n.func), f.alias) in ("cuentas.cargar", "cuentas.cargar_producto")
               and any(_datos(a) & filas for a in [*n.args, *(k.value for k in n.keywords)])
               for n in ast.walk(f.nodo))


def pantallas_de_la_base(raiz: Path, direcciones: list[str]) -> set[str]:
    """De las direcciones que abrió el recorrido, las que sirve la base tal como vino. Lo que enseñan lo decidió ella
    (BASE.md: los pedidos y las cuentas de la sucursal los ve quien atiende): no se le avisa al modelo."""
    raiz, arboles, leidas = raiz.resolve(), {}, {}
    for p in archivos(raiz, ".py"):
        try:
            arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
    rutas = [(re.compile("[^/]+".join(map(re.escape, re.split(r"<[^>]+>", r.regla.rstrip("/"))))), de_la_base(raiz, r, leidas))
             for r in rutas_de(arboles) + rutas_de(arboles, lecturas=True)]
    res = set()
    for d in direcciones:
        sirven = [de_base for patron, de_base in rutas if patron.fullmatch(d.split("?")[0].rstrip("/"))]
        if sirven and all(sirven):
            res.add(d)
    return res


def _portada_de_la_base(raiz: Path, codigo: list[str]) -> bool:
    iguales = all((raiz / r).is_file() and _bytes(raiz / r) == _bytes(ORIGEN / r)
                  for r in ("vistas/inicio.py", "plantillas/inicio.html"))
    return iguales and not any(re.search(r"\.route\(\s*['\"]/['\"]|view_functions\[", t) for t in codigo)


def base_sin_usar(raiz: Path, inf) -> None:
    caja, inventario = raiz / "nucleo" / "caja.py", raiz / "nucleo" / "inventario.py"
    if not (caja.is_file() and inventario.is_file() and (raiz / "propio").is_dir()):
        return
    funciones, codigo = _propias(raiz)

    cobran = _cierre(funciones, lambda f: f.llama & COBRAN or f.gasta or f.rechazadas or SQL_CAJA.search(f.sql))
    cobros = [(f, t, linea) for f in funciones for t, linea in _cobros(f)]
    if sueltos := [x for x in cobros if x[0] not in cobran]:
        f, tabla, linea = sueltos[0]
        inf.errores.append(
            f"{relativa(f.p, raiz)}:{linea} — El cobro no llega a la caja ni a los informes: aquí se guarda en «{tabla}» y "
            f"no se llama a cuentas.abonar. {CON_CUENTAS}")

    a_mano = [(f, linea) for f in funciones if f.p.relative_to(raiz).parts[0] != "nucleo"
              for linea in [n for _, n in f.rechazadas] + [n for t, n in f.textos if SQL_CAJA.search(t)]]
    if a_mano:
        f, linea = a_mano[0]
        inf.errores.append(
            f"{relativa(f.p, raiz)}:{linea} — Lo que paga un cliente no se anota a mano en la caja: caja.anotar solo admite "
            "\"gasto\" e \"ingreso\" sueltos (con otro tipo da RuntimeError), caja._anotar es de nucleo/ y escribir en "
            f"caja_movimientos se salta los informes. {CON_CUENTAS}")

    usa_cuentas = any(x.startswith("cuentas.") for f in funciones for x in f.llama)
    venden = _cierre(funciones, lambda f: f.llama & VENDEN)
    facturas = [(f, m.group(1), linea) for f in funciones if f not in venden
                for texto, linea in f.textos for m in ALTA.finditer(texto)
                if FACTURA.search(m.group(1)) and CON_TOTAL.search(m.group(2)) and not COMPRAS.search(m.group(1))]
    if facturas and not (sueltos or a_mano or usa_cuentas):
        f, tabla, linea = facturas[0]
        inf.errores.append(
            f"{relativa(f.p, raiz)}:{linea} — La factura es la cuenta de cliente: aquí se guarda en «{tabla}» y no se usa "
            f"cuentas, así que no sale en los informes ni en lo que está por cobrar. {CON_CUENTAS}")

    # m4329 (las dos corridas): el estado pasaba a «cancelado» y la cuenta seguía viva. La guía ya lo pedía.
    fuera_de_la_base = [f for f in funciones if f.p.relative_to(raiz).parts[0] != "nucleo"]
    if not any("cuentas.anular" in f.llama and f.p.relative_to(raiz).parts != ("vistas", "cuentas.py")
               for f in fuera_de_la_base):
        for p in dict.fromkeys(f.p for f in fuera_de_la_base if "cuentas.abrir" in f.llama):
            texto = p.read_text(encoding="utf-8", errors="replace")
            if m := CANCELADO.search(texto):
                inf.errores.append(
                    f"{relativa(p, raiz)}:{texto.count(chr(10), 0, m.start()) + 1} — Cancelar no anula la cuenta: el trabajo "
                    "queda cancelado, el cliente sigue debiendo y sale como vendido. Donde el estado pasa a cancelado: "
                    "`c = cuentas.de_origen(\"orden\", orden_id)` (el origen y el id con los que la abriste) y "
                    "`if c: cuentas.anular(c[\"id\"], current_user.id, devolver)`; los repuestos vuelven solos. "
                    "Pruébalo: cancela un trabajo con abono y mira Cuentas e Informes")
                break

    mueven = _cierre(funciones, lambda f: f.llama & MUEVEN or SQL_STOCK.search(f.sql))
    # m4329: el formulario dejaba elegir «repuesto», se escribía a mano y se cobraba con cuentas.cargar: el inventario igual.
    a_dedo = [(f, linea) for f in fuera_de_la_base
              if "cuentas.cargar" in f.llama and f not in mueven and f.p.relative_to(raiz).parts != ("vistas", "cuentas.py")
              for texto, linea in f.textos if texto.lower() in REPUESTO]
    if a_dedo:
        f, linea = a_dedo[0]
        inf.errores.append(
            f"{relativa(f.p, raiz)}:{linea} — El repuesto no baja del inventario: aquí se cobra con cuentas.cargar, que es "
            "solo para mano de obra y servicios. Para un repuesto: un <select> con los productos del inventario y "
            "`cuentas.cargar_producto(cuenta_id, current_user.id, producto_id, cantidad)`, que lo cobra y lo descuenta. "
            "Pruébalo: agrega un repuesto a un trabajo y mira Inventario")

    quietas: dict[str, tuple[_Funcion, int]] = {}
    lineas: dict[str, tuple[_Funcion, int, set[_Funcion]]] = {}  # tabla: dónde se llena y quién la usa
    for f in funciones:
        for tabla, linea in _lineas_con_producto(f):
            usa = re.compile(rf"\b(?:FROM|JOIN|INTO|UPDATE)\s+{tabla}\b", re.IGNORECASE)
            usan = _cierre(funciones, lambda g, usa=usa: usa.search(g.sql))
            lineas.setdefault(tabla, (f, linea, usan))
            if not usan & mueven:
                quietas.setdefault(tabla, (f, linea))
    for tabla, (f, linea) in quietas.items():
        inf.errores.append(
            f"{relativa(f.p, raiz)}:{linea} — Las existencias no bajan: «{tabla}» guarda producto y cantidad y nada de lo que "
            "usa esa tabla llama a inventario.mover, así que lo gastado sigue en el inventario y se puede gastar más de lo "
            "que hay. En la misma transacción: `from nucleo import inventario` y `inventario.mover(sucursal_actual(), "
            "producto_id, -cantidad, \"consumo\", current_user.id, nota)` (da error solo si no alcanza); al quitar la línea o "
            "anular, devuélvelo con +cantidad y tipo \"anulacion\". Si se le cobra al cliente, en vez de eso "
            "cuentas.cargar_producto, que ya descuenta. Si es algo que entra (una compra): inventario.comprar")

    # Error solo con prueba de que la pieza se cuenta dos veces: unos consumibles que no se cobran, o una anotación del
    # mecánico junto a cuentas.cargar_producto, guardan producto y cantidad y están bien.
    if usa_cuentas:
        ayudantes_que_mueven = {g.nombre for g in _cierre(
            funciones, lambda g: any(isinstance(n, ast.Call) and _de_nucleo(ast.unparse(n.func), g.alias) == "inventario.mover"
                                     and _resta(n) for n in ast.walk(g.nodo)))}
        ayudantes_que_cargan = {g.nombre for g in _cierre(
            funciones, lambda g: g.llama & {"cuentas.cargar", "cuentas.cargar_producto"})}
        dobles = [f for f in funciones if _misma_pieza(f, ayudantes_que_mueven, ayudantes_que_cargan)]
        for tabla, (f, linea, usan) in lineas.items():
            if tabla in quietas or COMPRAS.search(tabla):
                continue
            lee = re.compile(rf"\b(?:FROM|JOIN)\s+{tabla}\b", re.IGNORECASE)
            lectoras = {g.nombre for g in funciones if lee.search(g.sql)}
            if any(g in usan for g in dobles) or any(_carga_de_la_tabla(g, lee, lectoras) for g in funciones):
                inf.errores.append(
                    f"{relativa(f.p, raiz)}:{linea} — «{tabla}» y la cuenta del cliente guardan lo mismo: lo que se agrega "
                    "en los dos lados se descuenta dos veces, o se cobra sin descontarse. Los repuestos de un trabajo van "
                    "solo en su cuenta: quita esa tabla, usa cuentas.cargar_producto(cuenta_id, current_user.id, "
                    "producto_id, cantidad) y muéstralos con cuentas.cargos_de(cuenta_id)")
            elif TABLA_DE_TRABAJO.search(tabla):
                inf.avisos.append(
                    f"{relativa(f.p, raiz)}:{linea} — «{tabla}» guarda producto y cantidad y el trabajo tiene cuenta. Lo que "
                    "se le cobra al cliente (repuestos) va solo en su cuenta, con cuentas.cargar_producto, que ya descuenta: "
                    "si además se agrega aquí, se puede descontar dos veces o quedar sin cobrar. Si son consumibles que no "
                    "se cobran o una anotación de lo que se hizo, ignora este aviso")

    if cobros and not venden and _portada_de_la_base(raiz, codigo):
        tablas = ", ".join(dict.fromkeys(f"«{t}»" for _, t, _ in cobros))
        inf.errores.append(
            "vistas/inicio.py:1 — La portada sigue siendo la de la base: «Vendido» y «Ganancia del día» solo suman las ventas "
            f"y las cuentas de la base, así que lo cobrado en {tablas} sale como 0. Usa cuentas para cobrar, o cambia "
            "vistas/inicio.py y plantillas/inicio.html: lo cobrado hoy, la ganancia (cobrado menos lo que costó) y el "
            "trabajo pendiente")
