"""ver_pantalla: captura la interfaz del proyecto (página web en Edge sin ventana o juego pygame sin ventana) y, si el
modelo cargado acepta imágenes, le pide que diga si se ve bien. Las comprobaciones automáticas (texto cortado, elementos
fuera de pantalla, texto sobre fondo cargado, pantalla en negro o de un solo color) se hacen siempre."""
import base64
import json
import os
import re
import shutil
import threading
import urllib.parse
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

from . import app_tauri, config, ecosistemas, llm
from .cuentas_web import con_que_entrar, cuentas_de_la_base
from .estilo_web import sin_formato
from .proteccion import entorno_protegido
from .proyecto import archivos, cola, correr_texto, ignorado, relativa
from .recorrido_web import BOTON_ENTRAR, FRENO_ENTRAR, LOGIN_RUTA, entrar_con_navegador
from .verificacion import (
    SIN_COPIA,
    SONDA_PYGAME,
    Silencioso,
    accesos_del_proyecto,
    canal_navegador,
    copia_de_trabajo,
    entrada_python,
    importa,
    sin_copia,
)

LOCALES = {"localhost", "127.0.0.1", "::1"}
# Probado con Qwen3.6 (Q3 + mmproj F16) en capturas reales, 3-4 muestras: una lista de comprobación con razonamiento
# no juzga mejor (o deja pasar el título tapado por figuras 3D o marca como fallo el arte 3D que sale por el borde)
# y tarda 20-35 s en vez de 6-7 s. Se queda el prompt directo.
PROMPT = ("Eres un revisor de interfaces. La imagen es una captura de {que}. Di si la interfaz se ve bien. Busca: texto "
          "cortado, solapado o ilegible; elementos fuera de pantalla o recortados; pantalla en negro o vacía; elementos "
          "descolocados o sin estilo.{extra}\nResponde en español. Primera línea exactamente 'VISUAL: OK' o "
          "'VISUAL: PROBLEMAS'; después, como mucho 6 viñetas concretas (qué falla y dónde).")

JS_PROBLEMAS = """() => {
  const W = innerWidth, out = [];
  const nombre = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '');
  const ancho = (document.scrollingElement || document.documentElement).scrollWidth - W;
  if (ancho > 2) out.push(`la página es ${ancho}px más ancha que la ventana (scroll horizontal)`);
  for (const e of document.body.querySelectorAll('*')) {
    if (out.length >= 8) break;
    const r = e.getBoundingClientRect(), s = getComputedStyle(e), txt = e.children.length ? '' : e.textContent.trim();
    if (!r.width || !r.height || s.visibility === 'hidden' || !txt) continue;
    const parcial = (r.left < -2 && r.right > 2) || (r.left < W - 2 && r.right > W + 2);
    if ((r.right > W + 2 || r.left < -2) && (ancho > 2 || parcial))  // del todo fuera y sin scroll = panel cerrado
      out.push(`${nombre(e)} "${txt.slice(0, 40)}" se sale de la pantalla (x ${Math.round(r.left)}..${Math.round(r.right)} de ${W})`);
    else if (/hidden|clip/.test(s.overflow + s.overflowX + s.overflowY) &&
             (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 1))
      out.push(`texto cortado en ${nombre(e)}: "${txt.slice(0, 40)}"`);
  }
  if (!document.body.innerText.trim() && !document.querySelector('canvas,img,svg,video'))
    out.push('la página está en blanco (sin texto ni imágenes)');
  return out;
}"""
JS_PIXELES = """async (b64) => {
  const img = new Image(); img.src = 'data:image/png;base64,' + b64; await img.decode();
  const c = document.createElement('canvas'); c.width = 32; c.height = 24;
  const x = c.getContext('2d'); x.imageSmoothingQuality = 'high'; x.drawImage(img, 0, 0, 32, 24);
  const d = x.getImageData(0, 0, 32, 24).data, s = new Set(); let suma = 0;
  for (let i = 0; i < d.length; i += 4) { s.add(d[i] + ',' + d[i + 1] + ',' + d[i + 2]); suma += d[i] + d[i + 1] + d[i + 2]; }
  return {colores: s.size, brillo: Math.round(suma / (d.length / 4 * 3))};
}"""
# Texto sobre fondo cargado (sin modelo). Se congela la página (requestAnimationFrame en cola, animaciones CSS y vídeos
# en pausa) y se hacen 3 capturas del mismo instante: normal, texto magenta (dónde caen las letras) y texto transparente
# (lo que hay detrás). Por palabra se mide qué parte de sus letras se confunde con lo que tiene detrás, cuántos bordes
# (líneas, aristas) hay detrás de ellas y qué parte de lo de detrás se aparta del color mayoritario (una figura).
JS_CONGELAR = """(congelar) => {
  const w = window;
  if (congelar) {
    if (!w.__sondaRAF) { w.__sondaRAF = w.requestAnimationFrame; w.__sondaCola = []; }
    w.requestAnimationFrame = cb => (w.__sondaCola.push(cb), 0);
    w.__sondaAnim = document.getAnimations().filter(a => a.playState === 'running');
    w.__sondaVid = [...document.querySelectorAll('video')].filter(v => !v.paused);
    w.__sondaAnim.forEach(a => a.pause());
    w.__sondaVid.forEach(v => v.pause());
    return new Promise(r => setTimeout(r, 120));  // que termine y se pinte el fotograma en curso
  }
  w.requestAnimationFrame = w.__sondaRAF;
  w.__sondaCola.splice(0).forEach(cb => w.__sondaRAF.call(w, cb));
  w.__sondaAnim.forEach(a => a.play());
  w.__sondaVid.forEach(v => v.play().catch(() => {}));
}"""
JS_TEXTOS = """() => {
  const W = innerWidth, H = innerHeight, vistos = new Set(), out = [];
  const caja = r => [Math.max(0, Math.floor(r.left)), Math.max(0, Math.floor(r.top)),
                     Math.min(W, Math.ceil(r.right)), Math.min(H, Math.ceil(r.bottom))];
  const tenue = e => {  // texto decorativo casi transparente: no es un fallo que se confunda con el fondo
    const s = getComputedStyle(e), c = /text/.test(s.webkitBackgroundClip + s.backgroundClip) ? '' : s.webkitTextFillColor;
    let a = +((c.match(/[\\d.]+/g) || [])[3] ?? 1);
    for (let p = e; p; p = p.parentElement) a *= +getComputedStyle(p).opacity;
    return a < 0.6 || e.closest('[aria-hidden=true]');
  };
  for (const e of document.body.querySelectorAll('*')) {
    if (out.length >= 30) break;
    if (![...e.childNodes].some(n => n.nodeType === 3 && /[\\p{L}\\p{N}]/u.test(n.textContent))) continue;
    const duenio = e.closest('h1,h2,h3,button,a,[role=button],summary') || (parseFloat(getComputedStyle(e).fontSize) >= 20 ? e : null);
    if (!duenio || vistos.has(duenio) || tenue(e)) continue;
    vistos.add(duenio);
    const palabras = [], debajo = new Set(), rec = document.createTreeWalker(duenio, NodeFilter.SHOW_TEXT);
    for (let n; (n = rec.nextNode()) && palabras.length < 40;)
      for (const m of n.textContent.matchAll(/\\S+/g)) {
        if (!/[\\p{L}\\p{N}]/u.test(m[0])) continue;
        const rg = document.createRange(); rg.setStart(n, m.index); rg.setEnd(n, m.index + m[0].length);
        const c = caja(rg.getBoundingClientRect());
        if (c[2] - c[0] < 4 || c[3] - c[1] < 4) continue;
        palabras.push({t: m[0], caja: c});
        const pila = document.elementsFromPoint((c[0] + c[2]) / 2, (c[1] + c[3]) / 2);
        for (const q of pila.slice(pila.findIndex(q => duenio.contains(q)) + 1))
          if (/^(canvas|img|video|svg)$/i.test(q.tagName)) debajo.add(q.tagName.toLowerCase());
      }
    if (palabras.length) out.push({texto: duenio.textContent.trim().replace(/\\s+/g, ' ').slice(0, 60), debajo: [...debajo], palabras});
  }
  return out;
}"""
JS_TINTAR = """(modo) => {
  let st = document.getElementById('__sonda_txt');
  if (!st) { st = document.createElement('style'); st.id = '__sonda_txt'; document.head.appendChild(st); }
  const c = modo === 'magenta' ? '#f0f' : 'transparent';
  st.textContent = modo ? `*, *::before, *::after, ::placeholder { color: ${c} !important; -webkit-text-fill-color: ${c} !important;
    text-shadow: none !important; text-decoration-color: ${c} !important; transition: none !important; }` : '';
  for (const e of document.body.querySelectorAll('*')) {
    const s = getComputedStyle(e), en = e.style, previo = e.dataset.sondaClip;
    if (modo && /text/.test(s.webkitBackgroundClip + s.backgroundClip)) {  // texto con degradado: el fondo es la letra
      if (previo === undefined)
        e.dataset.sondaClip = en.getPropertyPriority('background-image') + '|' + en.getPropertyValue('background-image');
      en.setProperty('background-image', 'none', 'important');
    } else if (!modo && previo !== undefined) {  // deja el estilo en línea como estaba
      const i = previo.indexOf('|'), valor = previo.slice(i + 1);
      if (valor) en.setProperty('background-image', valor, previo.slice(0, i)); else en.removeProperty('background-image');
      delete e.dataset.sondaClip;
    }
  }
  return new Promise(r => setTimeout(r, 50));
}"""
JS_FONDO = """async ([imgs, textos]) => {
  const leer = async s => { const i = new Image(); i.src = 'data:image/png;base64,' + s; await i.decode();
    const c = document.createElement('canvas'); c.width = i.width; c.height = i.height;
    const x = c.getContext('2d'); x.drawImage(i, 0, 0); return x.getImageData(0, 0, i.width, i.height); };
  const datos = await Promise.all(imgs.map(s => s && leer(s))), W = datos[0].width;
  const [A, M, B, B2] = datos.map(d => d && d.data);
  const Y = (d, i) => 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
  const lin = v => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  const L = (d, i) => 0.2126 * lin(d[i]) + 0.7152 * lin(d[i + 1]) + 0.0722 * lin(d[i + 2]);
  const pct = (v, p) => v.length ? v[Math.floor(p * (v.length - 1))] : 0;
  const medir = ([x0, y0, x1, y1]) => {
    const w = x1 - x0, h = y1 - y0, alfa = new Float32Array(w * h), fila = new Uint8Array(w * h), zona = new Uint8Array(w * h);
    const px = k => ((y0 + (k / w | 0)) * W + x0 + k % w) * 4;
    let movido = 0;
    for (let k = 0; k < w * h; k++) {  // cobertura de la letra: M = alfa * magenta + (1 - alfa) * B
      const i = px(k); let den = 0, a = 0;
      for (const [c, v] of [[0, 255], [1, 0], [2, 255]])
        if (Math.abs(v - B[i + c]) > Math.abs(den)) { den = v - B[i + c]; a = (M[i + c] - B[i + c]) / den; }
      alfa[k] = Math.abs(den) < 60 ? 0 : Math.max(0, Math.min(1, a));
      if (B2 && Math.abs(B[i] - B2[i]) + Math.abs(B[i + 1] - B2[i + 1]) + Math.abs(B[i + 2] - B2[i + 2]) > 30) movido++;
    }
    for (let k = 0; k < w * h; k++) { const x = k % w;  // zona = letras + 2 px alrededor
      for (let d = -2; d <= 2; d++) if (x + d >= 0 && x + d < w && alfa[k + d] > 0.3) { fila[k] = 1; break; } }
    for (let k = 0; k < w * h; k++)
      for (let d = -2; d <= 2; d++) { const j = k + d * w; if (j >= 0 && j < w * h && fila[j]) { zona[k] = 1; break; } }
    const yt = [], yf = [], yz = [];  // luminancia de la letra, de lo que la rodea y de todo lo que hay detrás
    for (let k = 0; k < w * h; k++) {
      if (!zona[k]) continue;
      const i = px(k); yz.push(Y(B, i));
      if (alfa[k] > 0.7) yt.push(Y(A, i)); else yf.push(Y(B, i));
    }
    [yt, yf, yz].forEach(v => v.sort((a, b) => a - b));
    const delta = Math.max(40, Math.abs(pct(yt, 0.5) - pct(yf, 0.5))), umbral = Math.max(24, 0.3 * delta);
    const base = [0, 1, 2].map(c => { const v = []; for (let k = 0; k < w * h; k++) if (zona[k]) v.push(B[px(k) + c]);
                                      return pct(v.sort((a, b) => a - b), 0.5); });  // color mayoritario detrás
    let nucleo = 0, mezcla = 0, n = 0, bordes = 0, cubierta = 0;
    for (let k = 0; k < w * h; k++) {
      const i = px(k);
      if (alfa[k] > 0.7) { nucleo++; const la = L(A, i), lb = L(B, i);
        if ((Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05) < 1.8) mezcla++; }  // la letra no destaca de lo de detrás
      if (!zona[k] || k % w === w - 1 || k >= w * (h - 1)) continue;
      n++; const yb = Y(B, i);
      if (Math.abs(Y(B, i + 4) - yb) + Math.abs(Y(B, i + W * 4) - yb) > umbral) bordes++;
      if (Math.hypot(B[i] - base[0], B[i + 1] - base[1], B[i + 2] - base[2]) > Math.max(40, 0.35 * delta)) cubierta++;
    }
    return {nucleo, mezcla: nucleo ? mezcla / nucleo : 0, bordes: n ? bordes / n : 0, cubierta: n ? cubierta / n : 0,
            rango: Math.round(pct(yz, 0.95) - pct(yz, 0.05)), movido: movido / (w * h)};
  };
  return textos.map(t => ({...t, palabras: t.palabras.map(p => ({t: p.t, ...medir(p.caja)}))}));
}"""
# Palabra mal: >= 20 % de sus letras no destaca de lo que tiene detrás, >= 15 % de bordes detrás o, con un canvas o svg
# detrás (figuras dibujadas; una foto o un vídeo de fondo suelen ser a propósito), >= 25 % de lo de detrás distinto del
# color mayoritario: una figura tapa parte de la palabra.
CONFUNDIDA, CARGADA, CUBIERTA = 0.2, 0.15, 0.25
INSTANTES = 4  # con canvas o vídeo detrás del texto la escena se mueve: se mira en varios instantes (cada 0,6 s)


def _pixeles(d: dict) -> list[str]:
    """d = {colores, brillo} de la captura reducida a 32x24."""
    if d["colores"] <= 2 and d["brillo"] < 12:
        return ["la pantalla está en NEGRO (o casi): no se ve nada dibujado"]
    if d["colores"] == 1:
        return ["la pantalla es de un solo color: no se ve nada dibujado"]
    return []


def _juzgar_fondo(instantes: list[list[dict]]) -> tuple[list[str], int]:
    """instantes: lo que mide JS_FONDO en cada instante. Devuelve (problemas, índice del instante con más palabras mal).
    No cuenta palabras con pocas letras visibles, sobre un fondo liso (eso sería poco contraste, no fondo cargado) ni
    con el fondo aún moviéndose entre dos capturas del mismo instante (no se pudo congelar)."""
    malos, peso = {}, [0] * len(instantes)
    for k, textos in enumerate(instantes):
        for t in textos:
            ok = [p for p in t["palabras"] if p["nucleo"] >= 40 and p["rango"] >= 20 and p["movido"] <= 0.02]
            conf = [p["t"] for p in ok if p["mezcla"] >= CONFUNDIDA]
            carg = [p["t"] for p in ok if p["bordes"] >= CARGADA]
            tap = [p["t"] for p in ok if p["cubierta"] >= CUBIERTA] if {"canvas", "svg"} & set(t["debajo"]) else []
            if not conf and not carg and not tap:
                continue
            m = malos.setdefault(t["texto"], {"debajo": t["debajo"], "veces": 0, "conf": [], "carg": [], "tap": []})
            m["veces"] += 1
            for clave, lista in (("conf", conf), ("carg", carg), ("tap", tap)):
                m[clave] += [x for x in lista if x not in m[clave]]
            peso[k] += len(conf) + len(carg) + len(tap)
    nombres = {"canvas": "canvas", "img": "imagen", "video": "vídeo", "svg": "svg"}
    problemas = []
    for texto, m in list(malos.items())[:4]:
        partes = [" y ".join(nombres[d] for d in m["debajo"]) + " detrás"] if m["debajo"] else []
        tap = [x for x in m["tap"] if x not in m["conf"] + m["carg"]]
        for lista, que in ((m["conf"], "se confunde con el fondo: "), (m["carg"], "líneas/bordes detrás de "),
                           (tap, "figura detrás de ")):
            if lista:
                partes.append(que + ", ".join(f"«{x}»" for x in lista[:4]))
        if len(instantes) > 1:
            partes.append(f"en {m['veces']} de {len(instantes)} instantes: la escena se mueve")
        problemas.append(f"texto sobre fondo cargado: «{texto}» ({'; '.join(partes)})")
    return problemas, max(range(len(peso)), key=peso.__getitem__)


def _fondo_cargado(pag, aux) -> tuple[bytes, list[str]]:
    """Captura la página congelada y busca texto sobre fondo cargado. Si hay canvas o vídeo detrás de algún texto,
    repite en varios instantes. Devuelve (captura del peor instante o, si todo está bien, del primero; problemas)."""
    capturas, instantes, n = [], [], 1
    while len(instantes) < n:
        if instantes:
            pag.wait_for_timeout(600)
        pag.evaluate(JS_CONGELAR, True)
        a = pag.screenshot()
        if capturas and a == capturas[-1]:  # nada se mueve: más instantes darían lo mismo
            pag.evaluate(JS_CONGELAR, False)
            break
        textos = pag.evaluate(JS_TEXTOS)
        pag.evaluate(JS_TINTAR, "magenta")
        m = pag.screenshot()
        pag.evaluate(JS_TINTAR, "transparente")
        b = pag.screenshot()
        pag.wait_for_timeout(100)
        b2 = pag.screenshot()
        pag.evaluate(JS_TINTAR, "")
        pag.evaluate(JS_CONGELAR, False)
        imgs = [base64.b64encode(x).decode() for x in (a, m, b)] + [None if b2 == b else base64.b64encode(b2).decode()]
        capturas.append(a)
        instantes.append(aux.evaluate(JS_FONDO, [imgs, textos]) if textos else [])
        if any({"canvas", "video"} & set(t["debajo"]) for t in textos):
            n = INSTANTES
    problemas, peor = _juzgar_fondo(instantes)
    return capturas[peor], problemas


class Captura(list):
    """Los problemas de una captura web y, además, qué página se vio de verdad.

    La panadería (4.13.67) pidió / dos veces: la web llevó al login, el login estaba bien y el informe dijo «OK en /». El
    panel, que salía sin formato, no lo miró nadie."""
    llegada = ""  # la dirección en la que quedó el navegador
    pide_entrar = False  # se pidió otra página y salió la de entrar
    cerrada = False  # 401, 403 o llevó a otra página: puede ser de otro rol


def _pide_entrar(pag, pedida: str) -> bool:
    """¿La web contestó con la pantalla de entrar en vez de con la página pedida?"""
    ruta = urllib.parse.urlparse(pedida).path.rstrip("/")
    if LOGIN_RUTA.search(ruta) or pag.locator("input[type=password]:visible").count() != 1:
        return False
    if urllib.parse.urlparse(pag.url).path.rstrip("/") != ruta:
        return True
    # misma dirección: o la pantalla de entrar sale ahí mismo, o es la ficha de un usuario (más campos y otro botón)
    otros = pag.locator("input:not([type=password]):not([type=checkbox]):not([type=hidden]):not([type=submit]):visible").count()
    botones = pag.locator("button:visible, input[type=submit]:visible").evaluate_all("bs => bs.map(b => b.innerText || b.value)")
    return otros == 1 and any(BOTON_ENTRAR.search(b) for b in botones)


def _cerrada(pag, pedida: str, estado: int) -> bool:
    """¿No se abrió la página pedida con esta sesión? Que la de inicio lleve al panel es lo normal."""
    ruta = urllib.parse.urlparse(pedida).path.rstrip("/")
    return estado in (401, 403) or bool(ruta and not LOGIN_RUTA.search(ruta)
                                        and urllib.parse.urlparse(pag.url).path.rstrip("/") != ruta)


def capturar_web(raiz: Path, objetivo: str, png: Path, espera: float, sesion: Path | None = None) -> list[str]:
    """objetivo: URL local o ruta relativa de un .html (se sirve la carpeta del proyecto). Devuelve los problemas.

    sesion: archivo con las cookies del navegador. Cada captura abría un navegador nuevo y la sesión se perdía: una
    misión capturó /login/admin y luego /agenda, que salía como la pantalla de entrar. Se cargan y se guardan."""
    from playwright.sync_api import sync_playwright
    servidor = None
    if not objetivo.startswith(("http://", "https://")):
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), partial(Silencioso, directory=str(raiz)))
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        objetivo = f"http://127.0.0.1:{servidor.server_port}/{urllib.parse.quote(objetivo.replace(chr(92), '/'))}"
    try:
        with sync_playwright() as p:
            nav = canal_navegador(p)
            if nav is None:
                raise RuntimeError("no se pudo abrir Edge/Chrome sin ventana")
            try:
                previa = str(sesion) if sesion and sesion.is_file() else None
                vista = {"width": 1024, "height": 768}
                try:
                    contexto = nav.new_context(viewport=vista, storage_state=previa)
                except Exception:  # lo que hay no es una sesión del navegador (m4214): se empieza sin ella
                    contexto = nav.new_context(viewport=vista)
                pag = contexto.new_page()
                errores = []
                pag.on("pageerror", lambda e: errores.append(f"excepción JS: {str(e)[:160]}"))
                hojas = []
                pag.on("response", lambda r: hojas.append(f"la hoja de estilos {urllib.parse.urlparse(r.url).path} no carga "
                                                          f"({r.status}): la página sale sin formato")
                       if r.status >= 400 and r.request.resource_type == "stylesheet" else None)
                r = pag.goto(objetivo, wait_until="load", timeout=20000)
                estado = r.status if r else 200
                pag.wait_for_timeout(int(espera * 1000))
                aux = nav.new_page()
                datos, fondo = _fondo_cargado(pag, aux)
                png.write_bytes(datos)
                roto = ([f"la página contesta con un error del servidor ({estado})"] if estado >= 500 else
                        ["esa página no existe en la web (404)"] if estado == 404 else [])
                problemas = Captura(roto + hojas[:2] + sin_formato(pag) + pag.evaluate(JS_PROBLEMAS) + fondo + errores[:2])
                problemas.llegada, problemas.pide_entrar = pag.url, servidor is None and _pide_entrar(pag, objetivo)
                problemas.cerrada = servidor is None and _cerrada(pag, objetivo, estado)
                if sesion is not None:
                    try:
                        contexto.storage_state(path=str(sesion))
                    except OSError:  # una carpeta con ese nombre, traída con el proyecto: la captura vale igual
                        pass
                problemas.extend(_pixeles(aux.evaluate(JS_PIXELES, base64.b64encode(datos).decode())))
                return problemas
            finally:
                nav.close()
    finally:
        if servidor:
            servidor.shutdown()
            servidor.server_close()


MAX_INTENTOS, MAX_POR_USUARIO = 5, 2  # la base es la de verdad: equivocarse más bloquea la cuenta en muchos sistemas
MANDA = re.compile(r"(?i)admin|due[ñn]|propiet|gerent|jefe|super")


def cuentas_para_mirar(raiz: Path) -> list[tuple[str, str, str]]:
    """(usuario, contraseña, rol) de las cuentas de ejemplo del proyecto, primero la que más pantallas ve."""
    accesos = accesos_del_proyecto(raiz)
    por_rol = con_que_entrar(cuentas_de_la_base(raiz), accesos, set())
    de_la_base = [(c, rol) for rol, cuentas in sorted(por_rol.items(), key=lambda r: not MANDA.search(r[0])) for c in cuentas]
    todas = [(u, k, rol) for i in range(MAX_POR_USUARIO) for c, rol in de_la_base for u, k in c["pares"][i:i + 1]]
    if not any(MANDA.search(f"{rol} {u}") for u, _, rol in todas):  # la base no tiene (o no se puede leer) a quien manda:
        todas += [(u, k, "") for u, k in sorted(accesos, key=lambda a: not MANDA.search(a[0]))  # lo que diga el proyecto
                  if not todas or MANDA.search(u)]
    pares, veces = [], {}
    for u, k, rol in todas:
        if veces.get(u, 0) < MAX_POR_USUARIO:
            veces[u] = veces.get(u, 0) + 1
            pares.append((u, k, rol))
    freno = any(FRENO_ENTRAR.search(p.read_text(encoding="utf-8", errors="ignore")) for p in archivos(raiz, ".py"))
    return pares[:2 if freno else MAX_INTENTOS]


def _de_otro_rol(cuentas: list[tuple[str, str, str]], dentro: tuple[str, str], no_entran: set) -> list[tuple[str, str, str]]:
    """Una cuenta por cada rol distinto del que ya está dentro, sin las contraseñas que ya fallaron."""
    por_rol: dict[str, tuple[str, str, str]] = {}
    for u, k, rol in cuentas:
        if u != dentro[0] and (not rol or rol != dentro[1]) and (u, k) not in no_entran:
            por_rol.setdefault(rol or u, (u, k, rol))
    return list(por_rol.values())


def iniciar_sesion(objetivo: str, sesion: Path, cuentas: list[tuple[str, str, str]], otra: bool = False,
                   no_entran: set | None = None) -> tuple[str, str] | None:
    """Entra en la web con la primera cuenta que abre la página pedida y deja su sesión en el archivo. (usuario, rol) o None.
    Si entra alguna pero ninguna la abre, vale la primera; con otra=True (ya había sesión) no se cambia por nada."""
    from playwright.sync_api import Error, sync_playwright
    entro = None
    with sync_playwright() as p:
        nav = canal_navegador(p)
        if nav is None:
            return None
        try:
            for usuario, clave, rol in cuentas:
                contexto = nav.new_context(viewport={"width": 1024, "height": 768})
                try:
                    pag = contexto.new_page()
                    entrar_con_navegador(pag, objetivo, usuario, clave)
                    r = pag.goto(objetivo, wait_until="load", timeout=20000)
                    pag.wait_for_timeout(500)
                    if _pide_entrar(pag, objetivo):
                        if no_entran is not None:
                            no_entran.add((usuario, clave))
                        continue
                    abre = not _cerrada(pag, objetivo, r.status if r else 200)
                    if abre or not (entro or otra):  # entró, pero puede que esa página sea de otro rol
                        contexto.storage_state(path=str(sesion))
                        entro = (usuario, rol)
                    if abre:
                        break
                except (Error, OSError):
                    continue
                finally:
                    contexto.close()
        finally:
            nav.close()
    return entro


def _pagina_vista(pedida: str, problemas: list[str]) -> str:
    """La dirección que se vio: la pedida, o la otra (sin sus parámetros) si la web llevó a otra."""
    a, b = urllib.parse.urlparse(pedida), urllib.parse.urlparse(getattr(problemas, "llegada", "") or pedida)
    return pedida if a.path.rstrip("/") == b.path.rstrip("/") else f"{b.scheme}://{b.netloc}{b.path}"


def capturar_pygame(entrada: Path, python: str, png: Path, espera: float, raiz: Path) -> list[str]:
    """Juega sin ventana con la sonda (teclas aleatorias, reloj acelerado) y guarda la última pantalla. Sobre una copia
    del proyecto: el juego puede guardar partidas o escribir en sus datos (m4325)."""
    with copia_de_trabajo(raiz) as copia:
        if copia is None:
            raise RuntimeError(SIN_COPIA)
        destino = copia / entrada.resolve().relative_to(raiz.resolve())
        foto = copia / ".agente_captura.png"
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                   SONDA_CAPTURA=str(foto), SONDA_SEMILLA="1")
        codigo, salida = correr_texto([python, str(SONDA_PYGAME), str(destino), str(espera)], destino.parent, espera + 25,
                                      entorno_protegido(str(copia), str(raiz), env))
        salida = sin_copia(salida, copia)
        if foto.is_file():
            shutil.move(foto, png)
    m = re.search(r"^SONDA (\{.*\})$", salida, re.MULTILINE)
    if not m:
        if "No module named 'pygame'" in salida:
            raise RuntimeError("pygame no está instalado en el entorno del proyecto (.venv)")
        raise RuntimeError("el juego no se cierra al recibir QUIT" if codigo is None else f"el juego no arrancó:\n    {cola(salida)}")
    d = json.loads(m.group(1))
    cap = d.get("captura") or {}
    if "colores" not in cap:
        raise RuntimeError(cap.get("error") or "el juego no creó ninguna ventana (pygame.display.set_mode)")
    problemas = _pixeles(cap)
    for t in d.get("textos_cortados") or []:
        problemas.append(f"texto cortado por el borde {t['borde']}: '{t['texto']}' en x={t['x']}, y={t['y']} "
                         f"({t['ancho']}x{t['alto']} px; pantalla {cap['ancho']}x{cap['alto']}; cortado en {t['veces']} "
                         f"de {t['de']} dibujados)")
    if d["error"]:
        problemas.append("el juego lanzó una excepción: " + d["error"].strip().splitlines()[-1][:200])
    return problemas


def modelo_vision(cfg: dict | None = None) -> tuple[str | None, str | None, str]:
    """(servidor, modelo, motivo). Si el modelo cargado no ve imágenes: servidor=None y el motivo."""
    try:
        base, modelo, _ = llm.detectar(cfg or config.cargar())
        if not modelo:
            return None, None, "no hay ningún modelo cargado"
        info = next((m for m in llm.listar_modelos(base)
                     if any(i.get("id") == modelo for i in m.get("loaded_instances") or [])), {})
    except llm.ErrorLLM as e:
        return None, None, f"sin conexión con el modelo ({e})"
    if (info.get("capabilities") or {}).get("vision") is False:
        return None, modelo, f"el modelo cargado ({modelo}) no acepta imágenes"
    return base, modelo, ""


def evaluar(png: bytes, que: str, pregunta: str = "", cfg: dict | None = None, mime: str = "image/png") -> tuple[str | None, str]:
    """(respuesta del modelo o None, de dónde sale el juicio). Nunca lanza: sin visión lo dice."""
    base, modelo, motivo = modelo_vision(cfg)
    if not base:
        return None, f"sin visión: {motivo}"
    extra = f" Además: {pregunta.strip()}" if pregunta.strip() else ""
    cuerpo = {"model": modelo, "max_tokens": 700, "temperature": 0.2, "reasoning_effort": "none", "messages": [
        {"role": "user", "content": [
            {"type": "text", "text": PROMPT.format(que=que, extra=extra)},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64," + base64.b64encode(png).decode()}}]}]}
    try:
        r = llm.http_json(f"{base}/v1/chat/completions", cuerpo, timeout=300)
    except llm.ErrorLLM as e:
        if re.search(r"image|imagen|vision", str(e), re.IGNORECASE):
            return None, f"sin visión: el modelo cargado ({modelo}) no acepta imágenes"
        return None, f"sin visión: falló la consulta al modelo: {str(e)[:200]}"
    texto = (((r.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL).strip()
    return (texto, f"revisado por {modelo}") if texto else (None, f"sin visión: {modelo} no respondió")


def _elegir(raiz: Path) -> str:
    """Sin ruta: la página principal o, si es un juego pygame, su archivo de entrada."""
    htmls = sorted(archivos(raiz, ".html", ".htm"), key=lambda p: (p.name != "index.html", len(p.parts)))
    if htmls:
        return relativa(htmls[0], raiz)
    pys = archivos(raiz, ".py")
    if importa(pys, "pygame"):  # la palabra en un comentario no hace de una web un juego
        entrada = entrada_python(raiz, pys)
        return relativa(entrada, raiz) if entrada else ""
    return ""


def _tauri(raiz: Path) -> Path | None:
    """La carpeta con tauri.conf.json (src-tauri) si el proyecto es una app Tauri."""
    return next((p.parent for p in sorted(raiz.rglob("tauri.conf.json")) if not ignorado(p, raiz)), None)


def _es_dev(objetivo: str, d: Path) -> bool:
    """La URL es el devUrl de la app: en un navegador se ve el frontend sin Tauri (sin invoke ni datos)."""
    try:
        dev = (json.loads((d / "tauri.conf.json").read_text(encoding="utf-8")).get("build") or {}).get("devUrl") or ""
    except (OSError, ValueError, AttributeError):
        return False
    url, suya = urllib.parse.urlparse(objetivo), urllib.parse.urlparse(str(dev))
    return bool(suya.port) and url.hostname in LOCALES and url.port == suya.port


def ver_app(h, d: Path, png: Path, pregunta: str, espera: float) -> tuple[str, str]:
    """(informe de la ventana real de la app Tauri, o '' y el motivo si no se pudo abrir)."""
    r = app_tauri.probar(d, ecosistemas.ENTORNO, png, espera)
    if r["estado"] == "omitido":
        return "", r["motivo"]
    juicio, fuente = (evaluar(png.read_bytes(), "la ventana de la app de escritorio (Tauri)", pregunta,
                              getattr(h, "cfg_llm", None)) if png.is_file() else (None, "sin captura"))
    mal = bool(r["errores"]) or bool(juicio and re.search(r"VISUAL:\s*PROBLEMAS", juicio, re.IGNORECASE))
    partes = [f"VISUAL: {'PROBLEMAS' if mal else 'OK'} en la app Tauri (su ventana de verdad, no un navegador; {fuente})",
              f"Captura: {h.rel(png)}" if png.is_file() else "", f"Texto de la ventana: «{r['texto'] or '(ninguno)'}»"]
    if r["errores"]:
        partes.append("Errores (consola o la app):\n" + "\n".join(f"- {e}" for e in r["errores"]))
    if r["consola"]:
        partes.append("Consola: " + " | ".join(r["consola"]))
    if juicio:
        detalle = re.sub(r"^\s*VISUAL:\s*\w+\s*|\s*VISUAL:\s*\w+\s*$", "", juicio).strip() or juicio
        partes.append(detalle[:1800])
    return "\n".join(p for p in partes if p), ""


IMAGENES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
MAX_IMAGEN = 8_000_000  # bytes: más no cabe en una petición al modelo


def _ver_imagen(h, p: Path, pregunta: str) -> str:
    if p.stat().st_size > MAX_IMAGEN:
        return f"ERROR: {h.rel(p)} pesa {p.stat().st_size // 1_000_000} MB: demasiado grande para mostrársela al modelo (máximo 8 MB)."
    juicio, fuente = evaluar(p.read_bytes(), f"la imagen {h.rel(p)}", pregunta, getattr(h, "cfg_llm", None), IMAGENES[p.suffix.lower()])
    mal = bool(juicio and re.search(r"VISUAL:\s*PROBLEMAS", juicio, re.IGNORECASE))
    partes = [f"VISUAL: {'PROBLEMAS' if mal else 'OK'} en {h.rel(p)} ({fuente})"]
    if juicio:
        partes.append(re.sub(r"^\s*VISUAL:\s*\w+\s*|\s*VISUAL:\s*\w+\s*$", "", juicio).strip() or juicio)
    else:
        partes.append("No puedo juzgarla sin un modelo con visión cargado (o su mmproj): " + fuente)
    return "\n".join(partes)


# Jinja, Django: hasta que el servidor la entrega no hay hoja de estilos. login.html se daba por SIN FORMATO y servida se veía bien (m4314).
PLANTILLA_SUELTA = re.compile(r"\{%-?\s*(?:extends|include|block|if|for|with|load|set|url|csrf_token)\b|\{\{[^}]*\burl_for\(")


def ver(h, ruta: str = "", pregunta: str = "", segundos: float = 2) -> str:
    espera = max(0.5, min(float(segundos or 2), 20))
    objetivo = (ruta or "").strip().strip('"')
    nota, d = "", _tauri(h.raiz)
    if d and (not objetivo or objetivo.lower() in ("app", "tauri") or _es_dev(objetivo, d)):
        (h.dir_agente / "capturas").mkdir(parents=True, exist_ok=True)
        informe, motivo = ver_app(h, d, h.dir_agente / "capturas" / "app_tauri.png", pregunta, max(espera, 3))
        if informe:
            return informe
        nota = (f"\nNOTA: no pude abrir la app de verdad ({motivo}). Esto es el frontend en un navegador normal, FUERA "
                "de Tauri: aquí invoke no existe, así que si faltan los datos NO es un fallo de la app. Para ver la app, "
                "deja libre ese puerto y llama a ver_pantalla sin ruta.")
        objetivo = "" if objetivo.lower() in ("app", "tauri") else objetivo
    objetivo = objetivo or _elegir(h.raiz)
    if not objetivo:
        return "No encontré qué mostrar: indica ruta (un .html, el .py del juego pygame o http://localhost:PUERTO)."
    if objetivo.startswith(("http://", "https://")):
        if urllib.parse.urlparse(objetivo).hostname not in LOCALES:
            return "Solo se capturan páginas locales (http://localhost:PUERTO/...). Para webs externas usa web_leer."
        tipo, que, nombre = "web", objetivo, urllib.parse.urlparse(objetivo).port or "web"
    else:
        p = h.ruta(objetivo)
        if not p.is_file():
            return f"No existe el archivo: {objetivo}. Usa listar para ver los nombres reales."
        if p.suffix.lower() in IMAGENES:  # una imagen que ya existe (captura, diseño, icono): se mira tal cual, sin abrir nada
            return _ver_imagen(h, p, pregunta)
        tipo = {".py": "pygame", ".html": "web", ".htm": "web"}.get(p.suffix.lower())
        if not tipo:
            return "ver_pantalla acepta un .html, el .py de un juego pygame, una imagen (.png, .jpg) o una URL http://localhost:PUERTO."
        if tipo == "web" and PLANTILLA_SUELTA.search(p.read_text(encoding="utf-8", errors="replace")):
            return (f"No la he mirado: {h.rel(p)} es una plantilla del servidor y abierta suelta sale sin estilos ni datos aunque esté bien. "
                    "Arranca la web en segundo plano y llama a ver_pantalla con http://localhost:PUERTO y la ruta que la muestra.")
        que, nombre = h.rel(p), p.stem
    carpeta = h.dir_agente / "capturas"
    carpeta.mkdir(parents=True, exist_ok=True)
    png = carpeta / f"pantalla_{nombre}.png"
    sesion = h.dir_agente / SESION if que.startswith(("http://", "https://")) else None
    antes = _cookies(sesion)
    cuentas, entro = [], None
    try:
        problemas = (capturar_web(h.raiz, que, png, espera, sesion) if tipo == "web"
                     else capturar_pygame(p, h.python_proyecto(), png, espera, h.raiz))
        antes_como = getattr(h, "entro_web", None)
        pide = sesion is not None and getattr(problemas, "pide_entrar", False)
        if pide or (antes_como and getattr(problemas, "cerrada", False)):
            cuentas = cuentas_para_mirar(h.raiz)
            if not pide:  # con la sesión puesta no se abre: se prueba una cuenta de cada uno de los demás roles
                cuentas = _de_otro_rol(cuentas, antes_como, h.no_entran)
            entro = iniciar_sesion(que, sesion, cuentas, not pide, getattr(h, "no_entran", None)) if cuentas else None
            if entro:
                h.entro_web = entro
                problemas = capturar_web(h.raiz, que, png, espera, sesion)
    except ImportError:
        return "ERROR: falta playwright en el agente (ejecuta instalar.bat)."
    except Exception as e:
        return f"ERROR: no se pudo capturar {que}: {e}"
    pedida = que
    if sesion is not None:
        que = _pagina_vista(que, problemas)
    juicio, fuente = evaluar(png.read_bytes(), f"{'la página web' if tipo == 'web' else 'el juego pygame'} {que}",
                             pregunta, getattr(h, "cfg_llm", None))
    getattr(h, "vistas", []).append(f"{que} (dentro, como «{entro[0]}»)" if entro else que)
    mal = bool(problemas) or bool(juicio and re.search(r"VISUAL:\s*PROBLEMAS", juicio, re.IGNORECASE))
    if (malas := getattr(h, "vistas_mal", None)) is not None:  # el cierre cuenta lo que sigue mal aunque el modelo lo descarte
        if mal:
            dicho = (problemas[0] if problemas else re.sub(r"\s*VISUAL:\s*\w+\s*", " ", juicio or "").strip())
            malas[que] = (getattr(h, "paso", 0), " ".join(dicho.split())[:160])
        else:
            malas.pop(que, None)
    partes = [f"VISUAL: {'PROBLEMAS' if mal else 'OK'} en {que} ({fuente})", f"Captura: {h.rel(png)}"]
    partes += _que_se_vio(pedida, que, problemas, cuentas, entro, antes_como) if sesion is not None else []
    if problemas:
        partes.append("Comprobación automática:\n" + "\n".join(f"- {x}" for x in problemas))
    if juicio:
        detalle = re.sub(r"^\s*VISUAL:\s*\w+\s*|\s*VISUAL:\s*\w+\s*$", "", juicio).strip() or juicio
        partes.append(detalle if len(detalle) <= 1800 else detalle[:1800] + "\n[... juicio recortado]")
    else:
        partes.append("Solo comprobaciones automáticas (texto cortado o sobre fondo cargado, fuera de pantalla, pantalla en "
                      "negro). Para el juicio visual hace falta un modelo con visión cargado (o su mmproj).")
    if sesion is not None and not entro and (despues := _cookies(sesion)) and despues != antes:
        partes.append("Sesión del navegador guardada (cookies): las próximas capturas de esta tarea entran con ella.")
    return "\n".join(partes) + nota


def _que_se_vio(pedida: str, vista: str, problemas: list[str], cuentas: list, entro: tuple[str, str] | None,
                antes_como: tuple[str, str] | None = None) -> list[str]:
    """Qué página es la de la captura cuando no es, sin más, la que se pidió."""
    if getattr(problemas, "pide_entrar", False):
        porque = ("En el proyecto no encontré un usuario de ejemplo con su contraseña: ponlo en el README (o en los datos "
                  "iniciales)" if not cuentas else
                  f"Probé a entrar con {', '.join(dict.fromkeys(f'«{c[0]}»' for c in cuentas))} y las contraseñas que da el "
                  "proyecto, y no entró: corrige el README o los datos iniciales")
        return [(f"OJO: pediste {pedida} y la web enseñó la pantalla de ENTRAR. Eso es lo único que se ha visto: NINGUNA "
                f"pantalla de dentro. {porque}, y vuelve a mirar {pedida}.")]
    if entro:
        otras = ", ".join(dict.fromkeys(f"«{c[0]}»" for c in cuentas if c[0] != entro[0]))
        porque = f"Con «{antes_como[0]}» no se abre" if antes_como else "Esa página pide entrar"
        return [(f"{porque}: entré como «{entro[0]}»{f' ({entro[1]})' if entro[1] else ''}, la cuenta de ejemplo "
                f"del proyecto, y lo que se ve es {vista}. La sesión queda guardada: mira así, por su dirección, las demás "
                f"pantallas de dentro.{f' Con {otras} no he entrado.' if otras else ''}")]
    if LOGIN_RUTA.search(urllib.parse.urlparse(pedida).path) and vista == pedida:
        return [("Si es la pantalla de entrar, las de dentro siguen sin verse: pide la dirección de una (o la de inicio, /) y "
                "entraré con la cuenta de ejemplo del proyecto.")]
    if getattr(problemas, "cerrada", False):
        con = f", con «{antes_como[0]}» dentro," if antes_como else ""
        otros = f" Tampoco se abre con {', '.join(f'«{c[0]}»' for c in cuentas)}." if cuentas else ""
        que_hizo = f"llevó a {vista}" if vista != pedida else "no dejó pasar"
        return [f"Pediste {pedida} y la web{con} {que_hizo}: eso es lo que se ve, no la página pedida.{otros}"]
    return []


SESION = "sesion_navegador.json"  # se borra al empezar cada tarea (Herramientas.nueva_tarea)


def _cookies(sesion: Path | None) -> list:
    """Las cookies guardadas (nombre, valor y dominio), o [] si no hay sesión o no se entiende."""
    try:
        datos = json.loads(sesion.read_text(encoding="utf-8")) if sesion and sesion.is_file() else {}
        return sorted((c.get("name"), c.get("value"), c.get("domain")) for c in datos.get("cookies", []))
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return []
