"""Comprueba lo que llega de los formularios. Ningún dato entra a la base de datos sin pasar por aquí."""

import math
import re
from datetime import date

MAXIMO_CANTIDAD = 1_000_000
MAXIMO_DINERO = 100_000_000


class ErrorDeUsuario(Exception):
    """Algo que la persona puede corregir: el mensaje se le muestra tal cual."""


def texto(valor, campo: str, obligatorio: bool = True, maximo: int = 120) -> str:
    limpio = " ".join(str(valor or "").split())
    if obligatorio and not limpio:
        raise ErrorDeUsuario(f"Falta {campo}.")
    if len(limpio) > maximo:
        raise ErrorDeUsuario(f"{campo.capitalize()}: el texto es demasiado largo (máximo {maximo} letras).")
    return limpio


def numero(valor, campo: str, minimo: float = 0, maximo: float = MAXIMO_CANTIDAD, vacio: float | None = None) -> float:
    """Número de `minimo` a `maximo`. Acepta coma decimal. Si el campo llega vacío devuelve `vacio`."""
    escrito = str(valor or "").strip().replace(",", ".")
    if not escrito:
        if vacio is not None:
            return vacio
        raise ErrorDeUsuario(f"Falta {campo}.")
    try:
        n = float(escrito)
    except ValueError:
        raise ErrorDeUsuario(f"{campo.capitalize()}: escribe un número.") from None
    if not math.isfinite(n) or abs(n) > maximo:
        raise ErrorDeUsuario(f"{campo.capitalize()}: ese número es demasiado grande o no es válido.")
    n = round(n, 3)
    if n < minimo:
        raise ErrorDeUsuario(f"{campo.capitalize()}: no puede ser menor que {minimo:g}.")
    return n


def positivo(valor, campo: str, maximo: float = MAXIMO_CANTIDAD) -> float:
    n = numero(valor, campo, maximo=maximo)
    if n <= 0:
        raise ErrorDeUsuario(f"{campo.capitalize()}: debe ser mayor que cero.")
    return n


def dinero(valor, campo: str, vacio: float | None = None) -> float:
    return round(numero(valor, campo, maximo=MAXIMO_DINERO, vacio=vacio), 2)


def identificador(valor, campo: str) -> int:
    """El id de algo elegido en una lista."""
    escrito = str(valor or "").strip()
    if not re.fullmatch(r"[0-9]{1,12}", escrito):
        raise ErrorDeUsuario(f"Elige {campo}.")
    return int(escrito)


def opcion(valor, campo: str, opciones) -> str:
    if valor not in opciones:
        raise ErrorDeUsuario(f"Elige {campo}.")
    return valor


def fecha(valor, campo: str, vacio: str | None = None) -> str:
    escrito = str(valor or "").strip()
    if not escrito and vacio is not None:
        return vacio
    try:
        return date.fromisoformat(escrito).isoformat()
    except ValueError:
        raise ErrorDeUsuario(f"{campo.capitalize()}: escribe una fecha válida.") from None


def telefono(valor) -> str:
    """Opcional; si se escribe, al menos 7 cifras."""
    escrito = texto(valor, "el teléfono", obligatorio=False, maximo=30)
    if escrito and (len(re.sub(r"\D", "", escrito)) < 7 or re.search(r"[^\d\s+\-().]", escrito)):
        raise ErrorDeUsuario("El teléfono debe tener al menos 7 cifras.")
    return escrito


def lineas(productos: list[str], cantidades: list[str]) -> list[tuple[int, float]]:
    """De dos listas paralelas del formulario (producto_id y cantidad) a [(producto, cantidad)] sin las vacías."""
    if len(productos) != len(cantidades) or len(productos) > 500:
        raise ErrorDeUsuario("El formulario llegó incompleto. Vuelve a cargar la página.")
    elegidos: dict[int, float] = {}
    for producto, cantidad in zip(productos, cantidades):
        n = numero(cantidad, "la cantidad", vacio=0)
        if n:
            id_ = identificador(producto, "un producto")
            elegidos[id_] = round(elegidos.get(id_, 0) + n, 3)
    if not elegidos:
        raise ErrorDeUsuario("Pon la cantidad de al menos un producto.")
    return list(elegidos.items())
