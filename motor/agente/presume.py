"""Lo que la respuesta final o el README presumen y el código no tiene: protecciones, librerías y pantallas que no existen.

m4342: la respuesta final de un sistema de gimnasio decía «Protección CSRF con Flask-WTF», «Secret key desde variable de entorno»
y «Cambiar la contraseña del admin desde la interfaz». No había nada de las tres cosas, y ni el motor ni el revisor lo vieron.
Solo se avisa de lo que se presenta como hecho y cuando en todo el proyecto no hay ni rastro; ante la duda, no se dice nada.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from .datos_sin_alta import es_prueba
from .proyecto import archivos

CODIGO = (".py", ".pyw", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".html", ".php", ".rb", ".cs",
          ".cshtml", ".java", ".kt", ".go", ".rs")
MANIFIESTOS = ("requirements*.txt", "pyproject.toml", "Pipfile", "package.json", "Gemfile", "composer.json", "Cargo.toml")

_NIEGA = (r"no|sin|ni|nunca|si|falt\w+|pendiente\w*|podr\w+|consider\w+|suger\w+|sugier\w+|opcional\w*|futur\w+|riesgo\w*"
          r"|vulnerab\w+|quit[éó]|elimin[éó]|pued\w*\b(?!\s+cambiar)")  # «puedes cambiar la contraseña» sí lo da por hecho
NIEGA = re.compile(rf"(?i)\b(?:{_NIEGA})\b")
NO_ES_UN_HECHO = re.compile(rf"(?i)\b(?:{_NIEGA}|deb\w+|recomi\w+)\b")
APARTADO = re.compile(r"^\s*(?:#{1,6}\s+(.+)|\*\*(.+?):?\*\*:?|([^-*•\d\s|`][^|:]{0,60}):)\s*$")
APARTADO_DE_DESEOS = re.compile(r"(?i)futur|mejora|pendient|recomend|producci|pr[oó]xim|por hacer|falta|limitaci|riesgo|no incluy")

CSRF = re.compile(r"(?i)(?<![a-z])(?:csrf|xsrf)")
PUESTA = re.compile(r"(?i)protec|proteg|token|incluy|implement|añad|agreg|activ|habilit|mediante|\bcon\b|✓|✅")
CSRF_EN_CODIGO = re.compile(r"(?i)csrf|xsrf|csurf|forgery|samesite|streamlit")

DE_ENTORNO = re.compile(r"(?i)variables?\s+de\s+entorno|environment\s+variables?")
SECRETO = re.compile(r"(?i)secret|clave|contrase|password|token|api[ _-]?key|credencial")
LEE_ENTORNO = re.compile(r"\benviron\b|getenv|Getenv|LookupEnv|dotenv|process\.env|import\.meta\.env|env::var"
                         r"|GetEnvironmentVariable|\$_ENV|\$_SERVER|\bENV\[|\bBaseSettings\b|\bdecouple\b")

LIBRERIAS = {  # cómo se nombra en el texto: lo que delata que está en el proyecto
    r"Flask-WTF": r"flask[-_]wtf|flaskform|csrfprotect",
    r"Flask-Login": r"flask[-_]login",
    r"Flask-Migrate": r"flask[-_]migrate",
    r"Flask-Bcrypt": r"flask[-_]bcrypt",
    r"Flask-Limiter": r"flask[-_]limiter",
    r"Flask-Talisman": r"talisman",
    r"(?<![\w-])bcrypt": r"bcrypt",
    r"(?<![\w-])argon2": r"argon2",
}

CAMBIA_CLAVE = re.compile(r"(?i)\bcambi(?:a|ar|e|es|en|o)\s+(?:(?:la|las|tu|tus|su|sus|esta|estas|esa|esas|de)\s+)?"
                          r"(?:contraseñas?|claves?)\b(?!\s+(?:secreta|de\s+firma|de\s+sesi|de\s+cifr|api))")
A_MANO = re.compile(r"(?i)c[oó]digo|\.(?:py|env|json|js|ini)\b|archivo|variable|base de datos|consola|terminal|script|comando")
HAY_CAMBIO = re.compile(
    r"""(?i)(?:name|id)=["'](?:new_password|current_password|nueva_(?:contrase\w+|clave|password)"""
    r"""|(?:contrase\w+|clave|password)_(?:nueva|actual))"""
    r"""|route\([^)\n]*(?:password|contrase|clave|perfil|profile|cuenta|editar[_/-]?usuario|usuarios?/[^"']*edit)"""
    r"""|def\s+(?:cambiar|editar|change|edit|reset|restablecer)_(?:la_)?(?:password|contrase\w*|clave|usuario|user|perfil)"""
    r"""|["'][^"'\n]{0,8}cambiar (?:la |mi )?(?:contraseña|clave)[^"'\n]{0,8}["']|>\s*cambiar (?:la |mi )?(?:contraseña|clave)\s*<"""
    r"""|contrib\.admin|PasswordChange""")


def _leer(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _fuera_de_deseos(texto: str) -> Iterator[str]:
    """Las líneas del texto, sin los apartados de mejoras, riesgos o pendientes."""
    deseos = False
    for linea in texto.splitlines():
        if m := APARTADO.match(linea):
            deseos = bool(APARTADO_DE_DESEOS.search(m[1] or m[2] or m[3]))
        elif not deseos:
            yield linea


def presume(raiz: Path, texto: str) -> list[str]:
    """Lo que `texto` da por puesto y no está. Cada frase sigue a «dice …»."""
    dichas = list(_fuera_de_deseos(texto))
    lineas = [x for x in dichas if not NO_ES_UN_HECHO.search(x)]
    codigo = "\n".join(_leer(p) for p in archivos(raiz, *CODIGO) if not es_prueba(p, raiz)
                       and not p.name.endswith(".min.js") and "vendor" not in p.relative_to(raiz).parts)
    if not dichas or not codigo:
        return []
    todo = codigo + "\n".join(_leer(p) for patron in MANIFIESTOS for sitio in ("", "*/") for p in raiz.glob(sitio + patron))
    fuera = []
    if any(CSRF.search(x) and PUESTA.search(x) for x in lineas) and not CSRF_EN_CODIGO.search(todo):
        fuera.append("que hay protección CSRF, y en el código no hay ningún token ni librería que la ponga")
    if any(DE_ENTORNO.search(x) and SECRETO.search(x) for x in lineas) and not LEE_ENTORNO.search(codigo):
        fuera.append("que la clave sale de una variable de entorno, y el programa no lee ninguna")
    for nombre, rastro in LIBRERIAS.items():
        dicho = next((m for x in lineas if (m := re.search("(?i)" + nombre, x))), None)
        if dicho and not re.search("(?i)" + rastro, todo):
            fuera.append(f"que usa «{dicho[0]}», que el proyecto ni importa ni pide en sus requisitos")
    if (any(CAMBIA_CLAVE.search(x) and not A_MANO.search(x) and not NIEGA.search(x) for x in dichas)
            and not HAY_CAMBIO.search(codigo)):
        fuera.append("que la contraseña se puede cambiar, y el programa no tiene dónde cambiarla")
    return fuera
