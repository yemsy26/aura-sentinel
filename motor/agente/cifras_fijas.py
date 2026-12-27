"""Cifras de pantalla que no cambian nunca: la ruta le da a su página un 0 o una lista vacía escritos a mano («Cobros de hoy» siempre
en 0 y «Stock bajo» que no sale jamás, m4336). Nada falla: la pantalla sale, y dice que no hay nada aunque lo haya."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import relativa

PINTAN = {"render_template", "render", "TemplateResponse"}
PAGINA = (".html", ".htm", ".jinja", ".jinja2", ".j2")
# Lo que es normal dejar vacío o en cero al abrir una pantalla
NEUTRO = re.compile(r"error(?:es)?|avisos?|mensajes?|msg|exito|form(?:ulario)?|datos|valores|filtros?|q|busqueda|pagina|page|offset|paso"
                    r"|editando|seleccionad[oa]s?", re.IGNORECASE)
OCULTO = re.compile(r"<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->|\{#.*?#\}", re.DOTALL | re.IGNORECASE)
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
TRAE = re.compile(r"\{%-?\s*(?:include|extends)\s+[\"']([^\"']+)")


def _fijo(n: ast.AST) -> str:
    """«0» o «vacío» si el valor está escrito a mano y no depende de nada; «» si no."""
    if isinstance(n, ast.Constant):
        return "0" if type(n.value) in (int, float) and n.value == 0 else ""
    if isinstance(n, (ast.List, ast.Tuple)):
        return "" if n.elts else "vacío"
    if isinstance(n, ast.Dict):
        return "" if n.keys else "vacío"
    if isinstance(n, ast.Call) and not n.keywords and len(n.args) <= 1:
        quien = getattr(n.func, "id", "")
        if quien in ("list", "dict") and not n.args:
            return "vacío"
        if quien in ("int", "float", "Decimal"):
            return "0" if not n.args or isinstance(n.args[0], ast.Constant) and str(n.args[0].value) in ("0", "0.0", "0.00") else ""
    return ""


def _pintado(n: ast.AST) -> tuple[str, dict[str, ast.AST], bool] | None:
    """(página, lo que se le da, si se sabe todo lo que se le da) de una llamada que pinta una página."""
    if not isinstance(n, ast.Call) or getattr(n.func, "id", getattr(n.func, "attr", "")) not in PINTAN:
        return None
    pagina = next((a.value for a in n.args[:2] if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.endswith(PAGINA)), "")
    if not pagina:
        return None
    datos, todo = {}, True
    sueltos = [a for a in n.args if not isinstance(a, ast.Constant) and not (isinstance(a, ast.Name) and a.id == "request")]
    for d in sueltos + [k.value for k in n.keywords if k.arg in (None, "context")]:
        if isinstance(d, ast.Dict) and all(isinstance(k, ast.Constant) for k in d.keys):
            datos.update({str(k.value): v for k, v in zip(d.keys, d.values)})
        else:
            todo = False
    datos.update({k.arg: k.value for k in n.keywords if k.arg not in (None, "context")})
    return pagina, datos, todo


def _a_mano(funcion: ast.AST) -> dict[str, tuple[str, int]]:
    """Las variables que se escriben a mano una vez y no se usan para nada más que dárselas a la pantalla."""
    puestas: dict[str, tuple[str, int]] = {}
    for n in ast.walk(funcion):
        if isinstance(n, ast.Assign):
            pares = [(t, n.value) for t in n.targets]
        elif isinstance(n, ast.AnnAssign) and n.value:
            pares = [(n.target, n.value)]
        else:
            continue
        for destino, valor in pares:
            varios = isinstance(destino, ast.Tuple) and isinstance(valor, ast.Tuple) and len(destino.elts) == len(valor.elts)
            for t, v in zip(destino.elts, valor.elts) if varios else [(destino, valor)]:
                if isinstance(t, ast.Name) and (clase := _fijo(v)):
                    puestas[t.id] = (clase, n.lineno)
    dadas = {id(v) for n in ast.walk(funcion) if (p := _pintado(n)) for v in p[1].values()}
    otros = [n.id for n in ast.walk(funcion) if isinstance(n, ast.Name) and id(n) not in dadas]
    return {nombre: v for nombre, v in puestas.items() if otros.count(nombre) == 1}


def _se_ve(nombre: str, clase: str, texto: str, pantallas: str) -> bool:
    """¿La página enseña ese valor (la cifra, o un apartado que depende de él)? En un atributo o en un script no cuenta."""
    if re.search(rf"\{{%-?\s*(?:set|for)\s+[\w, ]*\b{nombre}\b[\w, ]*(?:=|\bin\b)", texto):
        return False  # la página lo cambia por su cuenta
    visible = OCULTO.sub(lambda m: " " * len(m.group()), texto)
    html = JINJA.sub(lambda m: " " * len(m.group()), visible)
    for m in JINJA.finditer(visible):
        antes = html[:m.start()]
        if antes.rfind("<") > antes.rfind(">"):
            continue  # dentro de una etiqueta: el valor por defecto de una casilla, una clase…
        dentro = m.group()[2:-2].strip("-").strip()
        if m.group().startswith("{%"):
            if re.fullmatch(rf"(?:el)?if\s+(?:not\s+)?{nombre}(?:\s*\|\s*length)?(?:\s*(?:>|!=)\s*0)?", dentro):
                return True
            if clase == "vacío" and re.fullmatch(rf"for\s+[\w, ]+\s+in\s+{nombre}", dentro) and antes.rfind("<form") <= antes.rfind("</form"):
                return True
            continue
        expresion = re.sub(r"'[^']*'|\"[^\"]*\"", "''", dentro)
        if re.search(r"[-+*/~]", expresion) or not re.search(rf"(?<![\w.]){nombre}(?![\w.\[(])(?!\s*=[^=])", expresion):
            continue
        if clase == "vacío" and not re.search(rf"\b{nombre}\s*\|\s*(?:length|count|sum)\b|\blen\(\s*{nombre}\b", expresion):
            continue
        ident = re.search(r"""\bid\s*=\s*["']([\w-]+)["']""", antes[antes.rfind("<"):])
        if ident and re.search(rf"""getElementById\(\s*["']{ident.group(1)}["']|#{ident.group(1)}(?![\w-])""", pantallas):
            continue  # la va cambiando el JavaScript
        return True
    return False


def cifras_fijas(raiz: Path, arboles: dict[Path, ast.AST], pantallas: dict[Path, str], inf) -> None:
    usos: dict[str, dict[str, list]] = {}  # página → dato → lo que le da cada ruta (None: un valor de verdad)
    opacas: set[str] = set()
    for p, arbol in arboles.items():
        dueno = {id(n): (f, n) for f in ast.walk(arbol) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in ast.walk(f)
                 if _pintado(n)}
        for funcion, llamada in dueno.values():
            pagina, datos, todo = _pintado(llamada)
            if not todo:
                opacas.add(pagina)
            a_mano = _a_mano(funcion)
            for nombre, v in datos.items():
                if clase := _fijo(v):
                    fijo = (clase, p, v.lineno)
                elif isinstance(v, ast.Name) and v.id in a_mano:
                    fijo = (a_mano[v.id][0], p, a_mano[v.id][1])
                else:
                    fijo = None
                usos.setdefault(pagina, {}).setdefault(nombre, []).append(fijo)
    partes = []
    junto = "\n".join(pantallas.values())
    for pagina, datos in usos.items():
        if pagina in opacas:
            continue
        textos = [t for q, t in pantallas.items() if q.as_posix().endswith("/" + pagina)]
        if len(textos) != 1:
            continue
        for otra in TRAE.findall(textos[0]):
            textos += [t for q, t in pantallas.items() if q.as_posix().endswith("/" + otra)]
        texto = "\n".join(textos)
        for nombre, dados in datos.items():
            if all(dados) and nombre.isidentifier() and not NEUTRO.fullmatch(nombre) and _se_ve(nombre, dados[0][0], texto, junto):
                clase, p, linea = dados[0]
                partes.append(f"{pagina}: «{nombre}» siempre {clase} ({relativa(p, raiz)}:{linea})")
    if partes:
        inf.errores.append("La pantalla enseña valores puestos a mano, que no cambian nunca aunque haya datos guardados: " + "; ".join(partes[:8])
                           + ". La cifra sale siempre en 0 o el apartado de la lista no aparece jamás, así que quien lo mira cree que no hay nada. "
                           "Calcula cada uno de lo que está guardado; si todavía no se puede, quítalo de la pantalla")
