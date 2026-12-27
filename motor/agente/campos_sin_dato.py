"""Una plantilla pide un dato que lo que recibe no trae: Jinja pinta vacío (o el «or 0») sin avisar. Lee lo que apunta
sondas/campos_de_fila.py durante el recorrido de la web."""
import json
import re


def campos_sin_dato(texto: str) -> list[str]:
    """Un error por plantilla y origen. Un campo que en esa plantilla sí llegó alguna vez no cuenta: es opcional a propósito."""
    dichos = [json.loads(m) for m in re.findall(r"^WEB_CAMPO (\{.*\})\s*$", texto, re.MULTILINE)]
    llegaron = {(d["plantilla"], d["campo"].lower()) for d in dichos if not d["falta"]}
    grupos: dict = {}
    for d in dichos:
        if d["falta"] and (d["plantilla"], d["campo"].lower()) not in llegaron:
            grupos.setdefault((d["plantilla"], d["lista"], tuple(d["hay"])), {}).setdefault(d["campo"], d["linea"])
    errores = []
    for (plantilla, lista, hay), campos in grupos.items():
        cuales = ", ".join(f"«{campo}» (línea {linea})" for campo, linea in list(campos.items())[:6])
        trae = ", ".join(hay)
        porque = (f"lo que recibe es una LISTA de filas, no una fila: en la vista pasa la fila (fetchone(), uno=True o [0]) o recórrela con "
                  f"for, y mira que la consulta entregue esos nombres (cada fila trae: {trae})" if lista else
                  f"la consulta no entrega eso (la fila trae: {trae}): añádelo al SELECT con ese nombre o usa el que sí trae")
        errores.append(f"la plantilla {plantilla} pide {cuales} y {porque}. La pantalla sale vacía o en 0 sin avisar.")
    return errores[:6]
