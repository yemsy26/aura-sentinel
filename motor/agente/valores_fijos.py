"""Un botón que manda siempre un valor que el propio programa rechaza: `estado=confirmado` cuando la ruta solo admite otros seis."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import relativa
from .sin_pantalla import Ruta, direccion_de, rutas_de

FORMULARIO = re.compile(r"<form\b([^>]*(?:\{\{.*?\}\}[^>]*)*)>(.*?)</form>", re.IGNORECASE | re.DOTALL)
CONTROL = re.compile(r"<(input|button)\b((?:\{\{.*?\}\}|\{%.*?%\}|\"[^\"]*\"|'[^']*'|[^>])*)>", re.IGNORECASE | re.DOTALL)
LISTA = re.compile(r"<select\b([^>]*)>(.*?)</select>", re.IGNORECASE | re.DOTALL)
OPCION = re.compile(r"<option\b([^>]*)>", re.IGNORECASE)
FUNCION_JS = re.compile(r"(?:function\s+(\w+)\s*|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:function\s*)?)\(([^()]*)\)\s*(?:=>\s*)?\{")
TEXTO_JS = r"""(["'])([^"'${}]+)\1"""
LIMPIA = {"strip": str.strip, "lower": str.lower, "upper": str.upper, "title": str.title, "capitalize": str.capitalize}


def _atributo(etiqueta: str, nombre: str) -> str | None:
    m = re.search(rf"""(?<![\w-]){nombre}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", etiqueta, re.IGNORECASE)
    return next((g for g in m.groups() if g is not None), "") if m else None


def _textos(n: ast.AST | None, constantes: dict[str, set[str] | None]) -> set[str] | None:
    """Los textos de una lista escrita a mano, o None si no se sabe cuáles son."""
    if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("set", "list", "tuple", "frozenset") and len(n.args) == 1:
        n = n.args[0]
    if isinstance(n, ast.Dict):
        partes = n.keys
    elif isinstance(n, (ast.Tuple, ast.List, ast.Set)):
        partes = n.elts
    else:
        nombre = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else ""
        return constantes.get(nombre)
    if partes and all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in partes):
        return {x.value for x in partes}
    return None


def _constantes(nodos, previas: dict | None = None) -> dict[str, set[str] | None]:
    res = dict(previas or {})
    vistas: set[str] = set()
    for n in nodos:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            nombre, valor = n.targets[0].id, _textos(n.value, {})
            res[nombre] = None if nombre in vistas and res.get(nombre) != valor else valor
            vistas.add(nombre)
    return res


def _campo(n: ast.AST) -> tuple[str, list[str]] | None:
    """(campo, arreglos) de `request.form.get("estado", "").strip().lower()`, `data["estado"]`…"""
    arreglos: list[str] = []
    while isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in LIMPIA and not n.args:
        arreglos.insert(0, n.func.attr)
        n = n.func.value
    if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) and n.values:
        dentro = _campo(n.values[0])
        return (dentro[0], dentro[1] + arreglos) if dentro else None
    clave = None
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args:
        clave, dueno = n.args[0], n.func.value
    elif isinstance(n, ast.Subscript):
        clave, dueno = n.slice, n.value
    if not (isinstance(clave, ast.Constant) and isinstance(clave.value, str)):
        return None
    return (clave.value, arreglos) if re.search(r"request\.|^(?:data|datos|body|payload|form|cuerpo|json_data|d)$", ast.unparse(dueno)) else None


def _admitidos(f: ast.AST, constantes: dict) -> dict[str, tuple[set[str], list[str]]]:
    """{campo: (valores que la ruta admite, arreglos que le hace antes)} de cada `if estado not in (…)` que rechaza."""
    constantes = _constantes(ast.walk(f), constantes)
    variables: dict[str, list] = {}
    for n in ast.walk(f):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        variables.setdefault(x.id, []).append(_campo(n.value) if x is t else None)
    def campo(n: ast.AST) -> tuple[str, list[str]] | None:
        if isinstance(n, ast.Name):
            return variables[n.id][0] if len(variables.get(n.id, [])) == 1 else None
        return _campo(n)
    res, de_mas = {}, {}
    for n in ast.walk(f):
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.Eq, ast.In)) and (c := campo(n.left)):
            otro = n.comparators[0]
            valores = {otro.value} if isinstance(otro, ast.Constant) and isinstance(otro.value, str) else _textos(otro, constantes)
            de_mas.setdefault(c[0], set()).update(valores or ())
        if not isinstance(n, ast.If):
            continue
        partes = n.test.values if isinstance(n.test, ast.BoolOp) else [n.test]
        for x in partes:
            if isinstance(x, ast.Compare) and len(x.ops) == 1 and isinstance(x.ops[0], ast.NotIn) and (c := campo(x.left)):
                if any(isinstance(y, ast.Assign) for s in n.body for y in ast.walk(s)):
                    continue  # lo cambia por otro: no lo rechaza
                if valores := _textos(x.comparators[0], constantes):
                    res[c[0]] = (valores, c[1])
    return {k: (v | de_mas.get(k, set()), a) for k, (v, a) in res.items()}


def _cuerpo_js(texto: str, desde: int) -> str:
    nivel = 1
    for i in range(desde, min(len(texto), desde + 6000)):
        nivel += {"{": 1, "}": -1}.get(texto[i], 0)
        if not nivel:
            return texto[desde:i]
    return ""


def _enviados(texto: str, r: Ruta, campo: str, plantilla: str) -> list[tuple[int, str]]:
    """[(posición, valor)] de los valores fijos que esta pantalla manda en ese campo a esa ruta."""
    res = []
    direccion, nombre = direccion_de(r.regla, True), rf"""url_for\(\s*["'](?:{re.escape(r.nombre)}|\.{re.escape(r.funcion.name)})["']"""
    for m in FORMULARIO.finditer(texto):
        accion = _atributo(m.group(1), "action") if "{{" not in m.group(1) else m.group(1)
        if not (re.search(nombre, accion) or direccion.search(accion) if accion else
                re.search(rf"""render_template\(\s*["'][^"']*{re.escape(plantilla)}["']""", ast.unparse(r.funcion))):
            continue
        for c in CONTROL.finditer(m.group(2)):
            if _atributo(c.group(2), "name") == campo and (c.group(1).lower() == "button" or (_atributo(c.group(2), "type") or "").lower() in
                                                          ("hidden", "radio", "submit")):
                res.append((m.start(2) + c.start(), _atributo(c.group(2), "value") or ""))
        for c in LISTA.finditer(m.group(2)):
            if _atributo(c.group(1), "name") == campo:
                res += [(m.start(2) + c.start(2) + o.start(), _atributo(o.group(1), "value") or "") for o in OPCION.finditer(c.group(2))]
    clave = rf"""(?<![\w$.])["']?{re.escape(campo)}["']?"""
    for m in FUNCION_JS.finditer(texto):
        cuerpo = _cuerpo_js(texto, m.end())
        if not (re.search(nombre, cuerpo) or direccion.search(cuerpo)) or len(re.findall(r"\bfetch\(|\baxios\b|\$\.(?:post|ajax)\(", cuerpo)) != 1:
            continue
        res += [(m.end() + v.start(), v.group(2)) for v in re.finditer(clave + r"\s*:\s*" + TEXTO_JS + r"\s*[,}\n]", cuerpo)]
        parametros = [p.split("=")[0].strip() for p in m.group(3).split(",")]
        for i, p in enumerate(parametros):
            if not (p and (re.search(clave + rf"\s*:\s*{re.escape(p)}\s*[,}}\n]", cuerpo) or p == campo and re.search(rf"[{{,]\s*{re.escape(p)}\s*[,}}]", cuerpo))):
                continue
            if re.search(rf"(?<![\w.$]){re.escape(p)}\s*=(?!=)", cuerpo):
                continue  # lo cambia antes de mandarlo
            for c in re.finditer(rf"(?<![\w.$]){re.escape(m.group(1) or m.group(2))}\(((?:\{{\{{.*?\}}\}}|[^()])*)\)", texto):
                args = re.split(r",(?![^{]*\}\})", c.group(1))
                if c.start() != m.start(1) and len(args) > i and (v := re.fullmatch(TEXTO_JS, args[i].strip().replace("\\'", "'").replace("&#39;", "'"))):
                    res.append((c.start(), v.group(2)))
    return res


def valores_fijos(raiz: Path, arboles: dict[Path, ast.AST], plantillas: dict[Path, str], inf) -> None:
    constantes: dict[str, set[str] | None] = {}
    for a in arboles.values():
        for k, v in _constantes(a.body).items():
            constantes[k] = v if constantes.get(k, v) == v else None
    malos: dict[tuple[str, int], str] = {}
    for r in rutas_de(arboles):
        for campo, (valores, arreglos) in _admitidos(r.funcion, constantes).items():
            for p, texto in plantillas.items():
                for donde, valor in _enviados(texto, r, campo, p.name):
                    for a in arreglos:
                        valor = LIMPIA[a](valor)
                    if valor and valor not in valores and not re.search(r"[{}$<>%]", valor):
                        linea = texto.count("\n", 0, donde) + 1
                        malos.setdefault((relativa(p, raiz), linea), f"{relativa(p, raiz)}:{linea} manda «{campo}» = «{valor}» a {r.regla}, que solo admite "
                                         f"{', '.join(sorted(valores)[:8])} ({relativa(r.donde, raiz)}:{r.funcion.lineno})")
    if malos:
        inf.errores.append("Botones que no funcionan nunca: " + "; ".join(list(malos.values())[:5]) + ". El programa rechaza ese valor, así que "
                           "quien lo pulse verá siempre un error. Pon en la pantalla y en la ruta los MISMOS valores (mejor una sola lista, que la "
                           "pantalla recorra) y pulsa el botón para comprobar que el cambio se guarda")
