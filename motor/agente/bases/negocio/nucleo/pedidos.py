"""Pedidos (también a domicilio): anticipo a la caja; al entregar se cobra el resto y salen las existencias."""

from datetime import date

from . import caja, ventas
from .datos import consultar, ejecutar, transaccion, uno
from .formulario import ErrorDeUsuario

ABIERTOS = ("pendiente", "listo")


def crear(sucursal_id: int, usuario_id: int, datos: dict, pedidas: list) -> int:
    """datos: cliente, telefono, a_domicilio, direccion, para (AAAA-MM-DD), anticipo, medio, nota.
    pedidas: [(producto_id, cantidad)]."""
    if datos["a_domicilio"] and not datos["direccion"]:
        raise ErrorDeUsuario("Para llevar a domicilio falta la dirección.")
    if datos["para"] < date.today().isoformat():
        raise ErrorDeUsuario("La fecha de entrega ya pasó.")
    with transaccion():
        lineas = [(id_, cantidad, ventas.producto_en_venta(id_)["precio"]) for id_, cantidad in pedidas]
        total = round(sum(round(cantidad * precio, 2) for _, cantidad, precio in lineas), 2)
        if datos["anticipo"] > total:
            raise ErrorDeUsuario(f"El anticipo no puede pasar del total ({total:.2f}).")
        pedido_id = ejecutar(
            "INSERT INTO pedidos (sucursal_id, usuario_id, cliente, telefono, a_domicilio, direccion, para, total, anticipo, "
            "anticipo_medio, nota) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sucursal_id, usuario_id, datos["cliente"], datos["telefono"], int(datos["a_domicilio"]), datos["direccion"],
             datos["para"], total, datos["anticipo"], datos["medio"], datos["nota"]))
        for producto_id, cantidad, precio in lineas:
            ejecutar("INSERT INTO pedido_lineas (pedido_id, producto_id, cantidad, precio) VALUES (?, ?, ?, ?)",
                     (pedido_id, producto_id, cantidad, precio))
        if datos["anticipo"]:
            caja._anotar(sucursal_id, "anticipo", datos["anticipo"], usuario_id, datos["medio"], f"Anticipo del pedido {pedido_id}")
        return pedido_id


def pedido(pedido_id: int):
    return uno("SELECT p.*, s.nombre AS sucursal, u.nombre AS tomo FROM pedidos p JOIN sucursales s ON s.id = p.sucursal_id "
               "JOIN usuarios u ON u.id = p.usuario_id WHERE p.id = ?", (pedido_id,))


def lineas_de(pedido_id: int) -> list:
    return consultar("SELECT l.*, p.nombre, p.unidad, ROUND(l.cantidad * l.precio, 2) AS subtotal FROM pedido_lineas l "
                     "JOIN productos p ON p.id = l.producto_id WHERE l.pedido_id = ?", (pedido_id,))


def listar(sucursal_id: int, abiertos: bool = True) -> list:
    """Los pedidos sin entregar (por fecha de entrega) o los ya cerrados (los últimos primero)."""
    if abiertos:
        return consultar("SELECT * FROM pedidos WHERE sucursal_id = ? AND estado IN ('pendiente', 'listo') ORDER BY para, id",
                         (sucursal_id,))
    return consultar("SELECT * FROM pedidos WHERE sucursal_id = ? AND estado IN ('entregado', 'cancelado') "
                     "ORDER BY id DESC LIMIT 100", (sucursal_id,))


def _abierto(pedido_id: int):
    p = pedido(pedido_id)
    if p is None or p["estado"] not in ABIERTOS:
        raise ErrorDeUsuario("Ese pedido no existe o ya está cerrado.")
    return p


def marcar_listo(pedido_id: int) -> None:
    _abierto(pedido_id)
    ejecutar("UPDATE pedidos SET estado = 'listo' WHERE id = ?", (pedido_id,))


def entregar(pedido_id: int, usuario_id: int, medio: str) -> int:
    """Crea la venta por el total, descuenta existencias y cobra lo que faltaba. Devuelve el id de la venta."""
    with transaccion():
        p = _abierto(pedido_id)
        lineas = [(linea["producto_id"], linea["cantidad"], linea["precio"]) for linea in lineas_de(pedido_id)]
        venta_id = ventas.registrar(p["sucursal_id"], usuario_id, lineas, medio, pedido_id)
        resto = round(p["total"] - p["anticipo"], 2)
        if resto:
            caja._anotar(p["sucursal_id"], "venta", resto, usuario_id, medio, f"Pedido {pedido_id} entregado")
        ejecutar("UPDATE pedidos SET estado = 'entregado' WHERE id = ?", (pedido_id,))
        return venta_id


def cancelar(pedido_id: int, usuario_id: int, devolver: bool) -> None:
    with transaccion():
        p = _abierto(pedido_id)
        devuelve = devolver and p["anticipo"] > 0
        if devuelve:
            caja._anotar(p["sucursal_id"], "devolucion", -p["anticipo"], usuario_id, p["anticipo_medio"],
                        f"Devolución del anticipo del pedido {pedido_id}")
        ejecutar("UPDATE pedidos SET estado = 'cancelado', devuelto = ? WHERE id = ?", (int(devuelve), pedido_id))
