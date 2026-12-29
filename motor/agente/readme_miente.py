"""El README y la respuesta final frente al programa: dónde quedan los datos, en qué puerto se abre y dónde está la clave.

m4334: el README mandaba copiar `taller.db` y abrir el 8000; el programa guardaba en `datos.db` y abría el 5050. Quien hiciera la
copia de seguridad siguiendo el README no copiaba nada. m4335: la respuesta final dijo que la contraseña inicial estaba en
`clave_secreta.txt`, que es la clave con la que Flask firma las sesiones: con ella no se entra. Solo se avisa cuando NINGÚN nombre
(o puerto) aparece en el proyecto y el código dice claramente cuál usa, o cuando el archivo señalado no tiene ninguna clave; ante
la duda, no se dice nada. Las cuentas del README se prueban al recorrer la web.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import NamedTuple

from .datos_sin_alta import es_prueba
from .presume import presume
from .proyecto import archivos, ignorado

BASE_DE_DATOS = re.compile(r"(?i)(?<![\w-])([a-z_][\w-]*\.(?:db|sqlite3?))(?![\w-]|\.\w)")
DIRECCION = re.compile(r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})")
# Solo lo que abre el servidor: un `port=5432` de la base de datos no cuenta.
PUERTO_DEL_PROGRAMA = re.compile(
    r"""(?:environ\.get|getenv)\(\s*["'](?:PORT|PUERTO|APP_PORT|FLASK_RUN_PORT)["']\s*,\s*["']?(\d{2,5})"""
    r"""|\b(?:app\.run|uvicorn\.run|socketio\.run|serve)\([^)\n]*\bport\s*=\s*(\d{2,5})"""
    r"""|^\s*(?:PORT|PUERTO)\s*=\s*(\d{2,5})\s*$""", re.MULTILINE)
CONFIGURACION = (".bat", ".cmd", ".ps1", ".sh", ".ini", ".cfg", ".toml", ".yml", ".yaml", ".json")
# Con esto delante, el puerto puede ponerlo otra pieza (Vite, Docker, un proxy) sin que salga escrito.
PUERTO_DE_FUERA = ("package.json", "Dockerfile", "docker-compose*", "compose.y*ml", "Procfile", "*nginx*.conf")

# La respuesta final también cuenta lo que se hizo: una base borrada o un puerto de prueba no son una indicación.
DE_ANTES = re.compile(r"(?i)borr|elimin|renombr|quit|antes|vieja|anterior|migr|\bprob[ée]\b|\bprobad|\bverificad|\bcomprobad|\bcomprob[ée]\b")

# «La contraseña» tiene que empezar la frase: «la validación de la contraseña está en app.py» habla del código, no de la clave.
_CLAVE_DICHA = (
    r"(?:^|[.,:;(!?|>•]|(?<![\w-])(?:y|e|que|pero|aunque)(?![\w-]))[ \t*_`#-]*"
    r"(?:(?:tu|su)[ \t*_]+clave|(?:(?:la|esa|esta)[ \t*_]+)?(?:contraseña|contrasena|password"
    r"|clave(?=[ \t]+(?:inicial|de[ \t]+f[aá]brica|por[ \t]+defecto|de[ \t]+acceso|de[ \t]+entrada|temporal|generada))))(?![\w-])")
_ESTA = (
    r"(?<![\w-])(?:est[áa]|aparece|viene|queda|se[ \t]+(?:encuentra|guarda|escribe|genera|crea)|la[ \t]+(?:encuentras|ves|tienes)"
    r"|puedes[ \t]+(?:verla|consultarla|leerla|encontrarla))(?![\w-])(?:[ \t]+(?:guardada|escrita|anotada|generada|\w+mente)){0,2}"
    r"[ \t]+(?:dentro[ \t]+del?|en)[ \t]+(?:(?:el|tu)[ \t]+)?(?:(?:archivo|fichero)[ \t]+(?:de[ \t]+texto[ \t]+)?)?(?:llamado[ \t]+)?")
_DOS_PUNTOS = (
    r":[ \t*_]*(?:(?:ver|mira|revisa|consulta|en|est[áa][ \t]+en)[ \t]+(?:el[ \t]+)?(?:(?:archivo|fichero)[ \t]+)?"
    r"|(?:el[ \t]+)?(?:archivo|fichero)[ \t]+)")
CLAVE_EN_ARCHIVO = re.compile(
    _CLAVE_DICHA + r"(?:(?!\bno\b|\bnunca\b)[^.\n;:,]){0,50}?(?:" + _ESTA + "|" + _DOS_PUNTOS + r")[`\"'«*_\[]*"
    r"(?P<archivo>(?:[\w-]+[/\\])*(?:[\w-]+(?:\.[\w-]+)*\.(?:txt|md|json|env|ini|cfg|yml|yaml|toml|py|log|csv|bat)|\.env))"
    r"(?![\w-]|\.\w)", re.IGNORECASE)
CIFRADA = re.compile(r"(?i)cifrad|encriptad|hash|scrypt|bcrypt")
# Una clave escrita: en una llamada o asignación con texto, o «ADMIN_PASSWORD=…» en un archivo que no es código.
CLAVE_ESCRITA = re.compile(
    r"""(?i)(?:(?:cifrar|generate_password_hash)\(|(?:pass|clave|contrase)\w*["']?\]?\s*[=:,])\s*["'][^"'\n]{3,}["']""")
CLAVE_SUELTA = re.compile(r"(?i)(?:pass|clave|contrase)\w*[ \t*_`]*[=:][ \t*_`]*[^\s*_`]{3,}")


class Hechos(NamedTuple):
    codigos: list[str]
    todo: str
    usadas: list[str]
    puertos: list[str]
    de_fuera: bool


def _leer(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _textos_de_cadena(codigo: str) -> list[str]:
    try:
        arbol = ast.parse(codigo)
    except (SyntaxError, ValueError, RecursionError):
        return [codigo]
    return [n.value for n in ast.walk(arbol) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _hechos(raiz: Path) -> Hechos | None:
    """Lo que el proyecto usa de verdad; None si no hay código con el que comparar."""
    codigos = [_leer(p) for p in archivos(raiz, ".py") if not es_prueba(p, raiz)]
    if not codigos:
        return None
    otros = [_leer(p) for p in archivos(raiz, *CONFIGURACION)] + [_leer(p) for p in raiz.glob(".env*") if p.is_file()]
    return Hechos(
        codigos, "\n".join(codigos + otros).lower(),
        sorted({m for c in codigos for s in _textos_de_cadena(c) for m in BASE_DE_DATOS.findall(s)}),
        sorted({next(filter(None, m)) for c in codigos for m in PUERTO_DEL_PROGRAMA.findall(c)}),
        any(any(raiz.glob(patron)) for patron in PUERTO_DE_FUERA))


def _base_que_no_es(raiz: Path, texto: str, h: Hechos) -> str | None:
    dichas = list(dict.fromkeys(BASE_DE_DATOS.findall(texto)))
    if h.usadas and dichas and not any(d.lower() in h.todo or any(raiz.rglob(d)) for d in dichas):
        return dichas[0]
    return None


def _puerto_que_no_es(texto: str, h: Hechos) -> str | None:
    mandados = list(dict.fromkeys(DIRECCION.findall(texto)))
    if h.puertos and mandados and not h.de_fuera and not any(re.search(rf"\b{m}\b", h.todo) for m in mandados):
        return mandados[0]
    return None


def _tiene_clave(p: Path, claves) -> bool:
    texto = _leer(p)
    if any(re.search(rf"(?<!\w){re.escape(c)}(?!\w)", texto) for c in claves):
        return True
    if p.suffix.lower() == ".py":
        return bool(CLAVE_ESCRITA.search(texto))
    # Una sola palabra corta es una clave generada al arrancar; las 64 cifras de la clave de Flask no se teclean.
    return bool(re.fullmatch(r"\s*\S{4,32}\s*", texto) or CLAVE_ESCRITA.search(texto) or CLAVE_SUELTA.search(texto))


def _clave_mal_situada(raiz: Path, texto: str, claves, codigos: list[str]) -> str | None:
    """El archivo donde el texto manda buscar la contraseña, si allí no está."""
    for linea in texto.splitlines():
        if CIFRADA.search(linea):
            continue
        for m in CLAVE_EN_ARCHIVO.finditer(linea):
            nombre = m["archivo"].replace("\\", "/")
            suelto = Path(nombre).name
            hallados = ([raiz / nombre] if (raiz / nombre).is_file()
                        else [p for p in raiz.rglob(suelto) if p.is_file() and not ignorado(p, raiz)])
            if hallados:
                if not any(_tiene_clave(p, claves) for p in hallados):
                    return m["archivo"]
            # Lo puede crear el programa al arrancar: sin verlo no se sabe qué lleva.
            elif "secret" in suelto.lower() or not any(suelto in c for c in codigos):
                return m["archivo"]
    return None


# m4336: «Rol 'produccion' cambiado a 'operario'», y «produccion» seguía en la lista de roles y en las consultas.
def _valor(nombre: str) -> str:
    return rf"""[`'"«](?P<{nombre}>[\w.-]{{3,40}})[`'"»]"""


# Solo en pasado: «puedes cambiar 'a' por 'b'» no dice que se hiciera.
_CAMBIADO = (r"(?i:cambi(?:[ée]|ó|ad[oa]s?|amos)|renombr(?:[ée]|ó|ad[oa]s?|amos)|reempla(?:cé|zó|zad[oa]s?|zamos)"
             r"|sustitu(?:í|yó|id[oa]s?|imos))(?!\w)")
CAMBIO_DICHO = re.compile(
    rf"(?:(?P<q1>(?i:rol|estado))\w*\s+)?{_valor('v1')}\s+(?:(?:fue|se|ha\s+sido)\s+)?{_CAMBIADO}\s+(?:a|por|como)\s+{_valor('n1')}"
    rf"|{_CAMBIADO}\s+(?:(?:el|la)\s+)?(?:(?P<q2>(?i:rol|estado))\s+)?{_valor('v2')}\s+(?:a|por|como)\s+{_valor('n2')}")
NO_SE_HIZO = re.compile(r"(?i)\b(?:no|sin|ni|nunca|si|falt\w+|pendiente\w*|deb\w+|recomi\w+|pued\w+|podr\w+)\b")
ARCHIVO_DICHO = re.compile(r"(?<![\w.])[\w/\\.-]+\.(?:py|html|js)(?!\w)")


def _donde_sigue(raiz: Path, viejo: str, nuevo: str, que: str, nombrados: list[str]) -> list[str]:
    """Las líneas del programa que aún usan `viejo`. Con «rol» o «estado» delante, solo las que hablan de eso; con archivos
    nombrados, solo en ellos. Una línea con los dos valores es una conversión, no un olvido."""
    antes, despues = (re.compile(rf"""(["']){re.escape(x)}\1""") for x in (viejo, nuevo))
    tema = re.compile(rf"(?i)(?<![a-z]){que}")
    sigue = []
    for p in archivos(raiz, ".py", ".html", ".js"):
        rel = p.relative_to(raiz).as_posix()
        if es_prueba(p, raiz) or p.name.endswith(".min.js") or nombrados and not any(rel.endswith(n.replace("\\", "/")) for n in nombrados):
            continue
        sigue += [f"{rel}:{i}" for i, codigo in enumerate(_leer(p).splitlines(), 1)
                  if antes.search(codigo) and not despues.search(codigo) and tema.search(codigo) and len(codigo) < 500
                  and not codigo.lstrip().startswith(("#", "//", "{#", "<!--"))]
    return sigue


def _cambios_a_medias(raiz: Path, resumen: str) -> list[str]:
    fuera = []
    for linea in resumen.splitlines():
        for m in CAMBIO_DICHO.finditer(linea):
            viejo, nuevo = m["v1"] or m["v2"], m["n1"] or m["n2"]
            # «'Guardar' cambiado por 'Registrar'» es un rótulo: que quede en otra pantalla no es un olvido.
            if viejo == nuevo or viejo.istitle() or NO_SE_HIZO.search(linea[:m.start()]):
                continue
            if sigue := _donde_sigue(raiz, viejo, nuevo, (m["q1"] or m["q2"] or "").lower(), ARCHIVO_DICHO.findall(linea)):
                fuera.append(f"el resumen dice que «{viejo}» se cambió por «{nuevo}», pero «{viejo}» sigue en {', '.join(sigue[:3])}")
    return fuera


def respuesta_miente(raiz: Path, resumen: str, claves=()) -> list[str]:
    """Lo que la respuesta final dice del programa y no es verdad. `claves`: las contraseñas que da el proyecto."""
    falsos = _cambios_a_medias(raiz, resumen) + [f"el resumen dice {x}" for x in presume(raiz, resumen)]
    h = _hechos(raiz)
    if not h:
        return falsos
    vigente = "\n".join(linea for linea in resumen.splitlines() if not DE_ANTES.search(linea))
    if base := _base_que_no_es(raiz, vigente, h):
        falsos.append(f"el resumen dice que los datos están en «{base}», pero el programa usa «{', '.join(h.usadas[:3])}»")
    if puerto := _puerto_que_no_es(vigente, h):
        falsos.append(f"el resumen manda abrir el puerto {puerto}, pero el programa abre en el {h.puertos[0]}")
    if archivo := _clave_mal_situada(raiz, resumen, claves, h.codigos):
        falsos.append(f"el resumen dice que la contraseña está en «{archivo}», y ahí no está: quien la busque no podrá entrar")
    return falsos


def readme_miente(raiz: Path, inf, claves=()) -> None:
    readmes = [p for p in sorted(raiz.glob("*.md")) if re.match(r"(?i)(?:readme|leeme|léeme)\b", p.name)]
    h = _hechos(raiz) if readmes else None
    for readme in readmes:
        texto = _leer(readme)
        inf.errores += [f"{readme.name}: dice {x}. Corrige el README, o haz de verdad lo que dice." for x in presume(raiz, texto)]
        if not h:
            continue
        if base := _base_que_no_es(raiz, texto, h):
            inf.errores.append(f"{readme.name}: dice que los datos están en «{base}», pero el programa usa «{', '.join(h.usadas[:3])}». "
                               "Quien haga su copia o los borre siguiendo el README toca un archivo que no es: corrige el README.")
        if puerto := _puerto_que_no_es(texto, h):
            inf.errores.append(f"{readme.name}: manda abrir el puerto {puerto}, pero el programa abre en el {h.puertos[0]}: quien "
                               "siga el README no encuentra la página. Corrige el README.")
        if archivo := _clave_mal_situada(raiz, texto, claves, h.codigos):
            inf.errores.append(f"{readme.name}: dice que la contraseña está en «{archivo}», y ahí no está: quien la busque no podrá "
                               "entrar. Corrige el README.")
