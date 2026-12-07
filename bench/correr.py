"""Banco de evaluación de Aura: lanza las 12 misiones con un modelo local, las juzga y aplica las reglas Q1/Q2 (ver README.md).

  python bench/correr.py                       las 12 con el motor del repo y Qwen3.6 (unas 2 h de GPU)
  python bench/correr.py bug_py csv_ventas     solo esas
  python bench/correr.py --motor RUTA          otra copia del motor (p. ej. congelada con git archive)
  python bench/correr.py --modelo ID           otro modelo (se descarga el actual y se carga ese)
  python bench/correr.py --seco                fixtures y jueces sobre el estado de partida, sin modelo
  python bench/correr.py --rejuzgar            solo los jueces, sobre carpetas ya hechas
  python bench/correr.py --resumen X.jsonl [--contra Y.jsonl]    Q1/Q2 de un resultado, con la comparación si se da otro
"""
import argparse
import collections
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import misiones as M

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
REPO = Path(__file__).resolve().parent.parent
MODELO = "qwen3.6-35b-a3b"
ERR = re.compile(r"^(exit=[1-9-]|ERROR|TIMEOUT|RECHAZADO|Argumentos|No encontré|No existe|BLOQUEADO|Herramienta desconocida|"
                 r"Sin cambios|'buscar' aparece|VERIFICACIÓN \([^)]*\): [1-9])")
SIN_JUEZ_EN_SECO = ("docker_app", "evm_token", "investigar_web", "tienda_roles", "escritorio_gastos")  # piden red, docker, foundry o una app
HERRAMIENTAS = ["plan", "paso_hecho", "listar", "leer", "buscar", "escribir", "editar", "ejecutar", "procesos", "crear_bat", "web_buscar", "web_leer", "investigar", "calcular", "resolver_sat", "guia", "version", "verificar", "ver_pantalla", "revisar", "restaurar", "aprender", "experimentar", "abrir_android_studio", "git", "preguntar", "terminar"]


def veredicto(termina: bool, juez_ok: bool, traceback: bool = False) -> str:
    """Q1: FUNCIONA = termina (FIN) y el juez pasa; PARCIAL = una de las dos; FALLA = ninguna, o proceso caído."""
    if traceback or (not termina and not juez_ok):
        return "FALLA"
    return "FUNCIONA" if termina and juez_ok else "PARCIAL"


def q2(funcionan: int, total: int = 12) -> str:
    """Q2: ≥ 10 de 12 → base sólida; 7-9 → corregir antes de añadir nada; ≤ 6 → no pasar a mejoras nuevas. Solo vale con las 12."""
    if total != 12:
        return f"sin veredicto: son {total} de 12 misiones y Q2 pide la batería entera (una tanda parcial sirve de humo, no de medida)"
    if funcionan >= 10:
        return "base sólida: se puede pasar a lo que le falta al agente"
    if funcionan >= 7:
        return "hay fallos concretos que corregir antes, listados por frecuencia"
    return "no pasar a mejoras nuevas: la base falla"


def metricas(c: Path, salida: str) -> dict:
    reg, met = c / ".agente" / "registro.log", c / ".agente" / "metricas.jsonl"
    log = reg.read_text(encoding="utf-8", errors="replace") if reg.is_file() else ""
    turnos = []
    for ln in (met.read_text(encoding="utf-8").splitlines() if met.is_file() else []):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("tipo") == "turno":
            turnos.append(r)
    llam = collections.defaultdict(lambda: [0, 0])
    for m in re.finditer(r"^\[[\d:]+\] (\w+) .*? -> (.*)$", log, re.MULTILINE):
        llam[m.group(1)][0] += 1
        llam[m.group(1)][1] += bool(ERR.match(m.group(2)))
    det = re.search(r"Detenido: el modelo repitió '(\w+)'", salida + log)
    ult = (re.findall(r"VERIFICACIÓN \([^)]*\): (\d+) ERRORES, (\d+) AVISOS", log) or [("?", "?")])[-1]
    return {"pasos": max((t["paso"] for t in turnos), default=0), "termina": "FIN:" in log,
            "maximo": re.findall(r"Se alcanzó el máximo de (\d+)", salida), "repitio": det.group(1) if det else "",
            "traceback": "Traceback (most recent call last)" in salida, "llamadas": dict(sorted(llam.items())),
            "ultimo_verificar": list(ult)}


def leer(archivo: Path) -> list[dict]:
    return [json.loads(ln) for ln in archivo.read_text(encoding="utf-8").splitlines() if ln.strip()]


def resumen(archivo: Path, contra: Path | None = None) -> None:
    filas = leer(archivo)
    previo = {r["mision"]: r for r in leer(contra)} if contra else {}
    print(f"{'misión':18} {'veredicto':9} {'FIN':4} {'pasos':>5} {'min':>6}  juez" + ("   (contra)" if contra else ""))
    for r in filas:
        v = veredicto(r["termina"], r["juez_ok"], r.get("traceback", False))
        antes = ""
        if contra:
            p = previo.get(r["mision"])
            antes = "   (nueva)" if not p else f"   ({veredicto(p['termina'], p['juez_ok'], p.get('traceback', False))})"
        print(f"{r['mision']:18} {v:9} {'sí' if r['termina'] else 'no':4} {r['pasos']:5} {r['min']:6}  {str(r['juez'])[:70]}{antes}")
    n = sum(veredicto(r["termina"], r["juez_ok"], r.get("traceback", False)) == "FUNCIONA" for r in filas)
    print(f"\nQ2: {n} de {len(filas)} FUNCIONA → {q2(n, len(filas))}")
    # Informativa: PARCIAL junta «trabajo bien sin FIN» con «FIN y juez en contra»; así se ve si falló el trabajo o el cierre.
    bien = [r for r in filas if r["juez_ok"]]
    cierre = f"sin FIN: {sum(not r['termina'] for r in bien)}"
    if caidos := sum(bool(r.get("traceback")) for r in bien):
        cierre += f", con traceback: {caidos}"
    print(f"Trabajo correcto según el juez: {len(bien)} de {len(filas)} ({cierre})")
    tot, err = collections.Counter(), collections.Counter()
    for r in filas:
        for k, (a, e) in (r.get("llamadas") or {}).items():
            tot[k] += a
            err[k] += e
    q3 = [f"{k} ({err[k]}/{tot[k]} errores)" for k in tot if tot[k] >= 8 and err[k] / tot[k] >= 0.25]
    sin_uso = [k for k in HERRAMIENTAS if not tot[k]]
    nunca = f"nunca llamadas: {', '.join(sin_uso) or 'ninguna'}" if len(filas) == 12 else "nunca llamadas: solo se dice con las 12 misiones"
    print(f"Q3: con ≥ 25 % de error: {', '.join(q3) or 'ninguna'}; {nunca}")


def _por_mision(filas: list[dict]) -> dict:
    """Una entrada por misión aunque haya varias repeticiones: vale lo que dice la mayoría (más de la mitad FUNCIONA → FUNCIONA;
    si no, el veredicto más repetido y, en empate, el peor), con la mediana de minutos."""
    grupos = collections.defaultdict(list)
    for r in filas:
        grupos[r["mision"]].append(r)
    peor = {"FALLA": 2, "PARCIAL": 1}
    salida = {}
    for k, rs in grupos.items():
        vs = [veredicto(r["termina"], r["juez_ok"], r.get("traceback", False)) for r in rs]
        v = "FUNCIONA" if vs.count("FUNCIONA") * 2 > len(vs) else max({x for x in vs if x != "FUNCIONA"}, key=lambda x: (vs.count(x), peor[x]))
        salida[k] = {"v": v, "min": statistics.median(r["min"] for r in rs), "traceback": any(r.get("traceback") for r in rs), "n": len(rs)}
    return salida


def puerta(nuevo: list[dict], base: list[dict]) -> tuple[str, list[str]]:
    """Puerta de entrada de un modelo, una versión de llama.cpp o una mejora del motor (precedencia de arriba abajo):
    RECHAZAR si FUNCIONA baja o hay traceback; REPETIR si alguna misión cae de FUNCIONA a PARCIAL/FALLA (con n = 1 es ruido probable);
    ADOPTAR si no hay caídas y FUNCIONA sube o, con el mismo FUNCIONA, los minutos de las misiones FUNCIONA en las dos bajan a 80 % o menos;
    NO ADOPTAR en otro caso. Hacen falta las 12 misiones en las dos tandas."""
    pn, pb = _por_mision(nuevo), _por_mision(base)
    falta = [k for k in M.MISIONES if k not in pn or k not in pb]
    if falta:
        return "SIN VEREDICTO", [f"faltan misiones en una de las tandas: {', '.join(falta)} (hacen falta las {len(M.MISIONES)})"]
    fn = sum(pn[k]["v"] == "FUNCIONA" for k in M.MISIONES)
    fb = sum(pb[k]["v"] == "FUNCIONA" for k in M.MISIONES)
    razones = [f"FUNCIONA: base {fb} → nuevo {fn}"] + [f"{k}: {pb[k]['v']} → {pn[k]['v']}" for k in M.MISIONES if pb[k]["v"] != pn[k]["v"]]
    tracebacks = [k for k in M.MISIONES if pn[k]["traceback"]]
    if fn < fb or tracebacks:
        return "RECHAZAR", razones + ([f"traceback en: {', '.join(tracebacks)}"] if tracebacks else [])
    caidas = [k for k in M.MISIONES if pb[k]["v"] == "FUNCIONA" and pn[k]["v"] != "FUNCIONA"]
    if caidas:
        return "REPETIR", razones + [f"repetir con --rep 2 y --rep 3: {' '.join(caidas)} (decide la mayoría; añadir las filas al .jsonl nuevo)"]
    if fn > fb:
        return "ADOPTAR", razones + ["FUNCIONA sube y ninguna misión cae"]
    ambas = [k for k in M.MISIONES if pb[k]["v"] == pn[k]["v"] == "FUNCIONA"]
    tb, tn = sum(pb[k]["min"] for k in ambas), sum(pn[k]["min"] for k in ambas)
    razones.append(f"minutos de las {len(ambas)} misiones FUNCIONA en las dos: base {tb:.1f} → nuevo {tn:.1f}")
    if tb and tn <= 0.8 * tb + 1e-9:
        return "ADOPTAR", razones + [f"mismo FUNCIONA y {tn / tb:.0%} del tiempo"]
    return "NO ADOPTAR", razones + ["sin mejora: lo nuevo no compensa el cambio"]


def cargar_modelo(modelo: str, motor: Path) -> None:
    M.ejecutar([str(M.PY), "-m", "agente.modelo", "descargar"], motor, 120)
    usada = int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, check=False).stdout.split()[0])
    if usada > 600:
        sys.exit(f"GPU ocupada ({usada} MiB) tras descargar: paro")
    _, out = M.ejecutar([str(M.PY), "-m", "agente.modelo", "cargar", "--modelo", modelo], motor, 600)
    print(out[-400:], flush=True)
    sys.path.insert(0, str(motor))
    from agente import config, llm
    _, cargado, ctx = llm.detectar(config.cargar())
    if not cargado or modelo.split("-")[0] not in cargado.lower():
        sys.exit(f"No quedó cargado {modelo} (cargado: {cargado})")
    print(f"Modelo cargado: {cargado} contexto={ctx}", flush=True)


def correr_agente(orden: list[str], tope: int) -> tuple[str, str]:
    """Corre el agente y devuelve (texto, parada). La salida va a archivos, no a tuberías: si la misión deja un proceso vivo
    (una ventana, un servidor), este hereda la tubería y el banco esperaría a que acabe (m4260: 5 h bloqueado). Al cortar o
    terminar se matan los procesos que cuelgan del agente."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:  # un proceso vivo puede tener aún los archivos abiertos
        fo, fe = Path(t, "o.txt"), Path(t, "e.txt")
        with fo.open("wb") as so, fe.open("wb") as se:
            p = subprocess.Popen(orden, cwd=M.MOTOR, env=M.ENV, stdin=subprocess.DEVNULL, stdout=so, stderr=se)
            parada = ""
            try:
                p.wait(timeout=tope * 60)
            except subprocess.TimeoutExpired:
                parada = f"cortada a los {tope} min"
            finally:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
                else:
                    p.kill()
                p.wait()
        salida_o, salida_e = (f.read_text(encoding="utf-8", errors="replace") for f in (fo, fe))
    if parada:
        return salida_o + f"\n[CORTADA a los {tope} min]", parada
    return salida_o + "\n" + salida_e[-3000:], ""


def preparar_perfil(archivo: Path) -> str:
    """Copia el perfil a una carpeta del banco y se la pasa al motor (AGENTE_PERFILES); no toca el motor ni el perfil real."""
    if not archivo.is_file() or archivo.suffix != ".json" or not archivo.stem.replace("_", "").replace("-", "").replace(".", "").isalnum():
        sys.exit(f"--perfil necesita un archivo <arquitectura>.json que exista: {archivo}")
    carpeta = Path(tempfile.mkdtemp(prefix="bench_perfil_"))  # propia de esta corrida: nada de otras pruebas
    shutil.copyfile(archivo, carpeta / archivo.name)
    M.ENV["AGENTE_PERFILES"] = str(carpeta)
    return archivo.name


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("claves", nargs="*", help="misiones a correr (por defecto, las 12)")
    ap.add_argument("--motor", type=Path, default=REPO / "motor")
    ap.add_argument("--modelo", default=MODELO)
    ap.add_argument("--salida", type=Path, default=REPO.parent / "aura-bench", help="carpeta de las misiones y de los resultados")
    ap.add_argument("--prefijo", default="bench", help="las carpetas se llaman <prefijo>_<misión>[_r<N>]")
    ap.add_argument("--rep", help="número de repetición (sufijo _rN de las carpetas)")
    ap.add_argument("--resume", action="store_true", help="salta las misiones ya anotadas en <prefijo>.jsonl")
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--rejuzgar", action="store_true")
    ap.add_argument("--sin-cargar", action="store_true", help="no cargar el modelo: ya está cargado")
    ap.add_argument("--resumen", type=Path)
    ap.add_argument("--puerta", type=Path, help="NUEVO.jsonl: ¿se adopta el modelo, el llama.cpp o la mejora? (con --contra BASE.jsonl)")
    ap.add_argument("--contra", type=Path)
    ap.add_argument("--perfil", type=Path, help="ARQUITECTURA.json: prueba ese perfil de modelo sin tocar el motor (se anota en cada resultado)")
    a = ap.parse_args()
    if a.puerta:
        if not a.contra:
            sys.exit("--puerta necesita --contra BASE.jsonl (la tanda de la que se parte)")
        veredicto_puerta, razones = puerta(leer(a.puerta), leer(a.contra))
        print(f"Puerta: {veredicto_puerta}")
        return print("\n".join(f"  - {r}" for r in razones))
    if a.resumen:
        return resumen(a.resumen, a.contra)
    claves = a.claves or list(M.MISIONES)
    desconocidas = [k for k in claves if k not in M.MISIONES]
    if desconocidas:
        sys.exit(f"Misiones desconocidas: {desconocidas}. Las hay: {', '.join(M.MISIONES)}")
    salida = a.salida.resolve()
    base = Path(tempfile.mkdtemp(prefix="bench_seco_")) if a.seco or a.rejuzgar else None  # sin tocar la carpeta de resultados
    M.iniciar(a.motor, base / "tmp" if base else salida / "tmp")
    perfil_usado = preparar_perfil(a.perfil) if a.perfil else None
    resultados = salida / f"{a.prefijo}.jsonl"
    nombre = lambda k: salida / (f"{a.prefijo}_{k}" + (f"_r{a.rep}" if a.rep else ""))
    if a.resume and resultados.exists():
        hechas = {r["mision"] for r in leer(resultados)}
        claves = [k for k in claves if k not in hechas]
    if base:
        for k in claves:
            tope, mandato, fx, juez = M.MISIONES[k]
            nuevo = base / k
            nuevo.mkdir()
            ctx = fx(nuevo)  # el contexto del juez (totales esperados, hashes, imágenes previas) sale del fixture
            if a.rejuzgar:
                c = nombre(k)
                if not c.is_dir():
                    print(f"{k}: no existe {c}", flush=True)
                    continue
            else:
                c = nuevo
                if k in SIN_JUEZ_EN_SECO:
                    print(f"{k}: fixture ok {sorted(p.name for p in c.iterdir())} (el juez no se ejecuta en seco)", flush=True)
                    continue
            try:
                ok, det = juez(c, ctx)
            except Exception as e:
                ok, det = False, f"el juez falló: {type(e).__name__}: {e}"
            print(f"{k}: juez -> {ok}: {det[:140]}", flush=True)
        return None
    assert (M.MOTOR / "agente" / "bucle.py").exists(), M.MOTOR
    for k in claves:
        if nombre(k).exists() and any(nombre(k).iterdir()):
            sys.exit(f"No está vacía: {nombre(k)}")
    salida.mkdir(parents=True, exist_ok=True)
    if not a.sin_cargar:
        cargar_modelo(a.modelo, M.MOTOR)
    for k in claves:
        tope, mandato, fx, juez = M.MISIONES[k]
        c = nombre(k)
        c.mkdir(parents=True, exist_ok=True)
        try:
            ctx = fx(c)
        except Exception as e:
            print(f"{k}: fallo al crear el fixture: {e}", flush=True)
            continue
        print(f"### {k} (tope {tope} min) {time.strftime('%H:%M:%S')}", flush=True)
        t0, parada = time.time(), ""
        texto, parada = correr_agente([str(M.PY), "-m", "agente", str(c), "--tarea", mandato, "--modelo", a.modelo], tope)
        (salida / f"{c.name}_salida.txt").write_text(texto, encoding="utf-8")
        res = {"mision": k, "min": round((time.time() - t0) / 60, 1), "parada": parada} | metricas(c, texto)
        if perfil_usado:
            res["perfil"] = perfil_usado
        try:
            ok, det = juez(c, ctx)
        except Exception as e:
            ok, det = False, f"el juez falló: {type(e).__name__}: {e}"
        res |= {"juez_ok": ok, "juez": det, "veredicto": veredicto(res["termina"], ok, res["traceback"])}
        if k == "docker_app":
            res["imagenes_nuevas"] = len(set(M.ejecutar(["docker", "images", "-q"], c, 60)[1].split()) - set(ctx["imagenes_antes"]))
        print(json.dumps(res, ensure_ascii=False), flush=True)
        with resultados.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, ensure_ascii=False) + "\n")
    print(f"HECHO ({a.modelo} queda cargado)", flush=True)
    return resumen(resultados)


if __name__ == "__main__":
    main()
