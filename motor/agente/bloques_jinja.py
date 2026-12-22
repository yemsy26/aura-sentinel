"""Bloques de plantilla sin cerrar ({% if %}, {% for %}, {% block %}…), con la línea del que se quedó abierto.

Jinja solo dice «Encountered unknown tag 'endblock'… the innermost block is 'if'», sin la línea de ese if: Aura pasó varias
vueltas buscándolo en una plantilla de 90 líneas (m4317). Aquí se dice al escribir el archivo, antes de abrir la página."""
from __future__ import annotations

import re

CON_CIERRE = {"if", "for", "block", "macro", "call", "filter", "with", "autoescape", "set"}
PIEZA = re.compile(r"\{#.*?#\}|\{%[-+]?\s*(raw|verbatim|comment)\b[^%]*%\}.*?\{%[-+]?\s*end\1\s*[-+]?%\}|\{\{.*?\}\}|"
                   r"\{%[-+]?\s*(\w+)(.*?)[-+]?%\}", re.DOTALL)


def _sangria(texto: str, pos: int) -> int | None:
    """Espacios delante de la etiqueta si es lo primero de su línea."""
    delante = texto[texto.rfind("\n", 0, pos) + 1:pos]
    return None if delante.strip() else len(delante.expandtabs(4))


def bloque_mal(texto: str) -> tuple[int, str] | None:
    """(línea, qué pasa) del primer bloque mal cerrado, o None. Las etiquetas que no son de Jinja no se juzgan."""
    marcas = [(m.group(2), m.group(3), m.start()) for m in PIEZA.finditer(texto) if m.group(2)]
    ajenas = any(n.startswith("end") and n[3:] not in CON_CIERRE for n, _, _ in marcas)
    abiertos: list[tuple[str, int, int | None]] = []
    parejas: list[tuple[str, int, int | None, int | None]] = []  # (bloque, línea, sangría al abrir, al cerrar)

    def linea(pos: int) -> int:
        return texto.count("\n", 0, pos) + 1

    def sin_cerrar(nombre: str, n: int, hasta: str) -> tuple[int, str]:
        # Un endif de menos se come el del bloque de fuera: la sangría dice cuál es el que no se cerró.
        otro = next((p for p in parejas if p[0] == nombre and p[1] > n and None not in p[2:] and p[3] < p[2]), None)
        pista = f" Por la sangría, el que se quedó sin cerrar parece el de la línea {otro[1]}." if otro else ""
        return n, f"el {{% {nombre} %}} de la línea {n} se queda abierto: falta su {{% end{nombre} %}} {hasta}.{pista}"

    for nombre, resto, pos in marcas:
        if nombre in CON_CIERRE and not (nombre == "set" and "=" in resto):
            abiertos.append((nombre, linea(pos), _sangria(texto, pos)))
        elif nombre in ("else", "elif"):
            if ajenas or (abiertos and abiertos[-1][0] in ("if", "for")):
                continue
            if abiertos:
                return linea(pos), (f"el {{% {nombre} %}} de la línea {linea(pos)} no está dentro de ningún {{% if %}}: lo "
                                    f"último abierto es el {{% {abiertos[-1][0]} %}} de la línea {abiertos[-1][1]}.")
            return linea(pos), f"el {{% {nombre} %}} de la línea {linea(pos)} no tiene {{% if %}} delante."
        elif nombre.startswith("end") and nombre[3:] in CON_CIERRE:
            if not abiertos or all(a[0] != nombre[3:] for a in abiertos):
                return linea(pos), f"sobra el {{% {nombre} %}} de la línea {linea(pos)}: no hay ningún {{% {nombre[3:]} %}} abierto."
            if abiertos[-1][0] != nombre[3:]:
                return sin_cerrar(*abiertos[-1][:2], f"antes del {{% {nombre} %}} de la línea {linea(pos)}")
            que, n, antes = abiertos.pop()
            parejas.append((que, n, antes, _sangria(texto, pos)))
    return sin_cerrar(*abiertos[-1][:2], "antes del final") if abiertos else None


def js_sin_jinja(codigo: str) -> str | None:
    """El <script> de una plantilla tal como lo leería el navegador: {{ x }} pasa a ser un nombre. None si lleva {% %}: lo
    que quede depende de lo que elija el servidor y Node acusaría un «Unexpected token '%'» que no existe."""
    if "{%" in codigo:
        return None
    return re.sub(r"\{\{.*?\}\}", lambda m: "_0" + "\n" * m.group().count("\n"), re.sub(r"\{#.*?#\}", "", codigo, flags=re.DOTALL),
                  flags=re.DOTALL)
