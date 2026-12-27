from datetime import date

from flask import Blueprint, redirect, render_template, request, session, url_for
from flask_login import current_user
from nucleo import caja, cuentas, informes, inventario, pedidos, ventas
from nucleo.acceso import ROLES, exige
from nucleo.datos import uno
from nucleo.formulario import identificador

from . import sucursal_actual, sucursales_activas

bp = Blueprint("inicio", __name__)


@bp.route("/")
@exige(*ROLES)
def ver():
    sucursal_id, rol, hoy = sucursal_actual(), current_user.rol, date.today().isoformat()
    datos = {"pedidos": pedidos.listar(sucursal_id),  # «bajos»: lo que está en el mínimo o por debajo
             "bajos": [p for p in inventario.existencias(sucursal_id) if p["minimo"] > 0 and p["cantidad"] <= p["minimo"]]}
    if rol in ("admin", "gerente"):
        datos["hoy"] = informes.resumen(hoy, hoy, sucursal_id)
    elif rol == "cajero":
        propias = [v for v in ventas.listar(sucursal_id, hoy, hoy, current_user.id) if not v["anulada"]]
        # Lo que cobró en cuentas (anticipos, saldos) también es suyo; lo anulado con devolución no cuenta. La consulta
        # va aquí para que una portada propia no deje en nucleo una función que ya nadie usa.
        cobros = uno("SELECT COUNT(DISTINCT CASE WHEN a.monto > 0 THEN a.cuenta_id END) AS cuantas, "
                     "ROUND(COALESCE(SUM(a.monto), 0), 2) AS total FROM abonos a JOIN cuentas c ON c.id = a.cuenta_id "
                     "WHERE a.usuario_id = ? AND c.sucursal_id = ? AND date(a.fecha) = ? "
                     "AND (c.anulada_en IS NULL OR c.devuelto = 0)", (current_user.id, sucursal_id, hoy))
        datos["mias"] = {"cuantas": len(propias) + cobros["cuantas"],
                         "total": sum(v["total"] for v in propias) + cobros["total"]}
    if rol in ("admin", "gerente", "cajero"):
        datos["caja_abierta"] = caja.abierta(sucursal_id) is not None
        datos["por_cobrar"] = cuentas.por_cobrar(sucursal_id)
    return render_template("inicio.html", **datos)


@bp.route("/sucursal-activa", methods=["POST"])
@exige()
def sucursal_activa():
    elegida = identificador(request.form.get("sucursal_id"), "Sucursal")
    if any(s["id"] == elegida for s in sucursales_activas()):
        session["sucursal_id"] = elegida
    return redirect(url_for("inicio.ver"))
