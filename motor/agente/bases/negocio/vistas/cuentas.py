from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from negocio import MEDIOS_DE_PAGO
from nucleo import cuentas, inventario
from nucleo.acceso import exige, puede
from nucleo.formulario import ErrorDeUsuario, dinero, identificador, opcion, positivo, telefono, texto

from . import de_mi_sucursal, sucursal_actual

bp = Blueprint("cuentas", __name__, url_prefix="/cuentas")


def _mia(cuenta_id: int):
    return de_mi_sucursal(cuentas.cuenta(cuenta_id))


def _volver(cuenta_id: int, mensaje: str):
    flash(mensaje, "ok")
    return redirect(url_for("cuentas.detalle", cuenta_id=cuenta_id))


def _medio() -> str:
    return opcion(request.form.get("medio"), "Forma de pago", MEDIOS_DE_PAGO)


@bp.route("")
@exige("gerente", "cajero")
def lista():
    pendientes = request.args.get("ver") != "todas"
    filas = cuentas.listar(sucursal_actual(), pendientes=pendientes)
    return render_template("cuentas_lista.html", cuentas=filas, pendientes=pendientes,
                           por_cobrar=cuentas.por_cobrar(sucursal_actual()))


@bp.route("/nueva", methods=["GET", "POST"])
@exige("gerente", "cajero")
def nueva():
    if request.method == "POST":
        cuenta_id = cuentas.abrir(sucursal_actual(), current_user.id, texto(request.form.get("cliente"), "Cliente"),
                                  telefono=telefono(request.form.get("telefono")))
        return _volver(cuenta_id, "Cuenta abierta. Carga lo que se cobra.")
    return render_template("cuentas_nueva.html")


@bp.route("/<int:cuenta_id>")
@exige("gerente", "cajero", "operario")
def detalle(cuenta_id):
    cuenta = _mia(cuenta_id)
    productos = [] if cuenta["anulada_en"] else inventario.existencias(cuenta["sucursal_id"])
    return render_template("cuentas_detalle.html", cuenta=cuenta, cargos=cuentas.cargos_de(cuenta_id),
                           abonos=cuentas.abonos_de(cuenta_id), productos=productos, medios=MEDIOS_DE_PAGO)


@bp.route("/<int:cuenta_id>/servicio", methods=["POST"])
@exige("gerente", "cajero")
def servicio(cuenta_id):
    _mia(cuenta_id)
    cuentas.cargar(cuenta_id, current_user.id, texto(request.form.get("concepto"), "Concepto"),
                   dinero(request.form.get("precio"), "Precio"))
    return _volver(cuenta_id, "Cargado.")


@bp.route("/<int:cuenta_id>/producto", methods=["POST"])
@exige("gerente", "cajero", "operario")
def producto(cuenta_id):
    _mia(cuenta_id)
    cuentas.cargar_producto(cuenta_id, current_user.id, identificador(request.form.get("producto_id"), "Producto"),
                            positivo(request.form.get("cantidad"), "Cantidad"))
    return _volver(cuenta_id, "Cargado y descontado de las existencias.")


@bp.route("/<int:cuenta_id>/quitar/<int:cargo_id>", methods=["POST"])
@exige("gerente", "cajero")
def quitar(cuenta_id, cargo_id):
    # La cuenta de un trabajo no la vacía el cajero desde aquí: se quita desde la pantalla del trabajo.
    if _mia(cuenta_id)["origen"] and not puede("gerente"):
        abort(403)
    if cargo_id in {g["id"] for g in cuentas.cargos_de(cuenta_id)}:
        cuentas.quitar(cargo_id, current_user.id)
    return _volver(cuenta_id, "Cargo quitado.")


@bp.route("/<int:cuenta_id>/abonar", methods=["POST"])
@exige("gerente", "cajero")
def abonar(cuenta_id):
    _mia(cuenta_id)
    cuentas.abonar(cuenta_id, current_user.id, dinero(request.form.get("monto"), "Monto"), _medio())
    return _volver(cuenta_id, "Cobro anotado en la caja.")


@bp.route("/<int:cuenta_id>/vuelto", methods=["POST"])
@exige("gerente", "cajero")
def vuelto(cuenta_id):
    _mia(cuenta_id)
    cuentas.devolver_de_mas(cuenta_id, current_user.id, _medio())
    return _volver(cuenta_id, "Vuelto entregado.")


@bp.route("/<int:cuenta_id>/anular", methods=["POST"])
@exige("gerente")
def anular(cuenta_id):
    if _mia(cuenta_id)["origen"]:
        raise ErrorDeUsuario("Esta cuenta es de un trabajo: se anula cancelando el trabajo.")
    devolver = opcion(request.form.get("devolver"), "Devolución", ("si", "no")) == "si"
    cuentas.anular(cuenta_id, current_user.id, devolver, _medio() if request.form.get("medio") else None)
    return _volver(cuenta_id, "Cuenta anulada.")
