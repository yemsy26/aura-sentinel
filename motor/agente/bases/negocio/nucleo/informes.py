"""Cuánto se vendió y cuánto se ganó de verdad: ventas menos costo, menos lo que se tiró, menos los gastos."""

from .datos import consultar, uno

# sucursal_id None = todas
_DE = "(:sucursal IS NULL OR {0}.sucursal_id = :sucursal)"


def resumen(desde: str, hasta: str, sucursal_id: int | None = None) -> dict:
    datos = {"desde": desde, "hasta": hasta, "sucursal": sucursal_id}

    def suma(sql: str) -> float:
        return round(uno(sql, datos)["n"], 2)

    ventas = suma("SELECT COALESCE(SUM(v.total), 0) AS n FROM ventas v WHERE v.anulada = 0 "
                  f"AND date(v.fecha) BETWEEN :desde AND :hasta AND {_DE.format('v')}")
    costo = suma("SELECT COALESCE(SUM(l.cantidad * l.costo), 0) AS n FROM venta_lineas l JOIN ventas v ON v.id = l.venta_id "
                 f"WHERE v.anulada = 0 AND date(v.fecha) BETWEEN :desde AND :hasta AND {_DE.format('v')}")
    merma = suma("SELECT COALESCE(SUM(-m.cantidad * m.costo_unitario), 0) AS n FROM movimientos m WHERE m.tipo = 'merma' "
                 f"AND date(m.fecha) BETWEEN :desde AND :hasta AND {_DE.format('m')}")
    gastos = suma("SELECT COALESCE(SUM(-m.monto), 0) AS n FROM caja_movimientos m JOIN cajas c ON c.id = m.caja_id "
                  f"WHERE m.tipo = 'gasto' AND date(m.fecha) BETWEEN :desde AND :hasta AND {_DE.format('c')}")
    # anticipos de pedidos cancelados que no se devolvieron
    retenidos = suma("SELECT COALESCE(SUM(p.anticipo), 0) AS n FROM pedidos p WHERE p.estado = 'cancelado' AND p.devuelto = 0 "
                     f"AND date(p.creado_en) BETWEEN :desde AND :hasta AND {_DE.format('p')}")
    cuantas = uno("SELECT COUNT(*) AS n FROM ventas v WHERE v.anulada = 0 "
                  f"AND date(v.fecha) BETWEEN :desde AND :hasta AND {_DE.format('v')}", datos)["n"]
    # lo cargado en las cuentas de clientes (trabajos y servicios) es venta igual que la del mostrador
    vivas = f"u.anulada_en IS NULL AND date(g.fecha) BETWEEN :desde AND :hasta AND {_DE.format('u')}"
    ventas = round(ventas + suma("SELECT COALESCE(SUM(g.cantidad * g.precio), 0) AS n FROM cargos g "
                                 f"JOIN cuentas u ON u.id = g.cuenta_id WHERE {vivas}"), 2)
    costo = round(costo + suma("SELECT COALESCE(SUM(g.cantidad * g.costo), 0) AS n FROM cargos g "
                               f"JOIN cuentas u ON u.id = g.cuenta_id WHERE {vivas}"), 2)
    cuantas += uno("SELECT COUNT(DISTINCT g.cuenta_id) AS n FROM cargos g "
                   f"JOIN cuentas u ON u.id = g.cuenta_id WHERE {vivas}", datos)["n"]
    retenidos = round(retenidos + suma("SELECT COALESCE(SUM(a.monto), 0) AS n FROM abonos a JOIN cuentas u ON u.id = a.cuenta_id "
                                       "WHERE u.anulada_en IS NOT NULL AND u.devuelto = 0 "
                                       f"AND date(u.anulada_en) BETWEEN :desde AND :hasta AND {_DE.format('u')}"), 2)
    return {"cuantas": cuantas, "ventas": ventas, "costo": costo, "merma": merma, "gastos": gastos, "retenidos": retenidos,
            "ganancia": round(ventas + retenidos - costo - merma - gastos, 2)}


def por_producto(desde: str, hasta: str, sucursal_id: int | None = None) -> list:
    datos = {"desde": desde, "hasta": hasta, "sucursal": sucursal_id}
    return consultar(
        "SELECT p.nombre, p.unidad, COALESCE(v.cantidad, 0) AS cantidad, ROUND(COALESCE(v.ingreso, 0), 2) AS ingreso, "
        "ROUND(COALESCE(v.costo, 0), 2) AS costo, COALESCE(t.tirado, 0) AS tirado, ROUND(COALESCE(t.perdido, 0), 2) AS perdido, "
        "ROUND(COALESCE(v.ingreso, 0) - COALESCE(v.costo, 0) - COALESCE(t.perdido, 0), 2) AS ganancia "
        "FROM productos p "
        "LEFT JOIN (SELECT producto_id, SUM(cantidad) AS cantidad, SUM(cantidad * precio) AS ingreso, "
        "           SUM(cantidad * costo) AS costo FROM ("
        "             SELECT l.producto_id, l.cantidad, l.precio, l.costo FROM venta_lineas l JOIN ventas s ON s.id = l.venta_id "
        f"            WHERE s.anulada = 0 AND date(s.fecha) BETWEEN :desde AND :hasta AND {_DE.format('s')} "
        "             UNION ALL "
        "             SELECT g.producto_id, g.cantidad, g.precio, g.costo FROM cargos g JOIN cuentas u ON u.id = g.cuenta_id "
        "             WHERE g.producto_id IS NOT NULL AND u.anulada_en IS NULL "
        f"            AND date(g.fecha) BETWEEN :desde AND :hasta AND {_DE.format('u')}) "
        "           GROUP BY producto_id) v ON v.producto_id = p.id "
        "LEFT JOIN (SELECT m.producto_id, SUM(-m.cantidad) AS tirado, SUM(-m.cantidad * m.costo_unitario) AS perdido "
        "           FROM movimientos m WHERE m.tipo = 'merma' AND date(m.fecha) BETWEEN :desde AND :hasta "
        f"          AND {_DE.format('m')} GROUP BY m.producto_id) t ON t.producto_id = p.id "
        "WHERE v.producto_id IS NOT NULL OR t.producto_id IS NOT NULL ORDER BY ganancia DESC", datos)


def por_sucursal(desde: str, hasta: str) -> list:
    sucursales = consultar("SELECT id, nombre FROM sucursales WHERE activo = 1 ORDER BY nombre")
    return [{"nombre": s["nombre"], **resumen(desde, hasta, s["id"])} for s in sucursales]
