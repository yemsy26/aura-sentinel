"""Cuentas de clientes: lo que se cobra por un trabajo o servicio (reparación, cita, encargo a medida).

La cuenta ES la factura. Cada trabajo tiene una sola: `abrir` con el mismo `origen` y `origen_id` devuelve la que ya hay.
Se le cargan servicios y repuestos, recibe abonos (el anticipo es uno) y todo el dinero entra en la caja y en los informes.
"""

from . import caja, inventario
from .acceso import autorizar
from .datos import consultar, ejecutar, transaccion, uno
from .formulario import ErrorDeUsuario

_CON_SALDO = ("SELECT s.*, ROUND(s.total - s.pagado, 2) AS saldo FROM (SELECT c.*, "
              "ROUND(COALESCE((SELECT SUM(g.cantidad * g.precio) FROM cargos g WHERE g.cuenta_id = c.id), 0), 2) AS total, "
              "ROUND(COALESCE((SELECT SUM(a.monto) FROM abonos a WHERE a.cuenta_id = c.id), 0), 2) AS pagado "
              "FROM cuentas c) s")


def cuenta(cuenta_id: int):
    """La cuenta con su `total`, `pagado` y `saldo` (negativo = a favor del cliente)."""
    c = uno(_CON_SALDO + " WHERE s.id = ?", (cuenta_id,))
    if c is None:
        raise ErrorDeUsuario("Esa cuenta no existe.")
    return c


def de_origen(origen: str, origen_id: int):
    """La cuenta viva de ese trabajo, o None."""
    return uno(_CON_SALDO + " WHERE s.origen = ? AND s.origen_id = ? AND s.anulada_en IS NULL", (origen, origen_id))


def listar(sucursal_id: int, pendientes: bool = False) -> list:
    filtro = " AND s.anulada_en IS NULL AND ROUND(s.total - s.pagado, 2) > 0" if pendientes else ""
    return consultar(_CON_SALDO + f" WHERE s.sucursal_id = ?{filtro} ORDER BY s.id DESC LIMIT 200", (sucursal_id,))


def por_cobrar(sucursal_id: int) -> float:
    fila = uno("SELECT COALESCE(SUM(t.total - t.pagado), 0) AS n FROM (" + _CON_SALDO + ") t "
               "WHERE t.sucursal_id = ? AND t.anulada_en IS NULL AND t.total > t.pagado", (sucursal_id,))
    return round(fila["n"], 2)


def cargos_de(cuenta_id: int) -> list:
    return consultar("SELECT * FROM cargos WHERE cuenta_id = ? ORDER BY id", (cuenta_id,))


def abonos_de(cuenta_id: int) -> list:
    return consultar("SELECT * FROM abonos WHERE cuenta_id = ? ORDER BY id", (cuenta_id,))


def abrir(sucursal_id: int, usuario_id: int, cliente: str, origen: str | None = None, origen_id: int | None = None,
          telefono: str = "") -> int:
    """Devuelve el número de la cuenta; si ese trabajo ya tiene una, es esa."""
    with transaccion():
        ya = de_origen(origen, origen_id) if origen else None
        if ya:
            return ya["id"]
        return ejecutar("INSERT INTO cuentas (sucursal_id, usuario_id, cliente, telefono, origen, origen_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (sucursal_id, usuario_id, cliente, telefono, origen, origen_id))


def _viva(cuenta_id: int):
    c = cuenta(cuenta_id)
    if c["anulada_en"]:
        raise ErrorDeUsuario("La cuenta está anulada.")
    return c


def _cargo(cuenta_id, concepto, cantidad, precio, costo, producto_id) -> int:
    if cantidad <= 0 or precio < 0:
        raise ErrorDeUsuario("La cantidad tiene que ser mayor que cero y el precio no puede ser negativo.")
    return ejecutar("INSERT INTO cargos (cuenta_id, concepto, cantidad, precio, costo, producto_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (cuenta_id, concepto, cantidad, round(precio, 2), costo, producto_id))


def cargar(cuenta_id: int, usuario_id: int, concepto: str, precio: float, cantidad: float = 1) -> int:
    """Un servicio o mano de obra."""
    with transaccion():
        _viva(cuenta_id)
        return _cargo(cuenta_id, concepto, cantidad, precio, 0, None)


def cargar_producto(cuenta_id: int, usuario_id: int, producto_id: int, cantidad: float,
                    precio: float | None = None) -> int:
    """Un repuesto o producto usado en el trabajo: sale de las existencias (no lo descuentes aparte)."""
    with transaccion():
        c = _viva(cuenta_id)
        p = inventario.producto(producto_id)
        cargo_id = _cargo(cuenta_id, p["nombre"], cantidad, p["precio"] if precio is None else precio, p["costo"],
                          producto_id)
        inventario.mover(c["sucursal_id"], producto_id, -cantidad, "venta", usuario_id, f"Cuenta {cuenta_id}")
        return cargo_id


def _devolver_existencias(c, cargo, usuario_id) -> None:
    if cargo["producto_id"]:
        inventario.mover(c["sucursal_id"], cargo["producto_id"], cargo["cantidad"], "anulacion", usuario_id,
                         f"Cuenta {c['id']}", cargo["costo"])


def quitar(cargo_id: int, usuario_id: int) -> None:
    """Quita un cargo mal puesto; si era un producto, vuelve a las existencias (no lo devuelvas aparte). Si al quitarlo
    queda pagado más de lo que debe, solo encargado o dueño."""
    with transaccion():
        g = uno("SELECT * FROM cargos WHERE id = ?", (cargo_id,))
        if g is None:
            raise ErrorDeUsuario("Ese cargo ya no está.")
        c = _viva(g["cuenta_id"])
        if round(c["pagado"] - c["total"] + g["cantidad"] * g["precio"], 2) > 0:
            autorizar(usuario_id, "gerente", que="quitar algo ya pagado")
        _devolver_existencias(c, g, usuario_id)
        ejecutar("DELETE FROM cargos WHERE id = ?", (cargo_id,))


def _dinero(c, usuario_id: int, tipo: str, monto: float, medio: str, nota: str) -> None:
    ejecutar("INSERT INTO abonos (cuenta_id, usuario_id, monto, medio, nota) VALUES (?, ?, ?, ?, ?)",
             (c["id"], usuario_id, round(monto, 2), medio, nota))
    caja._anotar(c["sucursal_id"], tipo, monto, usuario_id, medio, f"Cuenta {c['id']}: {c['cliente']}")


def abonar(cuenta_id: int, usuario_id: int, monto: float, medio: str = "efectivo", nota: str = "") -> None:
    """Dinero que paga el cliente. Antes del primer cargo es el anticipo; después no puede pasar de lo que debe."""
    if monto <= 0:
        raise ErrorDeUsuario("El monto tiene que ser mayor que cero.")
    with transaccion():
        c = _viva(cuenta_id)
        if c["total"] > 0 and round(monto - c["saldo"], 2) > 0:
            raise ErrorDeUsuario(f"Solo debe {max(c['saldo'], 0):.2f}.")
        _dinero(c, usuario_id, "venta" if c["total"] else "anticipo", monto, medio, nota)


def devolver_de_mas(cuenta_id: int, usuario_id: int, medio: str = "efectivo") -> None:
    """Devuelve lo que sobra cuando el anticipo fue mayor que el total."""
    with transaccion():
        c = _viva(cuenta_id)
        if c["saldo"] >= 0:
            raise ErrorDeUsuario("No hay nada que devolver.")
        _dinero(c, usuario_id, "devolucion", c["saldo"], medio, "Vuelto")


def anular(cuenta_id: int, usuario_id: int, devolver: bool = True, medio: str | None = None) -> None:
    """El trabajo no se hace: los productos vuelven y, si `devolver`, el dinero. Lo no devuelto cuenta como ganancia.
    Sin `medio`, cada monto se devuelve por donde se pagó. Solo encargado o dueño."""
    with transaccion():
        autorizar(usuario_id, "gerente")
        c = _viva(cuenta_id)
        for g in cargos_de(cuenta_id):
            _devolver_existencias(c, g, usuario_id)
        if devolver and c["pagado"] > 0:
            falta = c["pagado"]
            pagos = [(medio, falta)] if medio else [(f["medio"], f["n"]) for f in consultar(
                "SELECT medio, SUM(monto) AS n FROM abonos WHERE cuenta_id = ? GROUP BY medio ORDER BY n DESC", (cuenta_id,))]
            for como, monto in pagos:  # un vuelto dado por otro medio se descuenta del último
                parte = round(min(monto, falta), 2)
                if parte > 0:
                    _dinero(c, usuario_id, "devolucion", -parte, como, "Cuenta anulada")
                    falta = round(falta - parte, 2)
        ejecutar("UPDATE cuentas SET anulada_en = datetime('now', 'localtime'), devuelto = ? WHERE id = ?",
                 (int(devolver), cuenta_id))
