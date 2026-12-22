"""Volver a abrir el programa no puede meter filas repetidas.

Una panadería sembraba sus productos en cada arranque con INSERT OR IGNORE; su base, creada antes, no tenía UNIQUE en «nombre»,
así que cada vez que se abría salían 5 productos más (m4325). En una base nueva no pasa: se prueba sobre una copia CON los
datos, se arranca dos veces y se mira lo que añade el segundo arranque. Solo cuentan filas iguales a otras que ya estaban: los
registros (accesos, movimientos, sesiones) crecen a propósito.
"""
from __future__ import annotations

import ast
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections import Counter
from contextlib import closing
from pathlib import Path

from . import procesos
from .filas_base import BASES, abrir, contar_filas, es_base
from .proteccion import entorno_protegido
from .proyecto import archivos, no_copiar, relativa
from .recorrido_web import ARRANQUE, puerto_libre

REGISTRO = re.compile(r"(?i)(?:^|_)(?:logs?|logging|audit\w*|bitacora|historial\w*|history|registros?|eventos?|events?|sesion(?:es)?|"
                      r"sessions?|tokens?|accesos?|access|visitas?|visits?|actividad\w*|activity|arranques?|startups?|backups?|"
                      r"respaldos?|copias?|notificacion(?:es)?|notifications?|mensajes?|messages?|alertas?|alerts?|movimientos?|"
                      r"movements?|reportes?|reports?|cierres?|jobs?|migracion(?:es)?|migrations?|version(?:es)?|cache|te?mp|cola|"
                      r"queue|metricas?|metrics?|estadisticas?|stats?|intentos?|attempts?|runs?|ejecucion(?:es)?|latidos?|heartbeats?|snapshots?|"
                      r"carritos?|carts?|cestas?|baskets?|inicios|aperturas|sync\w*|sincronizacion(?:es)?)(?=$|_)|(?<!cata)logs?$")
FECHA = re.compile(r"(?i)fecha|hora|date|time|momento|cread|created|updated|actualizad|_at$|^ts$")


def _claves(p: Path, tabla: str) -> tuple[Counter, str] | None:
    """(cómo es cada fila, columna por la que se reconoce). Por el nombre si lo tiene; si no, todo menos la clave, y solo si la
    tabla no lleva fecha (una con fecha puede ser un registro). None si no hay por qué reconocerlas."""
    if (con := abrir(p)) is None:
        return None
    t = tabla.replace('"', '""')
    with closing(con):
        try:
            cols = con.execute(f'PRAGMA table_info("{t}")').fetchall()  # (n, nombre, tipo, obligatorio, defecto, es_clave)
            de_cuentas = tabla.lower() in ("usuarios", "users", "usuario", "user")
            es = "|".join(map(re.escape, {tabla.lower(), tabla.lower().removesuffix("s"), tabla.lower().removesuffix("es")}))
            patron = rf"(?:nombre|name|titulo|title)(?:_(?:completo|comercial|{es}))?|full_name|razon_social|(?:{es})_(?:nombre|name)"
            if de_cuentas:
                patron += "|usuario|username|email|correo"
            elif re.match(r"(?i)(?:cliente|customer|empleado|employee|proveedor|persona|socio|paciente|alumno)", tabla):
                patron += "|email|correo|dni|nif"
            nombre = next((c[1] for c in cols if re.fullmatch("(?i)" + patron, c[1])), "")
            solas = [c for c in cols if not (c[5] and "INT" in c[2].upper()) and c[1].lower() != "id"]
            if not nombre and (not solas or any(FECHA.search(c[1]) for c in solas)):
                return None
            pedir = ", ".join('"{}"'.format(n.replace('"', '""')) for n in ([nombre] if nombre else [c[1] for c in solas]))
            return Counter(con.execute(f'SELECT {pedir} FROM "{t}"').fetchall()), nombre
        except sqlite3.Error:
            return None


def _sin_unico(p: Path, tabla: str, columna: str) -> bool:
    if (con := abrir(p)) is None:
        return False
    with closing(con):
        try:
            unicos = [r[1] for r in con.execute('PRAGMA index_list("{}")'.format(tabla.replace('"', '""'))) if r[2]]
            return not any(columna == c[2] for i in unicos for c in con.execute('PRAGMA index_info("{}")'.format(i.replace('"', '""'))))
        except sqlite3.Error:
            return False


def _donde(raiz: Path, tabla: str) -> tuple[str, bool]:
    """(dónde se insertan filas en la tabla fuera de las rutas web, si alguna usa INSERT OR IGNORE)."""
    inserta = re.compile(rf"(?is)\binsert(\s+or\s+\w+)?\s+into\s+[\"'`\[]?{re.escape(tabla)}\b")
    arboles = {}
    for p in archivos(raiz, ".py"):
        if not p.name.startswith("test"):
            try:
                arboles[p] = ast.parse(p.read_text(encoding="utf-8-sig", errors="replace"))
            except (SyntaxError, ValueError):
                pass
    modelos = set()
    for a in arboles.values():
        for k in (n for n in ast.walk(a) if isinstance(n, ast.ClassDef) and n.bases):
            dice = next((n.value.value for n in k.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                         and any(getattr(t, "id", "") == "__tablename__" for t in n.targets)), None)
            suyo = re.sub(r"(?<!^)(?=[A-Z])", "_", k.name).lower()
            if dice == tabla or dice is None and tabla in (suyo, k.name.lower()):
                modelos.add(k.name)
    sitios, ignora = [], False
    for p, a in arboles.items():
        pila = [(a, "")]
        while pila:
            n, dentro = pila.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(isinstance(d, ast.Call) and getattr(d.func, "attr", "") in ("route", "get", "post", "put", "patch", "delete")
                       for d in n.decorator_list):
                    continue  # lo que inserta una ruta no corre al arrancar
                dentro = n.name
            m = inserta.search(n.value) if isinstance(n, ast.Constant) and isinstance(n.value, str) else None
            if m or isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in modelos:
                ignora = ignora or bool(m and "ignore" in (m[1] or "").lower())
                sitios.append((not re.search(r"(?i)sembr|siembr|seed|init|inicial|poblar|cargar|datos|demo|crear", dentro),
                               f"{relativa(p, raiz)}:{n.lineno}" + (f" ({dentro})" if dentro else "")))
            pila += [(h, dentro) for h in ast.iter_child_nodes(n)]
    sitios.sort()
    if sitios and not sitios[0][0]:  # hay una función que se llama como una siembra: solo esas
        sitios = [s for s in sitios if not s[0]]
    return ", ".join(dict.fromkeys(s for _, s in sitios[:3])), ignora


def _arrancar(entrada: Path, python: str, copia: Path, raiz: Path) -> bool:
    """Arranca la web como la arranca el recorrido, pide la portada (hay siembras perezosas) y la para."""
    puerto = puerto_libre()
    entorno = entorno_protegido(str(copia), str(raiz),  # nunca se abren ni se tocan los datos del usuario, ni desde un hijo
                                dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"))
    abre = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    proc, trabajo = procesos.lanzar([python, str(ARRANQUE), str(entrada), str(puerto)], cwd=entrada.parent, env=entorno,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        limite = time.time() + 25
        while time.time() < limite and proc.poll() is None:
            try:
                abre(f"http://127.0.0.1:{puerto}/", timeout=10).close()
                return True
            except urllib.error.HTTPError:
                return True
            except OSError:
                time.sleep(0.3)
        return False
    finally:
        procesos.detener(proc, trabajo)


def problemas(raiz: Path, entrada: Path, python: str, fuera: tuple[str, ...]) -> list[str]:
    """Errores para verificar; «[]» si no usa SQLite, no arranca o el segundo arranque no repite nada."""
    if not any("sqlite" in p.read_text(encoding="utf-8", errors="replace").lower() for p in archivos(raiz, ".py")):
        return []
    copia = Path(tempfile.mkdtemp(prefix="agente_siembra_")) / "p"
    try:
        shutil.copytree(raiz, copia, ignore=no_copiar(raiz, fuera))
        hija = copia / entrada.relative_to(raiz)
        if not _arrancar(hija, python, copia, raiz):
            return []
        rutas = [r for p in archivos(copia, *BASES) if es_base(r := relativa(p, copia))]
        antes = contar_filas(copia, rutas)
        claves = {(r, t): _claves(copia / r, t) for r, f in antes.items() for t, n in f.items() if n and not REGISTRO.search(t)}
        if not claves or not _arrancar(hija, python, copia, raiz):
            return []
        despues = contar_filas(copia, antes)
        res = []
        for ruta, filas in despues.items():
            crecen = {t: n - antes[ruta].get(t, 0) for t, n in filas.items() if n > antes[ruta].get(t, 0) and not REGISTRO.search(t)}
            repiten = {}
            for tabla, n in crecen.items():
                if ((eran := claves.get((ruta, tabla))) and (son := _claves(copia / ruta, tabla))
                        and (copias := sum(c for k, c in (son[0] - eran[0]).items() if k in eran[0]))):
                    repiten[tabla] = (min(copias, n), son[1])
            if not repiten:
                continue
            frases, pistas = [], []
            for tabla, (n, columna) in list(repiten.items())[:4]:
                sitio, ignora = _donde(raiz, tabla)
                frases.append(f"«{tabla}» {antes[ruta][tabla]} → {filas[tabla]} ({n} {'repetida' if n == 1 else 'repetidas'}" + (f"; se insertan en {sitio}" if sitio else "") + ")")
                if ignora and columna and _sin_unico(copia / ruta, tabla, columna):
                    pistas.append(f" «INSERT OR IGNORE» no basta: en esta base «{tabla}» no tiene UNIQUE en «{columna}» "
                                  "(CREATE TABLE IF NOT EXISTS no cambia una tabla que ya existe).")
            otras = ", ".join(f"{t} +{n}" for t, n in list(crecen.items())[:6] if t not in repiten)
            if Path(ruta).parts[0] == "_bases_ajenas":  # el duplicado de una base de fuera (bases_en_copia.py)
                nombre = f"{Path(ruta).name}, fuera del proyecto"
            else:
                nombre = ruta
            res.append(f"abrir el programa otra vez repite datos ({nombre}): al arrancar por segunda vez, sin que nadie haga nada, "
                       + ", ".join(frases) + "." + (f" También crecieron: {otras}." if otras else "")
                       + " Cada vez que el negocio lo abra habrá más. Haz que la siembra compruebe antes de insertar (SELECT de ese "
                         "nombre, o sembrar solo si la tabla está vacía)." + "".join(pistas)
                       + " No borres sin permiso del usuario las repetidas que ya tenga su base: díselo.")
        return res
    finally:
        shutil.rmtree(copia.parent, ignore_errors=True)
