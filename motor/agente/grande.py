"""Mandato grande: cambios transversales en repos grandes (p. ej. añadir un idioma a todos los módulos) sin que el modelo
pierda el hilo.

1. Plan por partes en un contexto limpio (solo lectura + plan_partes): cada parte <= 15 archivos, con su criterio de
   terminado y su prueba, y unas convenciones comunes.
2. Cada parte corre el bucle normal en un contexto LIMPIO (parte + TAREA + plan + convenciones + mapa del módulo) que
   sustituye a las compactaciones; después, verificación (solo cuentan los errores nuevos), commit local y estado en
   .agente/grande.json para reanudar aunque se cierre el IDE.
3. Verificación final estricta (idiomas completos) y, si queda algo, una parte de cierre.
Los mandatos normales no pasan por aquí.
"""
import contextlib
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

from . import en_curso, git_seguro, mapa
from .autoria import es_ejecutable
from .contexto import Contexto
from .esquemas import ESQUEMA_MAPA, ESQUEMA_PLAN_PARTES, ESQUEMAS
from .herramientas import NO_VERSIONAR, archivos_pedidos, archivos_por_crear, despachar, mover_plan, recortar
from .llamadas import (
    SOLO_TOOL_CALL,
    acaba_en_llamada,
    argumentos,
    coaccionar,
    llamadas_en_texto,
    llamadas_rotas,
    quitar_marcas,
    sin_llamadas,
)
from .llm import ErrorLLM
from .proyecto import normalizar
from .verificacion import informe_proyecto, muertos_ahora

# Respuesta de una tarea que no quedó terminada: el motor la anota como interrumpida, el modo grande da la parte por fallida
# y el evento «fin» dice «incompleta». Delante puede ir el bloque [PELIGRO…] del motor, que acaba en «]» (m4223).
AVISO_PELIGRO = r"\[PELIGRO:[^\n]*\n(?:- [^\n]*\n)*- [^\n]*\]\n"
AVISO_ESTADO = r"\[ESTADO:[^\n]*(?:\n- [^\n]*)*\]\n"  # lo que el motor midió al cerrar (cierre_honesto.py)
AVISO_CAMBIOS = r"\[CAMBIOS EN EL PROYECTO[^\n]*\]\n"  # lo que el motor midió que cambió (cierre_honesto.bloque_de_cambios)
AVISO_DATOS = r"\[DATOS DE LA BASE[^\n]*\]\n"  # filas que la tarea dejó en la base real (filas_base.bloque_de_datos)
AVISO_SIN_PERMISO = r"\[SIN PERMISO PARA BORRAR[^\n]*\]\n"
DELANTE = rf"(?:{AVISO_PELIGRO})?(?:{AVISO_ESTADO})?(?:{AVISO_CAMBIOS})?(?:{AVISO_DATOS})*(?:{AVISO_SIN_PERMISO})?"
INCOMPLETA = re.compile(DELANTE +
                        r"(Error del modelo|Detenido|Se alcanzó el máximo|\[AVISO: la tarea termina SIN)")

EXPLICITO = re.compile(r"^\s*/grande\b|\bmodo grande\b", re.IGNORECASE)
TRANSVERSAL = re.compile(
    r"\btod[oa]s\s+(l[oa]s\s+)?(m[oó]dulos|archivos|pantallas|vistas|p[aá]ginas|componentes|servicios|carpetas|"
    r"secciones|men[uú]s|textos)\b|\btod[oa]\s+(la\s+app|la\s+aplicaci[oó]n|el\s+proyecto|el\s+c[oó]digo|el\s+sistema|"
    r"el\s+repo(sitorio)?|la\s+web)\b|\ben\s+todo\s+el\s+(proyecto|c[oó]digo|sistema|repo)|"
    r"\b(a[ñn]ad|agreg|pon|traduc|incorpor|soporta)\w*\b.{0,40}\b(idiomas?|ingl[eé]s|franc[eé]s|alem[aá]n|portugu[eé]s|"
    r"italiano|catal[aá]n|chino|japon[eé]s)\b|internacionaliz|\bi18n\b|multi-?idioma", re.IGNORECASE)
MENCION = re.compile(r"^\s*/grande\b|(?:\b(?:el|en)\s+)?\bmodo grande\b", re.IGNORECASE)
LECTURA = ("mapa", "listar", "leer", "buscar")
MAX_ARCHIVOS, PASOS_PLAN, PASOS_PARTE, INTENTOS = 15, 15, 50, 2
DOCS = ("ARQUITECTURA.md", "CONVENCIONES.md", "ARCHITECTURE.md", "CONVENTIONS.md")
PLAN = """MODO GRANDE — FASE DE PLAN (en esta fase no se modifica nada).
Mandato del usuario: {tarea}

Divide el trabajo en PARTES que se puedan hacer y probar por separado, normalmente una por módulo y en orden: primero \
lo común (p. ej. la infraestructura de idiomas o las utilidades compartidas) y después cada módulo. Cada parte lleva \
'titulo', 'archivos' (rutas reales del mapa, 15 como máximo y mejor 4-10; incluye los nuevos y los compartidos que \
tocará), 'terminado' (criterio comprobable) y 'prueba' (los tests de ese módulo o verificar). En 'convenciones' escribe \
las decisiones comunes que deben seguir todas las partes: nombres, formato y ubicación (p. ej. claves de idioma \
'modulo.clave' en locales/en.json) y estilo.
Usa el mapa; si te falta detalle, mapa(ruta), buscar o leer (solo lo imprescindible). Después llama a plan_partes."""
INSTRUCCIONES = ("Trabaja SOLO en esta parte: no hagas las otras. Toca sus archivos y, si hace falta, los compartidos "
                 "(p. ej. el archivo de idioma) sin borrar lo que pusieron otras partes. Sigue las convenciones. Lee "
                 "(leer) lo que vas a cambiar antes de editarlo y corrige con editar. Haz un plan corto de ESTA parte "
                 "(3-6 pasos), verifica y termina con un resumen de una línea. No crees .bat ni README salvo que la "
                 "parte lo pida. Atiende también los AVISOS de verificar sobre tus archivos (p. ej. textos fijos sin "
                 "traducir). Los errores PREEXISTENTES de verificar no son de esta parte: no los toques.")


# ---------------------------------------------------------------- estado
def archivo_estado(dir_agente: Path) -> Path:
    return dir_agente / "grande.json"


# Lo que no se pudo escribir, mientras el motor siga abierto: {carpeta .agente: json, o None si lo del disco ya no vale}.
_sin_guardar: dict[Path, str | None] = {}
_avisado: set[Path] = set()  # ya se dijo que grande.json no se puede escribir; vuelve a decirse si falla tras escribir bien


def cargar(dir_agente: Path) -> dict | None:
    """Lo guardado aquí por este equipo, o None: un plan traído en una carpeta ajena hacía ejecutar su código (m4214)."""
    try:
        estado = json.loads(_sin_guardar[dir_agente] if dir_agente in _sin_guardar
                            else archivo_estado(dir_agente).read_text(encoding="utf-8"))
        return estado if estado.pop("sello") == en_curso.sello(dir_agente) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def guardar(dir_agente: Path, estado: dict, avisar=None) -> bool:
    """False si no se puede escribir (una carpeta con ese nombre, o solo lectura): vale lo de memoria y se avisa una vez."""
    texto = json.dumps({**estado, "sello": en_curso.sello(dir_agente)}, ensure_ascii=False, indent=1)
    tmp = archivo_estado(dir_agente).with_suffix(".tmp")
    try:
        dir_agente.mkdir(exist_ok=True)
        tmp.write_text(texto, encoding="utf-8")
        tmp.replace(archivo_estado(dir_agente))
    except OSError as e:
        with contextlib.suppress(OSError):  # una carpeta con ese nombre no se borra
            tmp.unlink()
        if dir_agente not in _avisado and avisar:
            avisar(f"No puedo escribir .agente/grande.json ({type(e).__name__}): sigo, pero el modo grande no queda "
                   "guardado y no se podrá reanudar si cierras Aura.")
            _avisado.add(dir_agente)
        _sin_guardar[dir_agente] = texto
        return False
    _sin_guardar.pop(dir_agente, None)
    _avisado.discard(dir_agente)
    return True


def _archivar(dir_agente: Path, avisar=None) -> None:
    """grande.json pasa a grande_anterior.json antes de un plan nuevo. Una carpeta llamada grande.json no se mueve."""
    _sin_guardar.pop(dir_agente, None)
    previo = archivo_estado(dir_agente)
    if not previo.is_file():
        return
    try:
        previo.replace(dir_agente / "grande_anterior.json")
    except OSError as e:
        if avisar:
            avisar(f"No puedo escribir .agente/grande_anterior.json ({type(e).__name__}): sigo, pero el modo grande "
                   "anterior no se guarda.")
        with contextlib.suppress(OSError):
            previo.unlink()
        if previo.is_file():  # ni movido ni borrado: lo que tiene dentro ya no manda
            _sin_guardar[dir_agente] = None


def pide_seguir(texto: str) -> str | None:
    """Lo que añade un «continúa», nombre o no el modo grande ("" si nada); None si es una orden nueva.

    Se mira la palabra entera, como en una tarea normal: por prefijo, «Seguridad: …» o «Resumen de ventas» reanudaban."""
    resto = MENCION.sub(" ", texto).strip(" \t\r\n:;,.-")
    return en_curso.seguimiento(resto) if resto else None


def modo(texto: str, repo_grande: bool, dir_agente: Path, archivar_partes=None, avisar=None) -> str:
    """'reanudar', 'nuevo' o '' (camino normal). Un mandato normal aparca el modo grande en curso."""
    estado = cargar(dir_agente)
    if estado and pide_seguir(texto) is not None:
        if estado.get("estado") in ("en_curso", "detenido") or (estado.get("estado") == "aparcado"
                                                                and EXPLICITO.search(texto)):
            return "reanudar"
        return ""  # 'continúa' de un mandato normal
    if EXPLICITO.search(texto) or (repo_grande and TRANSVERSAL.search(texto)):
        return "nuevo"
    if estado and estado.get("estado") in ("en_curso", "detenido"):
        estado["estado"] = "aparcado"
        guardar(dir_agente, estado, avisar)
        plan = dir_agente / "plan.md"  # la lista de partes no debe frenar al mandato nuevo
        if archivar_partes:  # con el motor en marcha la lista puede estar solo en memoria (plan.md no se pudo escribir)
            archivar_partes()
        elif plan.is_file() and ". Parte: " in plan.read_text(encoding="utf-8"):
            mover_plan(dir_agente)
    return ""


# ---------------------------------------------------------------- git
def preparar_git(h) -> str:
    """'repo', 'init' o 'sin git: motivo'. Nunca crea un repo dentro de otro (subcarpeta de un monorepo)."""
    try:
        if h._git("rev-parse", "--show-toplevel")[0] == 0:
            return _impedimento(h) or "repo"
        if encima := git_seguro.repo_encima(h.raiz):
            return f"sin git: la carpeta está dentro de otro repositorio ({encima.as_posix()}); no hago commits"
        if (h.raiz / ".git").exists():  # git init encima conservaría su configuración y sus hooks
            return "sin git: hay un .git que git no reconoce; no lo toco ni hago commits"
        codigo, salida = h._git("init")
        if codigo != 0:
            return f"sin git: {salida[:200]}"
        h.git("commit", mensaje="Estado inicial (antes del modo grande)")  # repo nuevo: cada parte será su diferencia
        return "init"
    except (OSError, subprocess.SubprocessError) as e:
        return f"sin git: {e}"


def _impedimento(h) -> str:
    """'' si se puede confirmar sin ejecutar nada que traiga el repositorio; si no, el 'sin git: motivo'."""
    try:
        hallado = git_seguro.propios(h.raiz, h._git)
    except (OSError, subprocess.SubprocessError):
        hallado = None
    if hallado is None:
        return "sin git: no pude comprobar qué ejecutaría un commit en este repositorio; no hago commits"
    if not hallado:
        return ""
    nombres = ", ".join(hallado[:5]) + (f" y {len(hallado) - 5} más" if len(hallado) > 5 else "")
    return f"sin git: el repositorio trae programas propios que un commit ejecutaría ({nombres}); no hago commits"


def _guardar(agente, estado: dict) -> bool:
    return guardar(agente.h.dir_agente, estado, agente.h.avisar_cb)


def _avisar_sin_commits(agente, estado: dict) -> None:
    if estado["git"].startswith("sin git: "):
        motivo = estado["git"].removeprefix("sin git: ").removesuffix("; no hago commits")
        agente._salida("aviso", f"Modo grande sin commits: {motivo}.")


def _sucios(h) -> dict[str, str]:
    """{ruta: huella} de lo que difiere del último commit (incluye archivos nuevos)."""
    try:
        codigo, salida = h._git("status", "--porcelain", "--untracked-files=all", *NO_VERSIONAR)
    except (OSError, subprocess.SubprocessError):
        return {}
    if codigo != 0:
        return {}
    out = {}
    for linea in salida.splitlines():
        m = re.match(r"[ MADRCU?!]{1,2} (.+)$", linea)
        if not m:
            continue
        ruta = m.group(1).split(" -> ")[-1].strip('"')
        p = h.raiz / ruta
        out[ruta] = hashlib.sha1(p.read_bytes()).hexdigest() if p.is_file() else "borrado"
    return out


def _huellas(h, archivos: list[str]) -> dict[str, str | None]:
    return {a: hashlib.sha1((h.raiz / a).read_bytes()).hexdigest() if (h.raiz / a).is_file() else None
            for a in archivos}


def _commit(h, estado: dict, mensaje: str, antes: dict[str, str]) -> str:
    """Commit local SOLO de lo que cambió durante la parte (el trabajo a medias del usuario no se mezcla)."""
    if estado.get("git") not in ("repo", "init"):
        return ""
    cambiados = sorted(p for p, huella in _sucios(h).items() if antes.get(p) != huella)
    if not cambiados:
        return "sin cambios"
    if motivo := _impedimento(h):  # cada vez: pueden aparecer a mitad de la tarea (husky, pre-commit install)
        estado["git"] = motivo
        return ""
    codigo, salida = h._git("add", "-A", "--", *cambiados, extra=git_seguro.SIN_RED)  # un clon parcial no descarga
    if codigo == 0:
        codigo, salida = h._git("commit", "-m", mensaje, "--", *cambiados, extra=git_seguro.SIN_RED)
    if codigo != 0:
        return f"sin commit: {(salida.strip().splitlines() or ['?'])[-1][:150]}"
    return h._git("rev-parse", "--short", "HEAD")[1].strip()


# ---------------------------------------------------------------- plan
def documentos(raiz: Path) -> str:
    partes = []
    for nombre in DOCS:
        for p in (raiz / nombre, raiz / "docs" / nombre):
            if p.is_file():
                texto = p.read_text(encoding="utf-8", errors="replace").strip()
                partes.append(f"{p.relative_to(raiz).as_posix()}:\n{texto[:1500]}{' [...]' if len(texto) > 1500 else ''}")
                break
    return "\n\n".join(partes)


def _mapa_plan(h, maximo: int = 8000) -> str:
    """Resumen por módulo y, mientras quepa, el detalle de cada módulo (así el plan suele salir en una llamada)."""
    texto = h.mapa_cmd()
    for nombre, _ in mapa.modulos(list(mapa.actualizar(h.raiz))):
        detalle = mapa.texto(h.raiz, nombre if nombre != "./" else "", 3000) if nombre != "./" else ""
        if detalle and len(texto) + len(detalle) < maximo:
            texto += "\n\n" + detalle
    return texto


def _norma(ruta) -> str:
    return str(ruta).strip().strip("\"'").replace("\\", "/").removeprefix("./").strip("/")


def validar(h, args: dict, rechazos: int) -> dict | str:
    """El estado inicial del modo grande, o el motivo del rechazo para que el modelo corrija el plan."""
    partes = args.get("partes")
    if isinstance(partes, str):
        try:
            partes = json.loads(partes)
        except ValueError:
            partes = None
    if not isinstance(partes, list) or not partes:
        return "RECHAZADO: 'partes' debe ser una lista de partes con titulo, archivos, terminado y prueba."
    existentes = list(mapa.actualizar(h.raiz))
    errores, limpias = [], []
    for i, p in enumerate(partes, 1):
        if not isinstance(p, dict):
            errores.append(f"parte {i}: debe ser un objeto con titulo, archivos, terminado y prueba")
            continue
        titulo = str(p.get("titulo") or f"Parte {i}").strip()[:120]
        crudos = p.get("archivos") or []
        crudos = [a for a in re.split(r"[,\n]", crudos)] if isinstance(crudos, str) else crudos
        archivos = []
        for a in dict.fromkeys(_norma(a) for a in crudos if _norma(a)):
            try:
                destino = h.ruta(a)
            except ValueError:
                errores.append(f"parte {i}: '{a}' está fuera del proyecto")
                continue
            if destino.is_dir():  # una carpeta = sus archivos de código
                archivos += [e for e in existentes if e.startswith(a + "/")]
                continue
            if not destino.exists() and (parecidos := [e for e in existentes if e.rsplit("/", 1)[-1] == a.rsplit("/", 1)[-1]]):
                errores.append(f"parte {i}: '{a}' no existe; ¿quisiste decir '{parecidos[0]}'?")
            archivos.append(a)
        archivos = list(dict.fromkeys(archivos))
        faltan = [c for c in ("terminado", "prueba") if not str(p.get(c) or "").strip()]
        if faltan:
            errores.append(f"parte {i} ({titulo}): falta {' y '.join(faltan)}")
        if not archivos:
            errores.append(f"parte {i} ({titulo}): sin archivos")
        elif len(archivos) > MAX_ARCHIVOS:
            errores.append(f"parte {i} ({titulo}): {len(archivos)} archivos; divídela en partes de {MAX_ARCHIVOS} como máximo")
        limpias.append({"titulo": titulo, "archivos": archivos,
                        "terminado": str(p.get("terminado") or "verificar sin errores nuevos").strip()[:400],
                        "prueba": str(p.get("prueba") or "verificar").strip()[:300]})
    if errores and rechazos < 3:
        return "RECHAZADO: corrige el plan y vuelve a llamar a plan_partes:\n- " + "\n- ".join(errores[:12])
    finales = []  # tras 3 rechazos se arregla solo: las partes enormes se trocean y las vacías se descartan
    for p in limpias:
        for j in range(0, len(p["archivos"]), MAX_ARCHIVOS):
            trozo = p["archivos"][j:j + MAX_ARCHIVOS]
            sufijo = f" ({j // MAX_ARCHIVOS + 1})" if len(p["archivos"]) > MAX_ARCHIVOS else ""
            finales.append({**p, "titulo": p["titulo"] + sufijo, "archivos": trozo})
    if not finales:
        return "RECHAZADO: ninguna parte tiene archivos."
    for p in finales:
        p.update(estado="pendiente", intentos=0, pasos=0, segundos=0, resumen="", commit="", motivo="")
    return {"version": 1, "estado": "en_curso", "creado": time.strftime("%Y-%m-%d %H:%M"),
            "convenciones": str(args.get("convenciones") or "").strip()[:2000], "partes": finales}


def planificar(agente, tarea: str) -> dict | str:
    h = agente.h
    docs = documentos(h.raiz)
    usuario = PLAN.format(tarea=tarea) + (f"\n\nDOCUMENTACIÓN DEL PROYECTO:\n{docs}" if docs else "") + \
        f"\n\nMAPA:\n{_mapa_plan(h)}"
    ctx = Contexto(agente.llm.contexto, agente.ctx.mensajes[0]["content"], agente.tokens_herr)
    ctx.usuario(usuario)
    lectura = [ESQUEMA_MAPA] + [e for e in ESQUEMAS if e["function"]["name"] in LECTURA[1:]]
    rechazos, razonar, solo_plan = 0, agente.cfg["razonamiento"] in ("on", "auto"), False
    sin_sitio = 0
    for i in range(PASOS_PLAN):
        agente.pasos_totales += 1
        h.paso = agente.pasos_totales
        if not solo_plan and (ctx.hace_falta() or i >= PASOS_PLAN - 2):  # sin más lecturas: a planificar
            solo_plan = True
            ctx.mensajes.append({"role": "user", "content": "Ya tienes suficiente información: llama AHORA a plan_partes."})
        try:
            r = agente.llm.chat(list(ctx.mensajes), [ESQUEMA_PLAN_PARTES] if solo_plan else lectura + [ESQUEMA_PLAN_PARTES],
                                ctx.max_salida(), razonar, agente._progreso)
        except ErrorLLM as e:
            agente._limpiar_linea()
            lleno = "kv pool had no room" in str(e).lower()
            if lleno and sin_sitio < 2:  # como en bucle.py: Basalt conserva la conversación; más corta cabe
                sin_sitio += 1
                agente._salida("aviso", "(la tarjeta de video se quedó sin memoria: acorto lo leído y sigo)")
                ctx._acortar_antiguos(2)
                continue
            pista = ("\nLa tarjeta de video no tiene memoria libre: cierra otros programas que la usen y repite la "
                     "orden.") if lleno else ""
            return f"Error del modelo: {e}" + pista
        sin_sitio = 0
        agente._limpiar_linea()
        ctx.calibrar((r["usage"] or {}).get("prompt_tokens", 0), ctx.mensajes)
        razonar = agente.cfg["razonamiento"] == "on"
        llamadas = r["tool_calls"] or llamadas_en_texto(r["content"])
        contenido = (sin_llamadas(r["content"]) if llamadas and not r["tool_calls"]
                     else quitar_marcas(r["content"], SOLO_TOOL_CALL).strip())
        ctx.asistente(contenido, llamadas)
        rotas = 0 if r["tool_calls"] else llamadas_rotas(r["content"])
        if not llamadas:
            ctx.mensajes.append({"role": "user", "content": (
                "No pude leer tu llamada: está mal escrita o esa herramienta no existe. Repítela."
                if rotas or acaba_en_llamada(r["content"])
                else "Responde llamando a plan_partes (no escribas el plan en el chat).")})
            continue
        if rotas:
            agente._salida("nota", f"· {rotas} llamada(s) del modelo no se pudieron leer y no se ejecutaron.", "amarillo")
        for c in llamadas:
            try:
                args = coaccionar(c["name"], argumentos(c["arguments"]))
            except ValueError as e:
                args, resultado = {}, f"Argumentos JSON inválidos ({e}). Repite la llamada con JSON válido."
            else:
                if c["name"] == "plan_partes":
                    estado = validar(h, args, rechazos)
                    if isinstance(estado, dict):
                        estado["tarea"] = tarea
                        resultado = "Plan aceptado:\n" + listado(estado)
                        agente._mostrar(h.paso, c["name"], args, resultado)
                        agente._log(f"plan_partes -> {resultado[:600]}")
                        return estado
                    rechazos += 1
                    resultado = estado
                elif c["name"] in LECTURA:
                    resultado = despachar(h, c["name"], args)
                else:
                    resultado = ("En la fase de plan solo se lee: usa mapa, listar, leer o buscar y termina con "
                                 "plan_partes.")
                    razonar = True
            agente._mostrar(h.paso, c["name"], args, resultado)
            ctx.herramienta(c["id"], resultado)
        if rotas:
            ctx.mensajes[-1]["content"] += (f"\n[AVISO: {rotas} llamada(s) de tu respuesta NO se ejecutó: está mal "
                                            "escrita. Repítela.]")
    return f"Detenido: el modelo no entregó un plan por partes válido en {PASOS_PLAN} pasos."


def listado(estado: dict, actual: int = 0) -> str:
    return "\n".join(f"[{'x' if p['estado'] == 'hecha' else '>' if k == actual else ' '}] {k}. {p['titulo']} "
                     f"({len(p['archivos'])} archivos)" for k, p in enumerate(estado["partes"], 1))


# ---------------------------------------------------------------- partes
def prompt_parte(h, estado: dict, k: int) -> str:
    parte, n = estado["partes"][k - 1], len(estado["partes"])
    archivos = ", ".join(a + ("" if (h.raiz / a).exists() else " (nuevo)") for a in parte["archivos"])
    lineas = [f"MODO GRANDE — PARTE {k}/{n}: {parte['titulo']}",
              f"Archivos de esta parte: {archivos or '(los que indique la verificación)'}",
              f"Terminada cuando: {parte['terminado']}", f"Prueba: {parte['prueba']}", ""]
    if parte["intentos"] > 1:
        lineas.append(f"INTENTO {parte['intentos']}: el anterior no terminó ({parte['motivo'][:500] or 'se interrumpió'}). "
                      "Puede haber cambios a medias sin commit: míralos con git(accion='diff') antes de seguir.\n")
    lineas += [INSTRUCCIONES, "", f"TAREA GLOBAL (contexto; las otras partes hacen el resto): {estado['tarea'][:2000]}"]
    if estado.get("convenciones"):
        lineas.append(f"CONVENCIONES (comunes a todas las partes): {estado['convenciones']}")
    if docs := documentos(h.raiz):
        lineas.append(docs)
    lineas.append(f"PARTES:\n{listado(estado, k)}")
    hechas = [f"- Parte {i}: {p['resumen']}" for i, p in enumerate(estado["partes"], 1) if p["estado"] == "hecha"]
    if hechas:
        lineas.append("HECHO EN PARTES ANTERIORES:\n" + "\n".join(hechas[-8:]))
    rutas = sorted({a.rsplit("/", 1)[0] if "/" in a else a for a in parte["archivos"]})
    mapa_modulo = "\n".join(mapa.texto(h.raiz, r, 1500) for r in rutas[:5])
    lineas.append(f"MAPA DEL MÓDULO:\n{recortar(mapa_modulo, 2500)}")
    return "\n".join(lineas)


def _requisitos_revision(estado: dict, k: int) -> str:
    """Lo que la revisión independiente debe exigir: ESTA parte, no el mandato entero."""
    parte = estado["partes"][k - 1]
    return (f"PARTE {k}/{len(estado['partes'])} de un cambio grande; las demás partes hacen el resto: NO las exijas.\n"
            f"Objetivo de esta parte: {parte['titulo']}\nArchivos: {', '.join(parte['archivos'])}\n"
            f"Terminada cuando: {parte['terminado']}\nPrueba: {parte['prueba']}\n"
            f"Convenciones: {estado.get('convenciones') or '-'}\nMandato completo (solo contexto): {estado['tarea'][:1200]}")


def _una_parte(agente, estado: dict, k: int) -> tuple[bool, str]:
    h, parte, n = agente.h, estado["partes"][k - 1], len(estado["partes"])
    quedan_despues = any(p["estado"] != "hecha" for p in estado["partes"][k:])
    h.errores_previos = set(estado.get("errores_previos", []))
    h.idiomas_parcial = parte["archivos"] if quedan_despues else None
    h.archivar_plan()  # el plan de la parte empieza limpio (el de otra parte no debe frenarla)
    if "sucios_antes" not in parte:
        parte["sucios_antes"] = _sucios(h) if estado.get("git") in ("repo", "init") else {}
        _guardar(agente, estado)
    if "huellas_antes" not in parte:  # antes del primer intento: para avisar de la parte que no toca nada
        parte["huellas_antes"] = _huellas(h, parte["archivos"])
        _guardar(agente, estado)
    nuevos = {a for a in parte["archivos"] if not (h.raiz / a).exists()}
    agente.nuevo_contexto()
    agente.requisitos_parte = _requisitos_revision(estado, k)
    agente._salida("aviso", f"Modo grande — parte {k}/{n}: {parte['titulo']} ({len(parte['archivos'])} archivos, "
                            "contexto limpio)")
    t0, pasos0 = time.time(), agente.pasos_totales

    def anotar():  # lo que el usuario escribe a mitad de una parte tiene que sobrevivir a cerrar Aura
        estado["indicaciones"] = list(agente.indicadas)
        _guardar(agente, estado)

    agente.al_indicar = anotar
    try:
        respuesta = agente.tarea(prompt_parte(h, estado, k), max_pasos=min(PASOS_PARTE, agente.cfg["max_pasos"]),
                                 requeridos=nuevos, etiqueta=f"PARTE {k}/{n}: {parte['titulo']}")
    finally:
        agente.requisitos_parte, agente.al_indicar = "", None
        parte["pasos"] += agente.pasos_totales - pasos0
        parte["segundos"] += round(time.time() - t0)
    if INCOMPLETA.match(respuesta):
        return False, respuesta
    if faltan := sorted(a for a in nuevos if not (h.raiz / a).exists()):
        return False, f"la parte debía crear {', '.join(faltan)} y no existe"
    v = h.verificacion  # vale la última si es del proyecto entero, posterior al último cambio y sin errores
    if not (v["paso"] >= max(h.paso_escritura, h.inicio_tarea) and v["errores"] == 0 and v.get("ruta", ".") in ("", ".")):
        informe = h.verificar_cmd()
        agente._mostrar(h.paso, "verificar", {}, informe)
    if h.verificacion["errores"] > 0:
        return False, "la verificación tiene errores nuevos:\n" + h.verificacion["informe"][:1500]
    # El bloque [PELIGRO…] no es lo que hizo la parte y se comía el recorte: el informe final lo pone una vez (m4226).
    parte["resumen"] = " ".join(re.sub(rf"\A{DELANTE}", "", respuesta).split())[:280]
    parte["sin_revision"] = agente.sin_revisor
    previo = estado.get("git")
    parte["commit"] = _commit(h, estado, f"Parte {k}/{n}: {parte['titulo']}", parte["sucios_antes"])
    # Con git manda lo que cambió desde el primer intento; sin git, si este escribió algo. No es un fallo (hay partes
    # que ya estaban hechas), pero el informe no puede darla por hecha sin decirlo.
    sin_escribir = parte["commit"] == "sin cambios" if parte["commit"] else h.paso_escritura < h.inicio_tarea
    parte["sin_cambios"] = sin_escribir and _huellas(h, parte["archivos"]) == parte["huellas_antes"]
    if estado.get("git") != previo:
        _avisar_sin_commits(agente, estado)
    return True, ""


def _rutas_en(informe: str, h) -> list[str]:
    rutas = re.findall(r"(?:^|[\s(])([\w./\\-]+\.\w{1,6})(?=[:\s)\[]|$)", informe, re.MULTILINE)
    return list(dict.fromkeys(_norma(r) for r in rutas if (h.raiz / _norma(r)).is_file()))[:MAX_ARCHIVOS]


def _aprobar(agente, estado: dict) -> tuple[dict, str]:
    """Con «Revisar plan», las partes no empiezan sin un sí. Devuelve (estado a ejecutar, "" o por qué se para)."""
    h = agente.h
    while estado.get("por_aprobar") and agente.revisar_plan and agente.responder:
        plan = "\n".join(f"- [ ] {k}. {p['titulo']}: {', '.join(p['archivos']) or '(sin archivos)'}"
                         for k, p in enumerate(estado["partes"], 1))
        cambios = agente._preguntar_plan(plan)
        if cambios is None:
            break
        fallo = ""
        if cambios:  # van como indicación: llegan enteras a todas las partes y a la revisión
            agente.indicadas.append(cambios)
            t0, pasos0 = time.time(), agente.pasos_totales
            nuevo = planificar(agente, f"{estado['tarea']}\n\nPLAN ANTERIOR:\n{plan}\n\nCAMBIOS QUE PIDE EL USUARIO "
                                       f"(rehaz el plan con ellos): {cambios}")
            if not isinstance(nuevo, str):
                nuevo.update(tarea=estado["tarea"], por_aprobar=True, indicaciones=list(agente.indicadas),
                             pasos_plan=estado.get("pasos_plan", 0) + agente.pasos_totales - pasos0,
                             segundos_plan=estado.get("segundos_plan", 0) + round(time.time() - t0))
                estado = nuevo
                _guardar(agente, estado)
                continue
            fallo = f"{nuevo}\n"
        estado["estado"], estado["indicaciones"] = "detenido", list(agente.indicadas)
        _guardar(agente, estado)
        _plan_global(h, estado)
        texto = (f"Detenido: el plan no está aprobado y no he cambiado ningún archivo.\n{fallo}"
                 "Escribe 'continúa' para volver a verlo.")
        _seguir_conversacion(agente, estado, texto)
        agente._salida("aviso", texto, "rojo")
        return estado, texto
    if estado.pop("por_aprobar", False):
        _guardar(agente, estado)
    return estado, ""


def ejecutar(agente, texto: str, como: str) -> str:
    h = agente.h
    agente.esperar_mapa()
    agente._log(f"USUARIO: {texto}")
    if como == "nuevo":
        tarea = re.sub(r"^\s*/grande\b", "", texto, flags=re.IGNORECASE).strip() or texto
        _archivar(h.dir_agente, h.avisar_cb)
        h.previos.tomar()  # las partes no la toman: lo que creen se podrá borrar sin permiso
        h.vigia.nueva(tarea)
        en_curso.guardar(h.dir_agente, tarea, [], archivos_pedidos(tarea), "")  # también si se cancela al planificar
        agente._salida("aviso", "Modo grande: primero un plan por partes (contexto limpio, solo lectura).")
        t0, pasos0 = time.time(), agente.pasos_totales
        estado = planificar(agente, tarea)
        if isinstance(estado, str):
            agente._salida("aviso", estado, "rojo")
            return estado
        estado["pasos_plan"], estado["segundos_plan"] = agente.pasos_totales - pasos0, round(time.time() - t0)
        estado["por_aprobar"] = bool(agente.revisar_plan and agente.responder)
        _guardar(agente, estado)
        agente._salida("aviso", f"Plan por partes:\n{listado(estado)}")
    else:
        estado = cargar(h.dir_agente)
        if estado.get("estado") == "detenido":  # el usuario pidió seguir: nuevos intentos para lo que falta
            for p in estado["partes"]:
                if p["estado"] != "hecha":
                    p["intentos"] = 0
        estado["estado"] = "en_curso"
        agente.indicadas = list(estado.get("indicaciones", []))  # lo que el usuario añadió antes de cerrar o detener
        if anadido := pide_seguir(texto):
            agente.indicadas.append(anadido)
        estado["indicaciones"] = list(agente.indicadas)
        _guardar(agente, estado)
        agente._salida("aviso", f"Modo grande: reanudo.\n{listado(estado)}")
    estado, parado = _aprobar(agente, estado)
    if parado:
        return parado
    try:
        return _partes(agente, estado)
    finally:
        h.errores_previos = h.idiomas_parcial = None


def _partes(agente, estado: dict) -> str:
    h = agente.h
    if "git" not in estado:
        estado["git"] = preparar_git(h)
        _avisar_sin_commits(agente, estado)
    # Un plan que toca código es una tarea que lo cambia: la verificación inicial ejecuta y separa lo que ya fallaba. Un plan que
    # solo escribe informes no ejecuta código ajeno.
    h.autoria.cambia(any(es_ejecutable(Path(a)) for p in estado["partes"] for a in p["archivos"]))
    if "errores_previos" not in estado:
        agente._salida("nota", "(modo grande: verificación inicial para separar los errores que ya había...)", "gris")
        inf = informe_proyecto(h.raiz, h.python_proyecto(), ejecutar=h.autoria.puede_ejecutar(), foto=h.previos)
        previos = {normalizar(e) for e in inf.errores} if not isinstance(inf, str) else set()
        estado["errores_previos"] = sorted(previos | muertos_ahora(h.raiz))
        _guardar(agente, estado)
    while True:
        k = next((i for i, p in enumerate(estado["partes"], 1) if p["estado"] != "hecha"), None)
        if k is None:
            h.errores_previos, h.idiomas_parcial = set(estado["errores_previos"]), None
            informe = h.verificar_cmd()  # final y estricta: idiomas completos
            agente._mostrar(h.paso, "verificar", {}, informe)
            if h.verificacion["errores"] == 0 or any(p.get("cierre") for p in estado["partes"]):
                return _final(agente, estado)
            errores = informe.split("ERRORES (corrígelos todos):")[-1].split("\nAVISOS")[0].strip()
            estado["partes"].append({"titulo": "Cierre: corregir la verificación final", "archivos": _rutas_en(informe, h),
                                     "terminado": f"verificar sin errores nuevos (idiomas completos). Errores de la "
                                                  f"verificación final:\n{errores[:1500]}", "prueba": "verificar",
                                     "estado": "pendiente", "intentos": 0, "pasos": 0, "segundos": 0, "resumen": "",
                                     "commit": "", "motivo": "", "cierre": True})
            _guardar(agente, estado)
            continue
        parte = estado["partes"][k - 1]
        if parte["intentos"] >= INTENTOS:
            estado["estado"] = "detenido"
            guardado = _guardar(agente, estado)
            _plan_global(h, estado)
            commits = "Las partes hechas tienen su commit; el" if estado["git"] in ("repo", "init") else "El"
            donde = ("queda en .agente/grande.json" if guardado else
                     "solo está en memoria (no pude escribir .agente/grande.json), así que no cierres Aura")
            texto = (agente._peligro_borrados() + agente._datos_perdidos()
                     + f"Detenido: la parte {k}/{len(estado['partes'])} ({parte['titulo']}) no quedó terminada tras "
                     f"{INTENTOS} intentos: {parte['motivo'].split(' [PELIGRO:')[0][:600]}\n{commits} estado {donde}. "
                     "Escribe 'continúa' para reintentarla.")
            _seguir_conversacion(agente, estado, texto)
            agente._salida("aviso", texto, "rojo")
            return texto
        parte["intentos"] += 1
        _guardar(agente, estado)
        ok, motivo = _una_parte(agente, estado, k)
        if ok:
            parte["estado"], parte["motivo"] = "hecha", ""
            agente._salida("aviso", f"Parte {k}/{len(estado['partes'])} hecha" +
                           (f" (commit {parte['commit']})" if parte["commit"] else ""))
        else:
            motivo = re.sub(AVISO_DATOS, "", motivo)  # el de la base lo pone el informe de parada, entero y una vez
            if aviso := re.match(AVISO_PELIGRO, motivo):  # detrás de la razón: delante la tapaba y se comía el recorte
                motivo = f"{motivo[aviso.end():]} {aviso[0]}"
            parte["motivo"] = " ".join(motivo.split())[:800]
        _guardar(agente, estado)


def _plan_global(h, estado: dict) -> None:
    """plan.md con las partes: el IDE lo muestra como misión pendiente y ofrece continuar."""
    h.escribir_plan([f"- [{'x' if p['estado'] == 'hecha' else ' '}] {k}. Parte: {p['titulo']}"
                     for k, p in enumerate(estado["partes"], 1)])


def _seguir_conversacion(agente, estado: dict, resultado: str) -> None:
    """La conversación sigue con el mandato y su resultado, no con el contexto de la última parte."""
    agente.nuevo_contexto()
    agente.ctx.usuario(estado["tarea"])
    agente.ctx.asistente(resultado, [])


def _final(agente, estado: dict) -> str:
    h, n = agente.h, len(estado["partes"])
    errores = h.verificacion["errores"]
    pasos = sum(p["pasos"] for p in estado["partes"]) + estado.get("pasos_plan", 0)
    minutos = (sum(p["segundos"] for p in estado["partes"]) + estado.get("segundos_plan", 0)) / 60
    lineas = [(f"Modo grande terminado: {n} partes, {pasos} pasos, {minutos:.0f} min; verificación final "
               f"{'sin errores nuevos' if errores == 0 else f'con {errores} errores nuevos'}.")]
    if errores:
        lineas.insert(0, "[AVISO: la tarea termina SIN resolver todos los errores de verificación.]")
    if nada := [str(k) for k, p in enumerate(estado["partes"], 1) if p.get("sin_cambios")]:
        lineas.append(f"OJO: la parte {', '.join(nada)} terminó sin modificar ningún archivo. Si ahí pediste un cambio, "
                      "NO está hecho.")
    for k, p in enumerate(estado["partes"], 1):
        marca = (" (SIN CAMBIOS)" if p.get("sin_cambios")
                 else f" (commit {p['commit']})" if p["commit"] else "")
        lineas.append(f"- Parte {k}/{n} {p['titulo']}: {p['resumen'][:200]}{marca}")
    if sin := [str(k) for k, p in enumerate(estado["partes"], 1) if p.get("sin_revision")]:
        lineas.append(f"Sin revisión independiente (el revisor no respondió) en la parte {', '.join(sin)}.")
    if faltan := sorted(f for f in archivos_por_crear(estado["tarea"]) if not agente._existe(f)):
        lineas.insert(0, f"[AVISO: la tarea termina SIN crear {', '.join(faltan)}, que pediste.]")
    if estado["git"] not in ("repo", "init"):
        lineas.append(f"Sin commits ({estado['git'].removeprefix('sin git: ')}).")
    estado["estado"] = "terminado"
    if _guardar(agente, estado):
        lineas.append("Detalle en .agente/grande.json.")
    resumen = agente._peligro_borrados() + agente._datos() + "\n".join(lineas)
    h.archivar_plan()
    agente._escribir_resumen(f"# Resumen ({time.strftime('%Y-%m-%d %H:%M')})\n\n## Tarea\n{estado['tarea']}"
                             f"\n\n## Resultado\n{resumen}\n")
    _seguir_conversacion(agente, estado, resumen)
    agente._decir(resumen)
    agente._log(f"FIN: {resumen}")
    return resumen
