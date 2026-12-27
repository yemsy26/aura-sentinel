"""Lo que le falta a un programa que funciona pero no está terminado (m4312).

El caso: una panadería que vendía bien y pasaba sus 36 pruebas, con rutas para corregir productos que ninguna pantalla usa,
encargos para el mes pasado, encargos entregados que no bajan las existencias, la clave de las sesiones escrita en el
código y sin instrucciones. Todo son avisos, y ante la duda no se dice nada.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .campo_escondido import campo_escondido
from .cierre_del_dia import cierre_del_dia
from .cierre_negativo import cierre_negativo
from .cifras_fijas import cifras_fijas
from .consultas_rotas import consultas_rotas
from .consumo_doble import consumo_doble
from .cuenta_nueva_sin_local import cuenta_nueva_sin_local
from .cuenta_sin_local import cuenta_sin_local
from .cuentas_inventadas import cuentas_inventadas
from .dato_tirado import dato_tirado
from .datos_sin_alta import es_prueba
from .doble_carga import doble_carga
from .estado_sin_poner import estado_sin_poner
from .fila_fija import fila_fija
from .filas_de_prueba import pruebas_en_la_base
from .ganancias import ganancias
from .lineas_vacias import lineas_vacias
from .local_ajeno import local_ajeno
from .local_unico import local_unico
from .mal_pintado import importe_sin_redondear
from .otro_local import otro_local
from .pedido_sin_caja import pedido_sin_caja
from .pedidos_mal import pedidos_mal
from .permisos_pantalla import permisos_pantalla
from .plantilla_y_receta import plantilla_y_receta
from .plantillas_mal import plantillas_mal
from .proyecto import archivos, relativa
from .recetas import recetas
from .recorrido_web import CAMPOS_WTF, RUTA_METODOS, WEB_FRAMEWORK
from .servidor_directo import servidor_directo
from .sin_pantalla import sin_pantalla
from .solo_baja import solo_baja
from .stock_comun import stock_comun
from .valores_fijos import valores_fijos

PANTALLAS = {".html", ".htm", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".jinja", ".jinja2", ".j2"}
FECHA_FUTURA = re.compile(r"^fecha_(?:de_)?(?:entrega|cita|reserva|recogida|evento)$")
COMPARA_FECHA = re.compile(r"fecha|date|hoy|today|\bnow\b|\bahora\b", re.IGNORECASE)
CAMBIA_STOCK = re.compile(r"\bSET\s+(?:\w+\.)?\w*(?:stock|existencia)\w*\s*=|\.\w*(?:stock|existencia)\w*\s*[-+]?=(?!=)", re.IGNORECASE)
BAJA_STOCK = re.compile(r"\bSET\s+(?:\w+\.)?(\w*(?:stock|existencia)\w*)\s*=\s*(?:\w+\.)?\1\s*-|\.\w*(?:stock|existencia)\w*\s*-=", re.IGNORECASE)


def _leer(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace") if p.stat().st_size < 400_000 else ""
    except OSError:
        return ""


def _funciones(arbol: ast.AST) -> list[ast.AST]:
    return [n for n in ast.walk(arbol) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _reglas_post(f: ast.AST) -> list[str]:
    """Las direcciones con las que una función de Flask o FastAPI recibe un POST."""
    reglas = []
    for d in f.decorator_list:
        if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in RUTA_METODOS):
            continue
        metodos = ast.unparse(d).upper()
        if d.args and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str) and (
                d.func.attr == "post" or d.func.attr in ("route", "api_route") and "'POST'" in metodos):
            reglas.append(d.args[0].value)
    return reglas


def _clave_escrita(valor: ast.AST) -> bool:
    """`"una clave"`, `os.environ.get("SECRET_KEY", "una clave")` o `os.getenv("X") or "una clave"`."""
    if isinstance(valor, ast.Constant):
        return isinstance(valor.value, str) and bool(valor.value) and not valor.value.startswith("django-insecure")
    if isinstance(valor, ast.Call) and re.search(r"(?:environ\.get|getenv)$", ast.unparse(valor.func)):
        return len(valor.args) > 1 and _clave_escrita(valor.args[1])
    return isinstance(valor, ast.BoolOp) and isinstance(valor.op, ast.Or) and _clave_escrita(valor.values[-1])


def _clave_a_la_vista(raiz: Path, arboles: dict, inf) -> None:
    for p, arbol in arboles.items():
        for n in ast.walk(arbol):
            if isinstance(n, ast.Assign) and _clave_escrita(n.value) and any(
                    re.search(r"(?:^|\.)secret_key$|\[['\"]secret_key['\"]\]$", ast.unparse(t), re.IGNORECASE) for t in n.targets):
                inf.avisos.append(f"{relativa(p, raiz)}:{n.lineno}: la clave que firma las sesiones está escrita en el código: quien lo "
                                  "lea puede entrar como administrador sin contraseña. Créala la primera vez con `secrets.token_hex(32)`, "
                                  "guárdala en un archivo junto a la base de datos (y en .gitignore) y léela de ahí al arrancar")
                return


def _fecha_ya_pasada(raiz: Path, arboles: dict, pantallas: str, inf) -> None:
    def compara(nodo: ast.AST, patron: re.Pattern = COMPARA_FECHA) -> bool:
        return any(isinstance(n, ast.Compare) and any(isinstance(o, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for o in n.ops)
                   and patron.search(ast.unparse(n)) for n in ast.walk(nodo))

    # una comprobación con nombre (validar_fecha, fecha_valida...) vale desde cualquier sitio
    if any(re.search(r"valid|comprob|check", f.name) and compara(f) for a in arboles.values() for f in _funciones(a)):
        return
    for p, arbol in arboles.items():
        for f in _funciones(arbol):
            if not _reglas_post(f) or compara(f):
                continue
            for n in ast.walk(f):
                if not (isinstance(n, ast.Constant) and isinstance(n.value, str) and FECHA_FUTURA.match(n.value)):
                    continue
                campo = n.value
                etiqueta = re.search(rf"<input\b[^>]*\bname=[\"']{campo}[\"'][^>]*>", pantallas)
                if not etiqueta or re.search(r"\bmin=", etiqueta.group(0)) or re.search(r"\.min\s*=|setAttribute\(\s*[\"']min", pantallas) \
                        or any(compara(a, re.compile(campo)) for a in arboles.values()):
                    continue
                inf.avisos.append(f"{relativa(p, raiz)}:{f.lineno}: «{campo}» acepta un día que ya pasó. En el servidor, antes de guardar, "
                                  "rechaza las fechas anteriores a hoy con un mensaje claro, y en la pantalla ponle al campo `min` con la fecha de hoy")
                return


def _pedido_que_no_descuenta(raiz: Path, arboles: dict, inf) -> None:
    """La venta baja las existencias, el pedido lleva productos y se entrega... y nada lo relaciona con las existencias."""
    todo = {(p, f): ast.unparse(f) for p, a in arboles.items() for f in _funciones(a)}
    codigo = "\n".join(ast.unparse(a) for a in arboles.values())
    lleva_productos = re.search(r"CREATE TABLE[^;(]*\bpedido\w*\s*\([^;]*?\bproducto_id\b|class \w*Pedido\w*\([^)]*\):(?:(?!\nclass )[\s\S])*?\bproducto_id\b", codigo)
    if not lleva_productos or re.search(r"CREATE TRIGGER", codigo, re.IGNORECASE):
        return
    de_pedido = {k: t for k, t in todo.items() if "pedido" in (t + k[0].stem).lower()}
    vende = any(BAJA_STOCK.search(t) and "venta" in (t + p.stem).lower() for (p, _), t in todo.items())
    if not vende or not any(re.search(r"['\"]entregad[oa]s?['\"]", t) for t in de_pedido.values()):
        return
    tocan = {f.name for (_, f), t in todo.items() if CAMBIA_STOCK.search(t)}
    for _ in range(3):  # quien llama a quien cambia las existencias también las cambia
        tocan |= {f.name for (_, f), t in todo.items() if any(re.search(rf"\b{re.escape(n)}\(", t.split("\n", len(f.decorator_list) + 1)[-1]) for n in tocan)}
    if any(f.name in tocan for _, f in de_pedido):
        return
    dicen = [k for k, t in de_pedido.items() if re.search(r"['\"]entregad[oa]s?['\"]", t)]
    p, f = next((k for k in dicen if _reglas_post(k[1])), dicen[0])
    inf.avisos.append(f"{relativa(p, raiz)}:{f.lineno}: un pedido «entregado» no baja las existencias ni cuenta como venta, y la venta normal sí. "
                      "Lo que se entrega sale del mismo sitio: al marcarlo entregado, en la misma transacción y una sola vez, descuenta sus "
                      "productos (avisando si no alcanzan) y súmalo a los ingresos del día")


def acabado(raiz: Path, base: Path, inf, foto=None) -> None:
    """Avisos sobre un programa web en Python que funciona pero no está terminado."""
    arboles, pantallas = {}, {}
    for p in archivos(base, ".py", *PANTALLAS):
        if es_prueba(p, raiz):
            continue
        if p.suffix == ".py":
            try:
                arboles[p] = ast.parse(_leer(p))
            except (SyntaxError, ValueError, RecursionError):
                return
        elif p.suffix.lower() in PANTALLAS and ".min." not in p.name:
            pantallas[p] = _leer(p)
    textos = [_leer(p) for p in arboles]
    if not any(WEB_FRAMEWORK.search(t) for t in textos):
        return
    visible = "\n".join(pantallas.values())
    _clave_a_la_vista(raiz, arboles, inf)
    if not any(CAMPOS_WTF.search(t) for t in textos):
        sin_pantalla(raiz, base, arboles, visible, inf)
        _fecha_ya_pasada(raiz, arboles, visible, inf)
    _pedido_que_no_descuenta(raiz, arboles, inf)
    sql = [_leer(p) for p in archivos(base, ".sql")]
    ganancias(raiz, arboles, sql, visible, inf)
    recetas(raiz, base, arboles, sql, inf)
    servidor_directo(raiz, arboles, sql, inf)
    solo_baja(raiz, arboles, sql, pantallas, inf)
    valores_fijos(raiz, arboles, pantallas, inf)
    cifras_fijas(raiz, arboles, pantallas, inf)
    dato_tirado(raiz, arboles, inf)
    fila_fija(raiz, arboles, inf)
    campo_escondido(raiz, pantallas, inf)
    permisos_pantalla(raiz, arboles, pantallas, inf)
    doble_carga(raiz, arboles, inf)
    pruebas_en_la_base(raiz, inf, foto)
    cuenta_sin_local(raiz, arboles, sql, pantallas, inf)
    cuenta_nueva_sin_local(raiz, arboles, sql, inf)
    local_unico(raiz, base, arboles, pantallas, inf)
    stock_comun(raiz, base, arboles, sql, inf)
    cierre_del_dia(raiz, base, arboles, sql, inf)
    pedido_sin_caja(raiz, arboles, sql, visible, inf)
    cierre_negativo(raiz, arboles, sql, inf)
    cuentas_inventadas(raiz, arboles, sql, pantallas, inf)
    pedidos_mal(raiz, arboles, sql, inf)
    lineas_vacias(raiz, arboles, inf)
    consumo_doble(raiz, arboles, inf)
    consultas_rotas(raiz, arboles, sql, inf)
    estado_sin_poner(raiz, base, arboles, sql, pantallas, inf)
    otro_local(raiz, base, arboles, sql, inf)
    local_ajeno(raiz, arboles, inf)
    plantilla_y_receta(raiz, base, arboles, inf)
    importe_sin_redondear(raiz, arboles, pantallas, inf)
    plantillas_mal(raiz, base, arboles, sql, pantallas, inf)
    if base == raiz and any(raiz.glob("*.bat")) and not any(re.match(r"(?i)(?:readme|leeme|léeme|instrucciones)\b", p.name) for p in raiz.iterdir()):
        inf.avisos.append("No hay README.md: si este programa lo has hecho tú, escribe cómo se arranca, con qué usuarios se entra, qué hace "
                          "cada rol y dónde quedan los datos. Si ya existía así, no lo toques")
