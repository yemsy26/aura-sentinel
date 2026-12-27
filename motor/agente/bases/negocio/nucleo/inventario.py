"""Productos, insumos y existencias por sucursal. Las existencias solo cambian con mover()."""

from .datos import consultar, ejecutar, transaccion, uno
from .formulario import ErrorDeUsuario


def cant(n: float) -> str:
    """12.0 -> '12'; 0.25 -> '0.25'."""
    return f"{n:.3f}".rstrip("0").rstrip(".")


def producto(producto_id: int):
    fila = uno("SELECT * FROM productos WHERE id = ?", (producto_id,))
    if fila is None:
        raise ErrorDeUsuario("Ese producto no existe.")
    return fila


def productos(tipo: str | None = None, solo_activos: bool = True) -> list:
    return consultar("SELECT * FROM productos WHERE (? IS NULL OR tipo = ?) AND (activo = 1 OR ? = 0) ORDER BY nombre",
                     (tipo, tipo, int(solo_activos)))


def existencia(sucursal_id: int, producto_id: int) -> float:
    fila = uno("SELECT cantidad FROM existencias WHERE sucursal_id = ? AND producto_id = ?", (sucursal_id, producto_id))
    return fila["cantidad"] if fila else 0.0


def existencias(sucursal_id: int, tipo: str | None = None) -> list:
    """Todos los productos activos con lo que hay en la sucursal."""
    return consultar(
        "SELECT p.*, COALESCE(e.cantidad, 0) AS cantidad FROM productos p "
        "LEFT JOIN existencias e ON e.producto_id = p.id AND e.sucursal_id = ? "
        "WHERE p.activo = 1 AND (? IS NULL OR p.tipo = ?) ORDER BY p.tipo DESC, p.nombre",
        (sucursal_id, tipo, tipo))


def mover(sucursal_id: int, producto_id: int, cantidad: float, tipo: str, usuario_id: int, nota: str = "",
          costo: float | None = None) -> None:
    """Suma (o resta, si es negativa) existencias y deja el movimiento anotado. Nunca deja una existencia negativa."""
    with transaccion():
        p = producto(producto_id)
        hay = existencia(sucursal_id, producto_id)
        quedan = round(hay + cantidad, 3)
        if quedan < 0:
            raise ErrorDeUsuario(f"No hay suficiente {p['nombre']}: quedan {cant(hay)} ({p['unidad']}).")
        ejecutar("INSERT INTO existencias (sucursal_id, producto_id, cantidad) VALUES (?, ?, ?) "
                 "ON CONFLICT (sucursal_id, producto_id) DO UPDATE SET cantidad = excluded.cantidad",
                 (sucursal_id, producto_id, quedan))
        ejecutar("INSERT INTO movimientos (sucursal_id, producto_id, tipo, cantidad, costo_unitario, usuario_id, nota) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (sucursal_id, producto_id, tipo, cantidad, p["costo"] if costo is None else costo, usuario_id, nota))


def _nombre_libre(nombre: str, propio: int | None = None) -> None:
    fila = uno("SELECT id FROM productos WHERE nombre = ?", (nombre,))
    if fila and fila["id"] != propio:
        raise ErrorDeUsuario("Ya existe un producto con ese nombre.")


def crear_producto(datos: dict, sucursal_id: int, stock_inicial: float, usuario_id: int) -> int:
    """datos: nombre, tipo, unidad, precio, costo, minimo."""
    with transaccion():
        _nombre_libre(datos["nombre"])
        nuevo = ejecutar("INSERT INTO productos (nombre, tipo, unidad, precio, costo, minimo) "
                         "VALUES (:nombre, :tipo, :unidad, :precio, :costo, :minimo)", datos)
        if stock_inicial:
            mover(sucursal_id, nuevo, stock_inicial, "ajuste", usuario_id, "Stock inicial")
        return nuevo


def editar_producto(producto_id: int, datos: dict) -> None:
    with transaccion():
        producto(producto_id)
        _nombre_libre(datos["nombre"], producto_id)
        ejecutar("UPDATE productos SET nombre = :nombre, tipo = :tipo, unidad = :unidad, precio = :precio, "
                 "costo = :costo, minimo = :minimo WHERE id = :id", {**datos, "id": producto_id})


def activar(producto_id: int, activo: bool) -> None:
    """Un producto no se borra: se deja de ofrecer y su historial queda."""
    producto(producto_id)
    ejecutar("UPDATE productos SET activo = ? WHERE id = ?", (int(activo), producto_id))


def _nuevo_costo(producto_id: int, entra: float, costo_unitario: float) -> None:
    """Costo promedio ponderado entre lo que ya había (en todas las sucursales) y lo que entra."""
    p = producto(producto_id)
    habia = uno("SELECT COALESCE(SUM(cantidad), 0) AS n FROM existencias WHERE producto_id = ?", (producto_id,))["n"]
    promedio = (habia * p["costo"] + entra * costo_unitario) / (habia + entra)
    ejecutar("UPDATE productos SET costo = ? WHERE id = ?", (round(promedio, 4), producto_id))


def comprar(sucursal_id: int, producto_id: int, cantidad: float, pagado: float, usuario_id: int) -> None:
    """`pagado` es lo que costó toda la compra."""
    with transaccion():
        unitario = pagado / cantidad
        _nuevo_costo(producto_id, cantidad, unitario)
        mover(sucursal_id, producto_id, cantidad, "compra", usuario_id, costo=unitario)


def receta(producto_id: int) -> list:
    return consultar("SELECT r.*, p.nombre, p.unidad, p.costo FROM recetas r JOIN productos p ON p.id = r.insumo_id "
                     "WHERE r.producto_id = ? ORDER BY p.nombre", (producto_id,))


def poner_en_receta(producto_id: int, insumo_id: int, cantidad: float) -> None:
    """Cuánto del insumo gasta UNA unidad del producto."""
    with transaccion():
        producto(producto_id)
        if producto(insumo_id)["tipo"] != "insumo":
            raise ErrorDeUsuario("En una receta solo van insumos.")
        ejecutar("INSERT INTO recetas (producto_id, insumo_id, cantidad) VALUES (?, ?, ?) "
                 "ON CONFLICT (producto_id, insumo_id) DO UPDATE SET cantidad = excluded.cantidad",
                 (producto_id, insumo_id, cantidad))


def quitar_de_receta(producto_id: int, insumo_id: int) -> None:
    ejecutar("DELETE FROM recetas WHERE producto_id = ? AND insumo_id = ?", (producto_id, insumo_id))


def producir(sucursal_id: int, producto_id: int, cantidad: float, usuario_id: int) -> None:
    """Gasta los insumos de la receta y suma lo producido. Si falta un insumo no se guarda nada."""
    with transaccion():
        p = producto(producto_id)
        if p["tipo"] != "producto":
            raise ErrorDeUsuario("Solo se producen productos, no insumos.")
        unitario = p["costo"]
        ingredientes = receta(producto_id)
        if ingredientes:
            unitario = 0.0
            for r in ingredientes:
                gasto = round(r["cantidad"] * cantidad, 3)
                mover(sucursal_id, r["insumo_id"], -gasto, "consumo", usuario_id, f"Para {p['nombre']}")
                unitario += r["cantidad"] * r["costo"]
            _nuevo_costo(producto_id, cantidad, unitario)
        mover(sucursal_id, producto_id, cantidad, "produccion", usuario_id, costo=unitario)


def merma(sucursal_id: int, producto_id: int, cantidad: float, motivo: str, usuario_id: int) -> None:
    """Lo que se tira, se vence o sobra: resta existencias y cuenta como pérdida."""
    mover(sucursal_id, producto_id, -cantidad, "merma", usuario_id, motivo)


def ajustar(sucursal_id: int, producto_id: int, contado: float, motivo: str, usuario_id: int) -> float:
    """Deja la existencia igual a lo contado. Devuelve la diferencia."""
    with transaccion():
        diferencia = round(contado - existencia(sucursal_id, producto_id), 3)
        if diferencia:
            mover(sucursal_id, producto_id, diferencia, "ajuste", usuario_id, motivo)
        return diferencia


def movimientos(sucursal_id: int, limite: int = 200) -> list:
    return consultar("SELECT m.*, p.nombre AS producto, p.unidad, u.nombre AS quien FROM movimientos m "
                     "JOIN productos p ON p.id = m.producto_id LEFT JOIN usuarios u ON u.id = m.usuario_id "
                     "WHERE m.sucursal_id = ? ORDER BY m.id DESC LIMIT ?", (sucursal_id, limite))
