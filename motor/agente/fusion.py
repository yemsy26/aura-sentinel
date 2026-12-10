"""Un merge no pierde lo que la otra rama no tocó.

m4185 git_conflicto: con el mandato «sin perder lo que ya hice en main», el agente resolvió el conflicto de config.json dejando
el lado de la otra rama entero y perdió `"nombre": "demo-main"`, una línea que esa rama no había tocado (git junta líneas
contiguas en un solo bloque y no enseña la base). Aquí se compara, línea a línea, la base, cada lado y el resultado.
"""
import difflib
import json
import re
from dataclasses import dataclass

SOLO_SIGNOS = re.compile(r"^[\W_]{1,3}$")  # «}», «)», «end»... no dicen nada de qué se perdió
MARCA = re.compile(r"^<<<<<<< .*$[\s\S]*?^>>>>>>> ", re.MULTILINE)


@dataclass(frozen=True)
class Perdida:
    lado: str          # de quién era la línea (nombre de la rama)
    linea: str         # la línea que falta en el resultado
    original: str | None  # la línea de la base a la que sustituía, si se sabe
    otro_la_toco: bool    # el otro lado también cambió esa parte de la base: es un conflicto de verdad
    clave: str = ""      # en un JSON, la clave en la que tiene que estar


# `git commit` o `git merge --continue` (con opciones de git delante: -c k=v, -C dir, --no-pager), también dentro de una cadena
# con && o ;. No coinciden «git log --grep commit», «git commit-tree», «echo git commit» ni «git merge x».
CIERRA_FUSION = re.compile(r"(?:^|[&|;(\s])git(?:\.exe)?(?:\s+-{1,2}[\w-]+(?:[= ][^\s&|;-]\S*)?)*\s+(?:commit|merge\s+--continue)(?![\w-])",
                           re.IGNORECASE)


def cierra_fusion(comando: str) -> bool:
    """¿El comando hace el commit con el que termina un merge? Quita primero lo que está entre comillas de un echo."""
    return bool(CIERRA_FUSION.search(re.sub(r"(?i)\becho\b[^&|;]*", " ", comando)))


# `-X ours|theirs` resuelve los conflictos quedándose con un lado y `-s ours` tira la otra rama entera; git hace el commit solo,
# así que la comprobación del merge no llega a correr (m4285: --strategy-option=theirs tras un commit rechazado).
_GIT = (r"(?:^|[&|;(\s\"])(?i:git(?:\.exe)?)(?:\s+-{1,2}[\w-]+(?:[= ][^\s&|;-]\S*)?)*\s+")
DESCARTA_LADO = re.compile(
    _GIT + r"(?:(?:merge|pull|rebase|cherry-pick)(?![\w-])[^&|;\n]*?\s(?:-X\s*|--strategy-option(?:=|\s+))[\"']?(?:ours|theirs)"
    r"|(?:merge|pull|rebase)(?![\w-])[^&|;\n]*?\s(?:-s\s*|--strategy(?:=|\s+))[\"']?ours)(?![\w-])")
MENSAJE = re.compile(r"(?<=\s)(?:-m|--message)[= ]?(?:\"[^\"]*\"|'[^']*')")


def descarta_un_lado(comando: str) -> bool:
    """¿El comando junta ramas tirando lo de un lado? Sin contar lo que dicen un echo o el mensaje del commit."""
    return bool(DESCARTA_LADO.search(MENSAJE.sub(" ", re.sub(r"(?i)\becho\b[^&|;]*", " ", comando))))


RECHAZO_LADO = ("RECHAZADO: con -X ours/theirs (o -s ours) git descarta lo de un lado sin enseñártelo y hace el commit solo. "
                "Repite sin esa opción: si no hay conflicto sale igual, y si lo hay resuélvelo en los archivos conservando lo "
                "que cambió cada rama y haz el commit. (Si el usuario te pidió quedarte con un lado entero, repite el comando.)")
AVISO_LADO = ("\n[AVISO: git resolvió quedándose con un lado entero: lo que el otro lado tenía en esas partes se ha perdido. "
              "Dilo en tu resumen.]")


def marcas_sin_quitar(texto: str) -> bool:
    return bool(MARCA.search(texto))


def perdidas(base: str, nuestro: str, suyo: str, resultado: str, nombres: tuple[str, str] = ("HEAD", "la otra rama")) -> list[Perdida]:
    """Líneas que un lado añadió o cambió respecto a la base y que el resultado no tiene."""
    por_lineas = (_de_un_lado(base, nuestro, suyo, resultado, nombres[0])
                  + _de_un_lado(base, suyo, nuestro, resultado, nombres[1]))
    ya = {(p.lado, p.linea.rstrip(",")) for p in por_lineas}
    por_claves = _por_claves(base, nuestro, resultado, suyo, nombres[0]) + _por_claves(base, suyo, resultado, nuestro, nombres[1])
    return por_lineas + [p for p in por_claves if (p.lado, p.linea) not in ya]


def _claves(texto: str) -> dict[tuple[str, ...], str] | None:
    """{ruta de claves: valor} de un objeto JSON; None si el texto no lo es."""
    def bajar(valor, ruta):
        if isinstance(valor, dict) and (valor or not ruta):
            for k, v in valor.items():
                bajar(v, (*ruta, k))
        else:
            hojas[ruta] = json.dumps(valor, ensure_ascii=False, sort_keys=True)
    hojas = {}
    try:
        objeto = json.loads(texto.lstrip("﻿"))
        if not isinstance(objeto, dict):
            return None
        bajar(objeto, ())
    except (ValueError, RecursionError):
        return None
    return hojas


def _por_claves(base: str, lado: str, resultado: str, otro: str, nombre: str) -> list[Perdida]:
    """En un JSON no basta con que la línea esté: tiene que estar en su clave (m4279: version 2 metida en un bloque anidado)."""
    b, x, r, o = (_claves(t) for t in (base, lado, resultado, otro))
    if b is None or x is None or r is None or o is None:
        return []
    par = lambda ruta, valor: f"{json.dumps(ruta[-1], ensure_ascii=False)}: {valor}"
    return [Perdida(nombre, par(ruta, v), par(ruta, b[ruta]) if ruta in b else None, o.get(ruta) != b.get(ruta), ".".join(ruta))
            for ruta, v in x.items() if b.get(ruta) != v and r.get(ruta) != v]


def _de_un_lado(base: str, lado: str, otro: str, resultado: str, nombre: str) -> list[Perdida]:
    b, x = base.splitlines(), lado.splitlines()
    en_resultado = {l.strip() for l in resultado.splitlines()}
    en_otro = {l.strip() for l in otro.splitlines()}
    hallado = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [l.strip() for l in b], [l.strip() for l in x],
                                                       autojunk=False).get_opcodes():
        if tag not in ("replace", "insert"):
            continue
        bloque = [l.strip() for l in b[i1:i2]]
        for k, linea in enumerate(x[j1:j2]):
            s = linea.strip()
            if not s or SOLO_SIGNOS.match(s) or s in en_resultado:
                continue
            if tag == "replace" and i2 - i1 == j2 - j1:
                original = bloque[k]
                otro_toco = original not in en_otro
            elif tag == "replace":
                original, otro_toco = None, any(l not in en_otro for l in bloque)
            else:
                original, otro_toco = None, False
            hallado.append(Perdida(nombre, s, original, otro_toco))
    return hallado


def _linea(p: Perdida, archivo: str) -> str:
    if p.clave:
        return (f"- {archivo}: la clave `{p.clave}` tiene que quedar como `{p.linea}` (de {p.lado}; la otra rama no la cambió). "
                "Que esa línea esté dentro de otro bloque no cuenta.")
    if p.original is not None and not p.otro_la_toco:
        return f"- {archivo}: `{p.linea}` (de {p.lado}); en la base era `{p.original}` y la otra rama no la cambió."
    return f"- {archivo}: `{p.linea}` (de {p.lado}), que la otra rama no cambió."


def rechazo(por_archivo: dict[str, list[Perdida]]) -> str:
    """El mensaje de RECHAZADO con lo que el resultado quita y no se debía quitar."""
    lista = [_linea(p, f) for f, ps in por_archivo.items() for p in ps if not p.otro_la_toco]
    return ("RECHAZADO: este commit del merge dejaría fuera cambios que la otra rama no tocó (no hay conflicto en ellos, así "
            "que se conservan los dos lados):\n" + "\n".join(lista[:12]) +
            "\nRecupéralas en el archivo con editar y vuelve a hacer el commit. Con la marca `|||||||` ves la base: lo que solo "
            "cambió un lado se conserva; solo si los DOS cambiaron la misma línea eliges una. (Si el usuario te pidió quedarte "
            "con un lado entero, repite el commit.)")


def nota_de_conflictos(por_archivo: dict[str, list[Perdida]]) -> str:
    """Lo que los dos lados cambiaron y de lo que el resultado no tiene una de las versiones: para decirlo en el resumen."""
    lista = [f"- {f}: no está `{p.linea}` (de {p.lado}); {('en la base era `' + p.original + '`') if p.original else 'la otra rama también cambió esa parte'}."
             for f, ps in por_archivo.items() for p in ps if p.otro_la_toco]
    if not lista:
        return ""
    return ("\n[Conflictos reales (los dos lados cambiaron la misma parte) en los que el resultado no tiene una de las versiones; "
            "di en tu resumen qué elegiste y por qué:\n" + "\n".join(lista[:10]) + "]")
