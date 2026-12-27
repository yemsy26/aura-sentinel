from datetime import date

from flask import Blueprint, render_template, request
from flask_login import current_user
from nucleo import informes
from nucleo.acceso import exige
from nucleo.formulario import fecha

from . import sucursal_actual

bp = Blueprint("informes", __name__, url_prefix="/informes")


@bp.route("")
@exige("gerente")
def ver():
    hoy = date.today()
    desde = fecha(request.args.get("desde"), "Desde", vacio=hoy.replace(day=1).isoformat())
    hasta = fecha(request.args.get("hasta"), "Hasta", vacio=hoy.isoformat())
    dueno = current_user.rol == "admin"
    todas = dueno and request.args.get("todas") == "1"
    sucursal = None if todas else sucursal_actual()
    return render_template("informes.html", desde=desde, hasta=hasta, todas=todas,
                           total=informes.resumen(desde, hasta, sucursal),
                           productos=informes.por_producto(desde, hasta, sucursal),
                           por_sucursal=informes.por_sucursal(desde, hasta) if dueno else [])
