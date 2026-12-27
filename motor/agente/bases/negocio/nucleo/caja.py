"""La caja de cada sucursal: se abre con un monto, todo el dinero queda anotado y se cierra contando."""

from .datos import consultar, ejecutar, transaccion, uno
from .formulario import ErrorDeUsuario


def abierta(sucursal_id: int):
    return uno("SELECT * FROM cajas WHERE sucursal_id = ? AND cerrada_en IS NULL", (sucursal_id,))


def abrir(sucursal_id: int, usuario_id: int, monto_inicial: float = 0):
    with transaccion():
        if abierta(sucursal_id):
            raise ErrorDeUsuario("La caja ya está abierta.")
        ejecutar("INSERT INTO cajas (sucursal_id, abierta_por, monto_inicial) VALUES (?, ?, ?)",
                 (sucursal_id, usuario_id, monto_inicial))
        return abierta(sucursal_id)


def anotar(sucursal_id: int, tipo: str, monto: float, usuario_id: int, medio: str = "efectivo", motivo: str = "") -> None:
    """Dinero suelto que no es un cobro: solo "gasto" (monto negativo) o "ingreso". Un cobro anotado así no saldría en
    los informes, por eso se rechaza."""
    if tipo not in ("gasto", "ingreso"):
        raise RuntimeError(f'caja.anotar no admite "{tipo}": los cobros van con cuentas.abonar, ventas.vender o pedidos, '
                           "que los anotan en la caja y en los informes.")
    _anotar(sucursal_id, tipo, monto, usuario_id, medio, motivo)


def _anotar(sucursal_id: int, tipo: str, monto: float, usuario_id: int, medio: str = "efectivo", motivo: str = "") -> None:
    """Para nucleo/: anota en la caja abierta (la abre en cero si hace falta). `monto` con signo."""
    with transaccion():
        c = abierta(sucursal_id) or abrir(sucursal_id, usuario_id)
        if monto < 0 and medio == "efectivo" and round(esperado(c) + monto, 2) < 0:
            raise ErrorDeUsuario(f"En la caja solo hay {esperado(c):.2f} en efectivo.")
        ejecutar("INSERT INTO caja_movimientos (caja_id, tipo, monto, medio, motivo, usuario_id) VALUES (?, ?, ?, ?, ?, ?)",
                 (c["id"], tipo, round(monto, 2), medio, motivo, usuario_id))


def gasto_o_ingreso(sucursal_id: int, tipo: str, monto: float, motivo: str, usuario_id: int) -> None:
    """Dinero que sale o entra sin ser una venta. Pide la caja abierta."""
    with transaccion():
        if abierta(sucursal_id) is None:
            raise ErrorDeUsuario("Abre la caja primero.")
        if monto <= 0:
            raise ErrorDeUsuario("El monto tiene que ser mayor que cero.")
        anotar(sucursal_id, tipo, -monto if tipo == "gasto" else monto, usuario_id, motivo=motivo)


def esperado(c) -> float:
    """El efectivo que debería haber ahora."""
    suma = uno("SELECT COALESCE(SUM(monto), 0) AS n FROM caja_movimientos WHERE caja_id = ? AND medio = 'efectivo'", (c["id"],))
    return round(c["monto_inicial"] + suma["n"], 2)


def resumen(c) -> list:
    """Cuánto entró y salió, por tipo y forma de pago."""
    return consultar("SELECT tipo, medio, COUNT(*) AS veces, ROUND(SUM(monto), 2) AS total FROM caja_movimientos "
                     "WHERE caja_id = ? GROUP BY tipo, medio ORDER BY tipo, medio", (c["id"],))


def detalle(c) -> list:
    return consultar("SELECT m.*, u.nombre AS quien FROM caja_movimientos m JOIN usuarios u ON u.id = m.usuario_id "
                     "WHERE m.caja_id = ? ORDER BY m.id DESC", (c["id"],))


def cerrar(sucursal_id: int, usuario_id: int, contado: float, nota: str = "") -> float:
    """Cierra la caja. Si lo contado no coincide, hay que escribir el motivo. Devuelve la diferencia."""
    with transaccion():
        c = abierta(sucursal_id)
        if c is None:
            raise ErrorDeUsuario("No hay ninguna caja abierta.")
        debe = esperado(c)
        diferencia = round(contado - debe, 2)
        if diferencia and not nota:
            raise ErrorDeUsuario(f"La caja no cuadra: se esperaban {debe:.2f} y contaste {contado:.2f} "
                                 f"(diferencia {diferencia:+.2f}). Cuenta otra vez o escribe el motivo.")
        ejecutar("UPDATE cajas SET cerrada_en = datetime('now', 'localtime'), cerrada_por = ?, esperado = ?, contado = ?, nota = ? "
                 "WHERE id = ?", (usuario_id, debe, contado, nota, c["id"]))
        return diferencia


def historial(sucursal_id: int, limite: int = 60) -> list:
    return consultar("SELECT c.*, a.nombre AS abrio, z.nombre AS cerro FROM cajas c JOIN usuarios a ON a.id = c.abierta_por "
                     "LEFT JOIN usuarios z ON z.id = c.cerrada_por WHERE c.sucursal_id = ? AND c.cerrada_en IS NOT NULL "
                     "ORDER BY c.id DESC LIMIT ?", (sucursal_id, limite))
