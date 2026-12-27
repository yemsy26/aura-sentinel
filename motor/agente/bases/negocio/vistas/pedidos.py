from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from negocio import MEDIOS_DE_PAGO
from nucleo import inventario, pedidos
from nucleo.acceso import exige
from nucleo.formulario import dinero, fecha, lineas, opcion, telefono, texto

from . import de_mi_sucursal, sucursal_actual

bp = Blueprint("pedidos", __name__, url_prefix="/pedidos")


@bp.route("")
@exige("gerente", "cajero", "operario")
def lista():
    todos = request.args.get("ver") == "todos"
    filas = pedidos.listar(sucursal_actual(), abiertos=not todos)
    return render_template("pedidos_lista.html", pedidos=filas, todos=todos)


@bp.route("/nuevo", methods=["GET", "POST"])
@exige("gerente", "cajero")
def nuevo():
    sucursal_id = sucursal_actual()
    if request.method == "POST":
        datos = {
            "cliente": texto(request.form.get("cliente"), "Cliente"),
            "telefono": telefono(request.form.get("telefono")),
            "a_domicilio": opcion(request.form.get("entrega"), "Entrega", ("local", "domicilio")) == "domicilio",
            "direccion": texto(request.form.get("direccion"), "Dirección", obligatorio=False, maximo=200),
            "para": fecha(request.form.get("para"), "Para cuándo"),
            "anticipo": dinero(request.form.get("anticipo"), "Anticipo", vacio=0),
            "medio": opcion(request.form.get("medio"), "Forma de pago", MEDIOS_DE_PAGO),
            "nota": texto(request.form.get("nota"), "Nota", obligatorio=False, maximo=300),
        }
        pedidas = lineas(request.form.getlist("producto_id"), request.form.getlist("cantidad"))
        pedido_id = pedidos.crear(sucursal_id, current_user.id, datos, pedidas)
        flash("Pedido anotado.", "ok")
        return redirect(url_for("pedidos.detalle", pedido_id=pedido_id))
    en_venta = [p for p in inventario.productos("producto") if p["precio"] > 0]
    return render_template("pedidos_nuevo.html", productos=en_venta, medios=MEDIOS_DE_PAGO, hoy=date.today().isoformat())


@bp.route("/<int:pedido_id>")
@exige("gerente", "cajero", "operario")
def detalle(pedido_id):
    pedido = de_mi_sucursal(pedidos.pedido(pedido_id))
    return render_template("pedidos_detalle.html", pedido=pedido, lineas=pedidos.lineas_de(pedido_id),
                           medios=MEDIOS_DE_PAGO)


@bp.route("/<int:pedido_id>/listo", methods=["POST"])
@exige("gerente", "cajero", "operario")
def listo(pedido_id):
    de_mi_sucursal(pedidos.pedido(pedido_id))
    pedidos.marcar_listo(pedido_id)
    flash("Pedido listo para entregar.", "ok")
    return redirect(url_for("pedidos.detalle", pedido_id=pedido_id))


@bp.route("/<int:pedido_id>/entregar", methods=["POST"])
@exige("gerente", "cajero")
def entregar(pedido_id):
    de_mi_sucursal(pedidos.pedido(pedido_id))
    pedidos.entregar(pedido_id, current_user.id, opcion(request.form.get("medio"), "Forma de pago", MEDIOS_DE_PAGO))
    flash("Entregado y cobrado.", "ok")
    return redirect(url_for("pedidos.detalle", pedido_id=pedido_id))


@bp.route("/<int:pedido_id>/cancelar", methods=["POST"])
@exige("gerente", "cajero")
def cancelar(pedido_id):
    de_mi_sucursal(pedidos.pedido(pedido_id))
    devolver = opcion(request.form.get("devolver"), "Anticipo", ("si", "no")) == "si"
    pedidos.cancelar(pedido_id, current_user.id, devolver)
    flash("Pedido cancelado.", "ok")
    return redirect(url_for("pedidos.detalle", pedido_id=pedido_id))
