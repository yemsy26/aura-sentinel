from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from nucleo import caja
from nucleo.acceso import exige
from nucleo.formulario import dinero, opcion, texto

from . import sucursal_actual

bp = Blueprint("caja", __name__, url_prefix="/caja")


@bp.route("")
@exige("gerente", "cajero")
def ver():
    actual = caja.abierta(sucursal_actual())
    if actual is None:
        return render_template("caja.html", caja=None)
    return render_template("caja.html", caja=actual, esperado=caja.esperado(actual),
                           resumen=caja.resumen(actual), movimientos=caja.detalle(actual))


@bp.route("/abrir", methods=["POST"])
@exige("gerente", "cajero")
def abrir():
    monto = dinero(request.form.get("monto_inicial"), "Monto inicial", vacio=0)
    caja.abrir(sucursal_actual(), current_user.id, monto)
    flash("Caja abierta.", "ok")
    return redirect(url_for("caja.ver"))


@bp.route("/movimiento", methods=["POST"])
@exige("gerente", "cajero")
def movimiento():
    tipo = opcion(request.form.get("tipo"), "Tipo", ("gasto", "ingreso"))
    monto = dinero(request.form.get("monto"), "Monto")
    motivo = texto(request.form.get("motivo"), "Motivo")
    caja.gasto_o_ingreso(sucursal_actual(), tipo, monto, motivo, current_user.id)
    flash("Anotado en la caja.", "ok")
    return redirect(url_for("caja.ver"))


@bp.route("/cerrar", methods=["POST"])
@exige("gerente", "cajero")
def cerrar():
    contado = dinero(request.form.get("contado"), "Efectivo contado")
    nota = texto(request.form.get("nota"), "Nota", obligatorio=False, maximo=300)
    diferencia = caja.cerrar(sucursal_actual(), current_user.id, contado, nota)
    flash("Caja cerrada." if not diferencia else f"Caja cerrada con una diferencia de {diferencia:+.2f}.", "ok")
    return redirect(url_for("caja.ver"))


@bp.route("/historial")
@exige("gerente")
def historial():
    return render_template("caja_historial.html", cajas=caja.historial(sucursal_actual()))
