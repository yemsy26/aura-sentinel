"""Un campo que nace escondido aunque su opción ya viene elegida: solo aparece si se cambia de opción y se vuelve."""
from __future__ import annotations

import re
from pathlib import Path

from .pedido_web import entre_parentesis
from .proyecto import relativa

SELECT = re.compile(r"<select\b([^>]*)>(.*?)</select>", re.IGNORECASE | re.DOTALL)
OPCION = re.compile(r"""<option\b([^>]*?)\bvalue\s*=\s*["']([^"'{]+)["']([^>]*)>""", re.IGNORECASE)
PRIMERA = re.compile(r"<option\b[^>]*>", re.IGNORECASE)
ID = re.compile(r"""\bid\s*=\s*["']([\w-]+)["']""", re.IGNORECASE)
AL_CAMBIAR = re.compile(r"""\bonchange\s*=\s*["']\s*(\w+)\(""", re.IGNORECASE)
ESCONDIDO = re.compile(r"""<\w+\b(?=[^>]*\bstyle\s*=\s*["'][^"'>]*display\s*:\s*none)[^>]*\bid\s*=\s*["']([\w-]+)["'][^>]*>""", re.IGNORECASE)
NOMBRE_SUELTO = re.compile(r"^\s*(\w+)\s*$")


def _elegida(opciones: str) -> str:
    """El valor con el que se abre el desplegable; vacío si no es fijo («Seleccione…», o lo pone la plantilla)."""
    if "{%" in opciones or not (primera := PRIMERA.search(opciones)):
        return ""
    todas = [(m[2], m[1] + m[3]) for m in OPCION.finditer(opciones)]
    marcada = next((v for v, atributos in todas if re.search(r"\bselected\b", atributos)), None)
    return marcada or (todas[0][0] if todas and OPCION.match(primera[0]) else "")


def _funcion(texto: str, nombre: str) -> str:
    m = re.search(rf"\bfunction\s+{nombre}\s*\(|\b{nombre}\s*=\s*(?:async\s*)?(?:function\s*)?\(", texto)
    if not m:
        return ""
    desde, nivel = texto.find("{", m.end()), 0
    for i in range(desde, len(texto)) if desde > 0 else ():
        nivel += {"{": 1, "}": -1}.get(texto[i], 0)
        if not nivel:
            return texto[desde:i + 1]
    return ""


def _al_cambiar(texto: str, desplegable: str, atributos: str) -> tuple[str, str]:
    """(lo que hace al cambiar ese desplegable, nombre de la función si lo tiene)"""
    if m := AL_CAMBIAR.search(atributos):
        return _funcion(texto, m[1]), m[1]
    por_id = rf"""(?:getElementById\(\s*["']{re.escape(desplegable)}["']\s*\)|querySelector\(\s*["']#{re.escape(desplegable)}["']\s*\))"""
    variable = re.search(rf"\b(\w+)\s*=\s*(?:document\.)?{por_id}\s*[;,\n]", texto)
    quien = por_id + (rf"|\b{variable[1]}" if variable else "")
    if not (m := re.search(rf"""(?:{quien})\??\.addEventListener\(\s*["'](?:change|input)["']\s*,""", texto)):
        return "", ""
    hace = entre_parentesis(texto, m.end())
    nombre = NOMBRE_SUELTO.match(hace)
    return (_funcion(texto, nombre[1]), nombre[1]) if nombre else (hace, "")


def _lo_ensena(hace: str, campo: str, valor: str) -> bool:
    quien = rf"""(?:["']#?{re.escape(campo)}["']\s*\)"""
    if variable := re.search(rf"""\b(\w+)\s*=\s*(?:document\.)?\w+\(\s*["']#?{re.escape(campo)}["']\s*\)""", hace):
        quien += rf"|\b{variable[1]}"
    ve = rf"""{quien})\.style\.display\s*=\s*"""
    igual = rf"""={{2,3}}\s*["']{re.escape(valor)}["']"""
    return bool(re.search(rf"""{ve}\(?[^;?\n]*{igual}\s*\)?\s*\?\s*["'](?!none)""", hace)
                or re.search(rf"""\bif\s*\((?:[^()&|]|\([^()]*\))*?{igual}\s*\)\s*\{{?[^}}]*?{ve}["'](?!none)""", hace))


def campo_escondido(raiz: Path, pantallas: dict[Path, str], inf) -> None:
    for p, texto in pantallas.items():
        escondidos = {m[1]: m.start() for m in ESCONDIDO.finditer(texto)}
        for s in SELECT.finditer(texto) if escondidos else ():
            valor, quien = _elegida(s[2]), ID.search(s[1])
            if not valor or not quien:
                continue
            hace, nombre = _al_cambiar(texto, quien[1], s[1])
            if not hace or re.search(r"dispatchEvent\(", texto) or nombre and len(re.findall(rf"\b{nombre}\s*\(", texto)) > 2:
                continue  # también se ejecuta al abrir la página
            for campo, donde in escondidos.items():
                if _lo_ensena(hace, campo, valor):
                    inf.errores.append(
                        f"{relativa(p, raiz)}:{texto.count(chr(10), 0, donde) + 1} «{campo}» nace escondido (display:none) aunque «{valor}», la opción que "
                        f"lo enseña, ya viene elegida en «{quien[1]}»: quien abre la página no ve el campo y no puede rellenarlo si no cambia de opción "
                        "y vuelve. Quítale el display:none, o ejecuta al cargar lo mismo que haces al cambiar.")
