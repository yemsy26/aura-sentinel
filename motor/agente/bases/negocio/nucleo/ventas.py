"""Ventas: descuentan existencias y entran a la caja en el mismo paso. No se borran: se anulan."""

from . import caja, inventario
from .acceso import autorizar
from .datos import consultar, ejecutar, transaccion, uno
from .formulario import ErrorDeUsuario


def producto_en_venta(producto_id: int):
    p = inventario.producto(producto_id)
    if p["tipo"] != "producto" or not p["activo"]:
        raise ErrorDeUsuario(f"{p['nombre']} no está a la venta.")
    if p["precio"] <= 0:
        raise ErrorDeUsuario(f"{p['nombre']} no tiene precio. Pide al encargado que lo ponga.")
    return p


def registrar(sucursal_id: int, usuario_id: int, lineas: list, medio: str, pedido_id: int | None = None) -> int:
    """Guarda la venta y descuenta las existencias. `lineas`: [(producto_id, cantidad, precio)]. No toca la caja."""
    with transaccion():
        total = round(sum(round(cantidad * precio, 2) for _, cantidad, precio in lineas), 2)
        venta_id = ejecutar("INSERT INTO ventas (sucursal_id, usuario_id, total, medio, pedido_id) VALUES (?, ?, ?, ?, ?)",
                            (sucursal_id, usuario_id, total, medio, pedido_id))
        for producto_id, cantidad, precio in lineas:
            inventario.mover(sucursal_id, producto_id, -cantidad, "venta", usuario_id, f"Venta {venta_id}")
            ejecutar("INSERT INTO venta_lineas (venta_id, producto_id, cantidad, precio, costo) VALUES (?, ?, ?, ?, ?)",
                     (venta_id, producto_id, cantidad, precio, inventario.producto(producto_id)["costo"]))
        return venta_id


def vender(sucursal_id: int, usuario_id: int, pedidas: list, medio: str, monto_inicial: float = 0) -> int:
    """Venta de mostrador. `pedidas`: [(producto_id, cantidad)]. El precio sale del producto, nunca del formulario.
    Si la caja está cerrada se abre con `monto_inicial`."""
    with transaccion():
        if caja.abierta(sucursal_id) is None:
            caja.abrir(sucursal_id, usuario_id, monto_inicial)
        lineas = [(id_, cantidad, producto_en_venta(id_)["precio"]) for id_, cantidad in pedidas]
        venta_id = registrar(sucursal_id, usuario_id, lineas, medio)
        caja._anotar(sucursal_id, "venta", venta(venta_id)["total"], usuario_id, medio, f"Venta {venta_id}")
        return venta_id


def venta(venta_id: int):
    return uno("SELECT v.*, u.nombre AS vendedor, s.nombre AS sucursal FROM ventas v JOIN usuarios u ON u.id = v.usuario_id "
               "JOIN sucursales s ON s.id = v.sucursal_id WHERE v.id = ?", (venta_id,))


def lineas_de(venta_id: int) -> list:
    return consultar("SELECT l.*, p.nombre, p.unidad, ROUND(l.cantidad * l.precio, 2) AS subtotal FROM venta_lineas l "
                     "JOIN productos p ON p.id = l.producto_id WHERE l.venta_id = ?", (venta_id,))


def listar(sucursal_id: int, desde: str, hasta: str, usuario_id: int | None = None) -> list:
    return consultar("SELECT v.*, u.nombre AS vendedor FROM ventas v JOIN usuarios u ON u.id = v.usuario_id "
                     "WHERE v.sucursal_id = ? AND date(v.fecha) BETWEEN ? AND ? AND (? IS NULL OR v.usuario_id = ?) "
                     "ORDER BY v.id DESC", (sucursal_id, desde, hasta, usuario_id, usuario_id))


def anular(venta_id: int, motivo: str, usuario_id: int) -> None:
    """Devuelve las existencias y el dinero, y deja la venta marcada con el motivo. Solo encargado o dueño."""
    with transaccion():
        autorizar(usuario_id, "gerente")
        v = venta(venta_id)
        if v is None or v["anulada"]:
            raise ErrorDeUsuario("Esa venta no existe o ya está anulada.")
        for linea in lineas_de(venta_id):
            inventario.mover(v["sucursal_id"], linea["producto_id"], linea["cantidad"], "anulacion", usuario_id,
                             f"Anulación de la venta {venta_id}")
        caja._anotar(v["sucursal_id"], "devolucion", -v["total"], usuario_id, v["medio"], f"Anulación de la venta {venta_id}: {motivo}")
        ejecutar("UPDATE ventas SET anulada = 1, motivo_anulacion = ? WHERE id = ?", (motivo, venta_id))
        if v["pedido_id"]:
            ejecutar("UPDATE pedidos SET estado = 'cancelado', devuelto = 1 WHERE id = ?", (v["pedido_id"],))
