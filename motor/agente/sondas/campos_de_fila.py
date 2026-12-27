"""Lo carga web_arranque con el Python del proyecto: apunta cuándo una plantilla pide a una fila, o a una lista de filas, un dato que no trae.

m4336: la vista pasaba una lista (consultar) y la plantilla leía ingresos_mes.repuestos; Jinja no avisa y con «or 0» la pantalla mostraba 0.00
para siempre.

Salida: «WEB_CAMPO {plantilla, linea, campo, lista, hay, falta}», una vez por plantilla, campo y resultado (lo lee agente/campos_sin_dato.py)."""
import json
import sqlite3
import sys


def _mira(objeto, campo: str):
    """(¿falta?, ¿es una lista?, las columnas que hay) si objeto es una fila o una lista de filas; None si es otra cosa."""
    if isinstance(objeto, sqlite3.Row):
        hay = list(objeto.keys())
        return campo.lower() not in [c.lower() for c in hay] and not hasattr(objeto, campo), False, hay
    if type(objeto) in (list, tuple) and objeto and isinstance(objeto[0], (sqlite3.Row, dict)) and not hasattr(objeto, campo):
        return True, True, list(map(str, objeto[0].keys()))
    return None


def vigilar(app) -> None:
    env, dichos = app.jinja_env, set()

    def apuntar(objeto, campo, marco) -> None:
        plantilla = marco.f_globals.get("__jinja_template__")  # None si quien pide es un filtro de Jinja, no la plantilla
        visto = plantilla is not None and _mira(objeto, campo)
        if not visto:
            return
        falta, lista, hay = visto
        nombre = plantilla.name or "escrita dentro del código"  # render_template_string
        if (nombre, campo, falta) not in dichos:
            dichos.add((nombre, campo, falta))
            print("WEB_CAMPO " + json.dumps({"plantilla": nombre, "linea": plantilla.get_corresponding_lineno(marco.f_lineno),
                                             "campo": campo, "lista": lista, "hay": hay[:12], "falta": falta}), flush=True)

    def envolver(funcion):
        def pedir(objeto, campo):
            if isinstance(campo, str) and isinstance(objeto, (sqlite3.Row, list, tuple)):
                try:
                    apuntar(objeto, campo, sys._getframe(1))
                except Exception:  # comprobar no debe romper la página
                    pass
            return funcion(objeto, campo)
        return pedir

    env.getattr = envolver(env.getattr)  # fila.campo
    env.getitem = envolver(env.getitem)  # fila["campo"]
