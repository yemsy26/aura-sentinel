"""La base de datos cargada dos veces: `python app.py` es `__main__`, y un modelos.py con `from app import db` la carga otra vez.

Hay entonces dos `app` y dos `db`: las rutas usan una y los modelos la otra, y todo falla con «The current Flask app is not
registered with this 'SQLAlchemy' instance». El mensaje no dice la causa: Aura se atascó en una panadería entera probando
con init_app y cambiando imports de sitio (m4317)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .proyecto import archivos, relativa

SIN_REGISTRAR = re.compile(r"not registered with this ['\"]SQLAlchemy['\"] instance")


def _creadas(arbol: ast.Module) -> dict[str, int]:
    """{nombre: línea} de los `x = SQLAlchemy(…)` del módulo."""
    return {t.id: n.lineno for n in arbol.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
            and ast.unparse(n.value.func).rsplit(".", 1)[-1] == "SQLAlchemy" for t in n.targets if isinstance(t, ast.Name)}


def _se_arranca(arbol: ast.Module) -> bool:
    """¿Se ejecuta con `python archivo.py`? (if __name__ == "__main__" con un .run(…) dentro)"""
    return any(isinstance(n, ast.If) and "__name__" in ast.unparse(n.test) and ".run(" in ast.unparse(n) for n in arbol.body)


def _importados(arbol: ast.Module, modulo: str) -> dict[str, int]:
    """{nombre: línea} de lo que se trae con `from modulo import …` en cualquier parte."""
    return {a.name: n.lineno for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom) and n.module == modulo and not n.level
            for a in n.names}


def _modulo(q: Path, carpeta: Path) -> str:
    partes = q.relative_to(carpeta).with_suffix("").parts
    return ".".join(partes[:-1] if partes[-1] == "__init__" else partes)


def _alcanzados(p: Path, arboles: dict[Path, ast.Module]) -> set[Path]:
    """Los archivos del proyecto que se cargan al arrancar p, directa o indirectamente."""
    modulos = {_modulo(q, p.parent): q for q in arboles if p.parent in q.parents}
    vistos, pila = {p}, [p]
    while pila:
        q = pila.pop()
        paquete = _modulo(q, p.parent).split(".")[:None if q.name == "__init__.py" else -1]
        for n in ast.walk(arboles[q]):
            if isinstance(n, ast.Import):
                nombres = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                de = [*paquete[:len(paquete) - n.level + 1], *filter(None, [n.module])] if n.level else [n.module or ""]
                nombres = [".".join(de), *(".".join([*de, a.name]) for a in n.names)]
            else:
                continue
            for x in nombres:
                trozos = x.split(".")  # cargar a.b.c carga también a y a.b
                for i in range(len(trozos)):
                    if (r := modulos.get(".".join(trozos[:i + 1]))) and r not in vistos:
                        vistos.add(r)
                        pila.append(r)
    return vistos - {p}


def _otro_arranque(p: Path, raiz: Path) -> bool:
    """Los .bat arrancan el programa de otra forma (flask run, waitress…): entonces se carga una sola vez."""
    textos = [b.read_text(encoding="utf-8", errors="replace") for b in archivos(raiz, ".bat", ".cmd")]
    return bool(textos) and not any(p.name in t for t in textos)


def cargadas_dos_veces(raiz: Path, arboles: dict[Path, ast.Module]) -> list[str]:
    res = []
    for p, arbol in arboles.items():
        creadas = _creadas(arbol)
        if not creadas or not _se_arranca(arbol) or re.search(r"sys\.modules|runpy", ast.unparse(arbol)):
            continue
        if _importados(arbol, p.stem) or _otro_arranque(p, raiz):  # se importa a sí mismo para arrancar la copia buena
            continue
        for q in sorted(_alcanzados(p, arboles)):
            traidos = _importados(arboles[q], p.stem)
            if nombre := next((n for n in creadas if n in traidos), None):
                yo, el = relativa(p, raiz), relativa(q, raiz)
                res.append(f"{yo} se carga DOS veces: al arrancar con «python {p.name}» es __main__, y {el}:{traidos[nombre]} hace "
                           f"`from {p.stem} import {nombre}`, que lo carga de nuevo con otra `{nombre}`. Las rutas usan una y los "
                           f"modelos la otra: «The current Flask app is not registered with this 'SQLAlchemy' instance». Crea "
                           f"`{nombre} = SQLAlchemy()` (y el login_manager, si lo hay) en un extensiones.py que no importe nada "
                           f"tuyo, impórtalo de ahí en {yo} y en {el}, y en {yo} llama a `{nombre}.init_app(app)`.")
                break
    return res


def doble_carga(raiz: Path, arboles: dict[Path, ast.Module], inf) -> None:
    inf.errores += cargadas_dos_veces(raiz, arboles)


def pista_de_salida(raiz: Path, salida: str) -> str:
    """La causa, al lado del error que no la dice. '' si la salida no trae ese error o no se sabe por qué es."""
    if not SIN_REGISTRAR.search(salida):
        return ""
    arboles = {}
    for p in archivos(raiz, ".py"):
        try:
            arboles[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            continue
    if causas := cargadas_dos_veces(raiz, arboles):
        return "\n[CAUSA] " + causas[0]
    creadas = [f"{relativa(p, raiz)}:{n}" for p, a in arboles.items() for n in _creadas(a).values()]
    if len(creadas) > 1:
        return (f"\n[CAUSA] hay {len(creadas)} bases distintas ({', '.join(creadas[:4])}): deja UN solo SQLAlchemy() y que todos "
                "los archivos lo importen de ahí.")
    if creadas and not any(re.search(r"\.init_app\(|SQLAlchemy\(\s*\w", ast.unparse(a)) for a in arboles.values()):
        return f"\n[CAUSA] la base de {creadas[0]} no está unida a la app: falta llamar a init_app(app) al crear la app."
    return ""
