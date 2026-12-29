"""Controles de una simulación que no cambian nada: la misma página, con el mismo azar y el mismo reloj, se arranca dos veces
y solo cambia un control. Si el dibujo y el texto salen idénticos, ese control no hace nada (m4341: el incendio)."""
import re
import time

# Math.random con semilla: sin esto dos arranques iguales ya salen distintos y no se puede comparar.
AZAR = """(() => { let s = 12345; Math.random = () => { s = (s + 0x6D2B79F5) | 0; let t = Math.imul(s ^ (s >>> 15), 1 | s);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; })()"""
SELECTOR = "input[type=range],input[type=number],input[type=checkbox],input[type=radio],select"
JS_CONTROLES = """sel => [...document.querySelectorAll(sel)].map((e, i) => {
  const f = e.form, envia = f && (f.getAttribute('action') || (f.getAttribute('method') || '').toLowerCase() === 'post');
  const rotulo = (e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label') || e.name || e.id || '';
  return {i, ok: !e.disabled && !envia && e.getClientRects().length > 0, grupo: e.type === 'radio' ? e.name : '',
          nombre: rotulo.replace(/\\s+/g, ' ').replace(/\\s*[:=(]?\\s*[-\\d.,]+\\s*(%|px|ms|x)?\\)?\\s*$/, '').trim().slice(0, 40)};
})"""
# Lo lleva al extremo más lejano; devuelve false si no hay otro valor posible.
JS_CAMBIAR = """([sel, i]) => {
  const e = document.querySelectorAll(sel)[i];
  if (e.tagName === 'SELECT') {
    const otra = [...e.options].reverse().find(o => !o.disabled && o.index !== e.selectedIndex);
    if (!otra) return false;
    e.selectedIndex = otra.index;
  } else if (e.type === 'checkbox') { e.click(); return true; }
  else if (e.type === 'radio') {
    const otro = [...document.querySelectorAll('input[type=radio]')].find(r => r !== e && r.name === e.name && !r.checked && !r.disabled);
    if (!otro) return false;
    otro.click(); return true;
  } else {
    const v = +e.value, min = e.min === '' ? 0 : +e.min;
    let max = e.max === '' ? (e.type === 'range' ? 100 : v * 3 + 10) : +e.max;
    if (e.type === 'number') max = Math.min(max, v * 3 + 10);  // un tamaño enorme colgaría la página
    const nuevo = max - v >= v - min ? max : min;
    if (nuevo === v) return false;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, String(nuevo));
  }
  e.dispatchEvent(new Event('input', {bubbles: true}));
  e.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
}"""
JS_LIENZOS = "() => [...document.querySelectorAll('canvas')].map(c => { try { return c.toDataURL(); } catch (e) { return ''; } }).join('|')"
# Estos pueden no notarse al arrancar sin estar rotos.
NO_CUENTAN = re.compile(r"volumen|sonido|m[uú]sica|silenci|volume|sound|mute|tema|oscuro|theme|dark|idioma|language|dificultad|difficulty|"
                        r"teclas|sensibilidad|sensitivity|calidad|quality",
                        re.IGNORECASE)
APLICAR = re.compile(r"^\W*(reiniciar|aplicar|generar|regenerar|nuev[oa]|reset|restart|apply|generate)\b", re.IGNORECASE)
TOPE, PRESUPUESTO = 5, 90  # controles y segundos como mucho por página


def _lineas(pag) -> set[str]:
    return {x.strip() for x in pag.inner_text("body").splitlines() if x.strip()}


def preparar(pag, boton, esperar) -> None:
    """«Iniciar» desactivado hasta pulsar «Generar»: sin esto no se pulsaba y la página quedaba sin probar (m4342: el
    incendio). `esperar(ms)` es el reloj de la página, el falso o el de verdad."""
    inicio = pag.get_by_role("button", name=boton).first
    pasos = pag.get_by_role("button", name=APLICAR)
    for i in range(min(pasos.count(), 3)):
        if not inicio.is_disabled(timeout=1000):
            return
        try:
            pasos.nth(i).click(timeout=1500)
        except Exception:
            continue  # desactivado o tapado: el siguiente
        esperar(300)


def _correr(nav, url: str, boton, control: int | None = None, aplicar: bool = False):
    """Abre, cambia el control, (aplica), arranca y deja pasar unos segundos de reloj falso. None si no se pudo."""
    pag = nav.new_page(viewport={"width": 1024, "height": 768})
    try:
        pag.add_init_script(AZAR)
        pag.clock.install(time=0)
        pag.clock.pause_at(1000)  # parado: si no, el reloj falso avanza también con el de verdad
        pag.goto(url, wait_until="load", timeout=20000)
        pag.clock.run_for(500)
        previas = _lineas(pag)
        if control is not None and not pag.evaluate(JS_CAMBIAR, [SELECTOR, control]):
            return None
        pag.clock.run_for(100)  # en todas las corridas: el mismo reloj al pulsar «Iniciar»
        eco = _lineas(pag) - previas  # el número junto al deslizador cambia aunque el control no haga nada
        if aplicar:
            pag.get_by_role("button", name=APLICAR).first.click(timeout=1500)
        preparar(pag, boton, pag.clock.run_for)
        antes = pag.evaluate(JS_LIENZOS)  # justo antes de arrancar: lo que dibuje «Generar» no es del botón de empezar
        pag.get_by_role("button", name=boton).first.click(timeout=1500)
        pag.clock.run_for(300)
        dibujos = [pag.evaluate(JS_LIENZOS)]
        pag.clock.run_for(4000)
        dibujos.append(pag.evaluate(JS_LIENZOS))
        try:  # una herramienta o un pincel solo se notan al pinchar en el lienzo
            pag.locator("canvas").first.click(timeout=1000)
        except Exception:
            pass
        pag.clock.run_for(1500)
        dibujos.append(pag.evaluate(JS_LIENZOS))
        return antes, dibujos, _lineas(pag), eco
    finally:
        pag.close()


def _igual(base, otra) -> bool:
    return otra is not None and base[1] == otra[1] and not (otra[2] - base[2] - otra[3])


def probar_controles(nav, url: str, rel: str, texto_boton: str, boton, inf) -> None:
    fin = time.monotonic() + PRESUPUESTO
    pag = nav.new_page()
    try:
        pag.goto(url, wait_until="load", timeout=20000)
        controles, grupos = [], set()
        for c in pag.evaluate(JS_CONTROLES, SELECTOR):
            if not c["ok"] or NO_CUENTAN.search(c["nombre"]) or c["grupo"] in grupos:
                continue
            grupos.update([c["grupo"]] if c["grupo"] else [])
            controles.append(c)
        aplica = pag.get_by_role("button", name=APLICAR).first
        texto_aplica = aplica.inner_text(timeout=1000).strip()[:30] if aplica.count() else ""
    finally:
        pag.close()
    if not controles:
        return
    base = _correr(nav, url, boton)
    # El botón no pone nada en marcha (ya lo dice el aviso de «nada se movió») o la página no se repite igual: no se compara.
    if base is None or base[0] == base[1][-1] or _correr(nav, url, boton)[1] != base[1]:
        return
    base_aplicando, muertos, tardios = None, [], []
    for c in controles[:TOPE]:
        if time.monotonic() > fin:
            break
        if not _igual(base, _correr(nav, url, boton, c["i"])):
            continue
        nombre = c["nombre"] or f"control {c['i'] + 1}"
        if texto_aplica:
            base_aplicando = base_aplicando or _correr(nav, url, boton, aplicar=True)
            con = _correr(nav, url, boton, c["i"], aplicar=True)
            if con is not None and not _igual(base_aplicando, con):
                tardios.append(nombre)
                continue
        muertos.append(nombre)
    lista = lambda nombres: ", ".join(f"«{n}»" for n in nombres)
    if muertos:
        inf.firme(f"{rel}: cambiar {lista(muertos)} y pulsar «{texto_boton}» no cambia nada: el motor arrancó la página con el "
                  "mismo azar y el mismo reloj, y en los primeros 6 segundos el dibujo y el texto salen idénticos. Haz que el "
                  "programa lea ese valor.")
    if tardios:
        inf.avisos.append(f"{rel}: cambiar {lista(tardios)} solo se nota si además se pulsa «{texto_aplica}»: aplícalo también "
                          f"al pulsar «{texto_boton}» o al cambiarlo.")
    if not muertos and not tardios:
        inf.ok.append(f"{rel}: cada control probado cambia lo que se ve al pulsar «{texto_boton}».")
