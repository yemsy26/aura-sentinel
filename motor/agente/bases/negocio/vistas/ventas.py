from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from negocio import MEDIOS_DE_PAGO
from nucleo import caja, inventario, ventas
from nucleo.acceso import exige
from nucleo.formulario import dinero, fecha, lineas, opcion, texto

from . import de_mi_sucursal, sucursal_actual

bp = Blueprint("ventas", __name__, url_prefix="/ventas")


@bp.route("/nueva", methods=["GET", "POST"])
@exige("gerente", "cajero")
def nueva():
    sucursal_id = sucursal_actual()
    if request.method == "POST":
        pedidas = lineas(request.form.getlist("producto_id"), request.form.getlist("cantidad"))
        medio = opcion(request.form.get("medio"), "Forma de pago", MEDIOS_DE_PAGO)
        inicial = dinero(request.form.get("monto_inicial"), "Monto inicial de la caja", vacio=0)
        venta_id = ventas.vender(sucursal_id, current_user.id, pedidas, medio, inicial)
        flash("Venta cobrada.", "ok")
        return redirect(url_for("ventas.detalle", venta_id=venta_id))
    todos = inventario.existencias(sucursal_id, "producto")
    # Primero lo que hay; lo que no tiene precio no se puede vender.
    en_venta = sorted((p for p in todos if p["precio"] > 0), key=lambda p: p["cantidad"] <= 0)
    return render_template("ventas_nueva.html", productos=en_venta, sin_precio=len(todos) - len(en_venta),
                           medios=MEDIOS_DE_PAGO, caja_abierta=caja.abierta(sucursal_id) is not None)


@bp.route("")
@exige("gerente", "cajero")
def lista():
    hoy = date.today().isoformat()
    desde = fecha(request.args.get("desde"), "Desde", vacio=hoy)
    hasta = fecha(request.args.get("hasta"), "Hasta", vacio=hoy)
    solo = current_user.id if current_user.rol == "cajero" else None
    filas = ventas.listar(sucursal_actual(), desde, hasta, solo)
    total = sum(v["total"] for v in filas if not v["anulada"])
    return render_template("ventas_lista.html", ventas=filas, desde=desde, hasta=hasta, total=total)


@bp.route("/<int:venta_id>")
@exige("gerente", "cajero")
def detalle(venta_id):
    venta = de_mi_sucursal(ventas.venta(venta_id))
    if current_user.rol == "cajero" and venta["usuario_id"] != current_user.id:
        abort(404)
    return render_template("ventas_detalle.html", venta=venta, lineas=ventas.lineas_de(venta_id))


@bp.route("/<int:venta_id>/anular", methods=["POST"])
@exige("gerente")
def anular(venta_id):
    de_mi_sucursal(ventas.venta(venta_id))
    ventas.anular(venta_id, texto(request.form.get("motivo"), "Motivo"), current_user.id)
    flash("Venta anulada: el producto volvió al inventario y el dinero salió de la caja.", "ok")
    return redirect(url_for("ventas.detalle", venta_id=venta_id))
