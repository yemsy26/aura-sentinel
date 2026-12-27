"""Las cuentas que el README anuncia tienen que entrar en una instalación limpia (m4336: anunciaba cuatro usuarios, el
programa solo creaba uno y con otra clave; en la copia de trabajo, con su base ya sembrada, no se notaba)."""

import re
import subprocess
from pathlib import Path

from .cuentas_web import LO_CREA_EL_SISTEMA, PARA_CREAR, parejas_con_etiqueta_fija, valor_etiquetado
from .proteccion import entorno_protegido
from .recorrido_web import entradas_que_valen

# «usuario `dueno`, clave `x`»: sin dos puntos, así que solo cuenta con los dos valores entre comillas.
PAREJA_ENTRE_COMILLAS = re.compile(
    r"(?i)\busuario\b\**\s*:?\s*\**[`'\"]([A-Za-z][\w.@-]{1,38})[`'\"]\**\s*(?:[,;/|·—-]|\by\b)?\s*(?:con\s+)?(?:la\s+)?"
    r"\**(?:contrase[ñn]a|clave|password)\b\**\s*:?\s*\**[`'\"]([^\s`'\"]{3,39})[`'\"]")
# El README manda preparar los datos con otro programa: en limpio y sin él no entra nadie que no sea de fábrica.
SIEMBRA_APARTE = re.compile(r"(?i)\bpy(?:thon3?)?\s+[\w./\\-]*(?:seed|sembrar|siembra|datos|demo|init|crear|poblar|setup)"
                            r"[\w./\\-]*\.py\b")
DATOS = (".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm", ".db-journal")


def anunciadas(raiz: Path) -> list[tuple[str, str, str]]:
    """(readme, usuario, contraseña) que dan los README de la raíz como ya existentes."""
    vistas: dict[tuple[str, str], str] = {}
    for p in sorted(raiz.glob("*.md")):
        if not re.match(r"(?i)(?:readme|leeme|léeme)\b", p.name):
            continue
        texto = p.read_text(encoding="utf-8", errors="replace")
        if SIEMBRA_APARTE.search(texto):
            return []
        # «Crea el usuario `juan`, clave `x`» es una instrucción; «el programa crea el usuario…» dice que ya está.
        sueltas = [par for linea in texto.splitlines() if LO_CREA_EL_SISTEMA.search(linea) or not PARA_CREAR.search(linea)
                   for par in PAREJA_ENTRE_COMILLAS.findall(linea)]
        for u, c in [*sueltas, *parejas_con_etiqueta_fija(texto)]:
            if u != c and valor_etiquetado(u) and valor_etiquetado(c):
                vistas.setdefault((u, c), p.name)
    return [(readme, u, c) for (u, c), readme in vistas.items()]


def dejar_en_limpio(copia: Path) -> None:
    """Quita de la COPIA lo que deja el haber usado el programa: la base y la clave de sesión."""
    for p in list(copia.rglob("*")):
        if p.is_file() and (p.name.lower().endswith(DATOS) or p.name.lower().startswith("clave_secreta")):
            p.unlink()


def no_entran(raiz: Path, copia: Path, entrada: Path, python: str, conocidos: list[tuple[str, str]]) -> list[str]:
    """Una frase por cada README cuyas cuentas no entran en la copia recién instalada. «conocidos» son otros accesos del
    proyecto: si en limpio no entra ni uno ni otro, el programa no se siembra solo (o no se puede probar) y no se dice nada."""
    cuentas = anunciadas(raiz)
    if not cuentas:
        return []
    try:
        dejar_en_limpio(copia)
    except OSError:
        return []
    pares = [(u, c) for _, u, c in cuentas]
    probar = [*pares[:8], *[p for p in conocidos if p not in pares][:4]]
    try:
        valen = entradas_que_valen(copia / entrada.relative_to(raiz), python, probar, copia,
                                   entorno_protegido(str(copia), str(raiz)))
    except (OSError, subprocess.SubprocessError):
        return []
    if not valen or not any(valen.values()):
        return []
    fallan: dict[str, list[str]] = {}
    for readme, u, c in cuentas[:8]:
        if valen.get((u, c)) is False:
            fallan.setdefault(readme, []).append(u)
    entra = next(u for (u, _), ok in valen.items() if ok)
    return [f"{readme}: anuncia para entrar {'las cuentas' if len(us) > 1 else 'la cuenta'} {', '.join(us)}, y en una "
            f"instalación limpia (sin la base de datos) no {'entran' if len(us) > 1 else 'entra'} con la contraseña que da "
            f"(con «{entra}» sí se entra). Haz que el programa cree al arrancar las cuentas que el README anuncia, con esas "
            "contraseñas, o corrige el README." for readme, us in fallan.items()]
