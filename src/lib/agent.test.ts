import { followBottom } from './text';
import { describe, expect, it } from 'vitest';
import { agentReducer, captureOf, initialAgent, parsePlan, parseProblems, parseUsage, summarize, viewOf, type AgentState } from './agent';
import type { AgentEvent } from './api';
import { diffCounts, joinPath, relativePath, selectionRef, serverUrl } from './text';

const ev = (state: AgentState, event: AgentEvent) => agentReducer(state, { type: 'event', event });

describe('protocolo de Agente Local', () => {
  it('lee el plan con pasos hechos y numeración', () => {
    expect(parsePlan('# Plan\n- [x] 1. Crear index.html — hecho\n- [ ] 2. Probar')).toEqual([
      { text: 'Crear index.html', done: true }, { text: 'Probar', done: false },
    ]);
  });

  it('lee el uso del contexto', () => {
    expect(parseUsage('24123/65536 tokens (36%)')).toEqual([24123, 65536]);
    expect(parseUsage('')).toBeNull();
  });

  it('separa errores y avisos de verificar y los de ver_pantalla', () => {
    const report = 'VERIFICACIÓN (web): 1 ERRORES, 1 AVISOS\nERRORES (corrígelos todos):\n- three está DESACTUALIZADA\n' +
      'AVISOS (revisa cada uno):\n- sin favicon\nOK:\n- index.html carga';
    expect(parseProblems(report, 'verificar')).toEqual([
      { severity: 'error', text: 'three está DESACTUALIZADA', source: 'verificar' },
      { severity: 'warning', text: 'sin favicon', source: 'verificar' },
    ]);
    const visual = 'VISUAL: PROBLEMAS en index.html (revisado por qwen)\nCaptura: .agente/capturas/pantalla_index.png\n- texto tapado';
    expect(parseProblems(visual, 'ver_pantalla')).toHaveLength(1);
    expect(captureOf(visual)).toBe('.agente/capturas/pantalla_index.png');
  });

  it('el contexto usado se actualiza en cada paso, no solo al terminar', () => {
    let s = agentReducer(initialAgent, { type: 'send', text: 'crea un juego', now: 1000 });
    expect(s.used).toBeNull();
    s = ev(s, { tipo: 'paso', paso: 1, herramienta: 'leer', detalle: '', resultado: 'OK', error: false, salida: '', uso: '12000/65536 tokens (18%)' });
    expect(s.used).toBe(12000);
    s = ev(s, { tipo: 'paso', paso: 2, herramienta: 'leer', detalle: '', resultado: 'OK', error: false, salida: '' });
    expect(s.used).toBe(12000); // un paso sin dato conserva el último
  });

  it('una misión agrupa sus pasos y notas y termina con la respuesta', () => {
    let s = agentReducer(initialAgent, { type: 'send', text: 'crea un juego', now: 1000 });
    expect(s.busy).toBe(true);
    s = ev(s, { tipo: 'listo', version: '1', modelo: 'qwen', contexto: 65536, servidor: '', proyecto: '', entorno: '' });
    s = ev(s, { tipo: 'progreso', fase: 'escribiendo', caracteres: 120 });
    expect(s.phase).toBe('writing');
    s = ev(s, { tipo: 'paso', paso: 1, herramienta: 'plan', detalle: '', resultado: 'OK', error: false, salida: '', plan: '- [ ] 1. Crear juego.py' });
    s = ev(s, { tipo: 'aviso', texto: 'cuidado' });
    s = ev(s, { tipo: 'paso', paso: 2, herramienta: 'verificar', detalle: '', resultado: 'VERIFICACIÓN: 1 ERRORES', error: true,
      salida: 'ERRORES (x):\n- falla test_a' });
    expect(s.phase).toBe('verifying');
    expect(s.plan).toEqual([{ text: 'Crear juego.py', done: false }]);
    expect(s.problems.verificar[0].text).toBe('falla test_a');
    expect(s.items).toHaveLength(2);
    const run = s.items[1];
    expect(run.kind === 'run' && run.entries.map((e) => e.kind)).toEqual(['step', 'note', 'step']);
    s = ev(s, { tipo: 'fin', orden: 'tarea', estado: 'ok', respuesta: 'Listo', uso: '30000/65536 tokens (45%)' });
    expect(s.used).toBe(30000);
    s = agentReducer(s, { type: 'done', text: 'Listo', status: 'FINISH' });
    expect(s.busy).toBe(false);
    expect(s.items.at(-1)).toMatchObject({ kind: 'agent', text: 'Listo' });
  });

  it('los archivos cambiados no se repiten y una misión nueva los reinicia', () => {
    let s = agentReducer(initialAgent, { type: 'changed', path: 'C:\\ws\\a.py' });
    s = agentReducer(s, { type: 'changed', path: 'c:\\WS\\A.py' });
    expect(s.changed).toEqual(['C:\\ws\\a.py']);
    s = agentReducer(s, { type: 'send', text: 'otra', now: 0 });
    expect(s.changed).toEqual([]);
  });

  it('la misión termina con su resultado: verificación, revisión, captura, lanzador y archivos', () => {
    let s = agentReducer(initialAgent, { type: 'send', text: 'crea un catálogo', now: 0 });
    const paso = (n: number, herramienta: string, resultado: string, salida = '', error = false, detalle = '') =>
      { s = ev(s, { tipo: 'paso', paso: n, herramienta, detalle, resultado, error, salida }); };
    paso(1, 'verificar', 'VERIFICACIÓN (web): 2 ERRORES, 0 AVISOS', '', true);
    paso(2, 'ver_pantalla', 'VISUAL: OK', 'VISUAL: OK\nCaptura: .agente/capturas/pantalla_index.png');
    paso(3, 'crear_bat', 'OK creado run.bat', '', false, 'run');
    paso(4, 'crear_bat', 'OK creado test.bat', '', false, 'test'); // el lanzador es run.bat, no el de tests
    paso(5, 'revisar', 'REVISIÓN:', 'REVISIÓN:\n- requisito 1: hecho (index.html:12)\nVEREDICTO: APROBADO');
    paso(6, 'verificar', 'VERIFICACIÓN (web): 0 ERRORES, 0 AVISOS');
    s = agentReducer(s, { type: 'changed', path: 'C:\\ws\\index.html' });
    s = agentReducer(s, { type: 'done', text: 'Listo', status: 'FINISH' });
    expect(s.items.at(-1)).toMatchObject({ kind: 'agent', summary: {
      files: ['C:\\ws\\index.html'], verify: 'VERIFICACIÓN (web): 0 ERRORES, 0 AVISOS', verifyOk: true,
      review: 'Revisión independiente: aprobada', capture: '.agente/capturas/pantalla_index.png', launcher: 'run.bat' } });
    s = agentReducer(s, { type: 'send', text: 'Verificar el proyecto', now: 0 }); // orden rápida: sin pasos, sin tarjeta
    s = agentReducer(s, { type: 'done', text: '0 ERRORES', status: 'FINISH' });
    expect(s.items.at(-1)).toMatchObject({ kind: 'agent', summary: undefined });
    expect(summarize([{ kind: 'user', text: 'x', time: '' }], [])).toBeUndefined();
  });

  it('una misión cancelada o con error no muestra tarjeta de resultado', () => {
    let s = agentReducer(initialAgent, { type: 'send', text: 'x', now: 0 });
    s = ev(s, { tipo: 'paso', paso: 1, herramienta: 'leer', detalle: 'a.py', resultado: 'OK', error: false, salida: '' });
    s = agentReducer(s, { type: 'done', text: 'Cancelada', status: 'CANCELLED' });
    expect(s.items.at(-1)).toMatchObject({ kind: 'agent', summary: undefined });
  });

  it('una misión sin terminar conserva su tarjeta de resultado', () => {
    let s = agentReducer(initialAgent, { type: 'send', text: 'x', now: 0 });
    s = ev(s, { tipo: 'paso', paso: 1, herramienta: 'verificar', detalle: '', resultado: 'VERIFICACIÓN: 1 ERRORES', error: true, salida: '' });
    s = agentReducer(s, { type: 'done', text: 'Detenido', status: 'INCOMPLETE' });
    expect(s.items.at(-1)).toMatchObject({ kind: 'agent', status: 'INCOMPLETE', summary: { verifyOk: false } });
  });

  it('cierra la confirmación solo si es la misma pregunta', () => {
    let s = agentReducer(initialAgent, { type: 'ask', ask: { id: 'a', question: 'q', options: ['Permitir'], context: '' } });
    expect(s.phase).toBe('waiting');
    expect(agentReducer(s, { type: 'askClosed', id: 'b' }).ask).not.toBeNull();
    s = agentReducer(s, { type: 'askClosed', id: 'a' });
    expect(s.ask).toBeNull();
  });
});

describe('utilidades de texto', () => {
  it('cuenta líneas añadidas y quitadas', () => {
    expect(diffCounts('a\nb\nc', 'a\nc\nd\ne')).toEqual({ added: 2, removed: 1 });
  });
  it('rutas del proyecto', () => {
    expect(joinPath('C:\\ws\\', 'src/a.js')).toBe('C:\\ws\\src\\a.js');
    expect(joinPath('C:\\ws', 'D:\\otro\\b.js')).toBe('D:\\otro\\b.js');
    // la ruta que enseña «Para abrirlo»: la carpeta de trabajo suele estar oculta (AppData\Local)
    expect(joinPath('C:\\Users\\yo\\AppData\\Local\\AuraSentinel\\workspace', 'run.bat')).toBe('C:\\Users\\yo\\AppData\\Local\\AuraSentinel\\workspace\\run.bat');
    expect(relativePath('C:\\WS', 'C:\\ws\\src\\a.js')).toBe('src\\a.js');
    expect(relativePath('C:\\ws', 'npm test')).toBe('npm test'); // los comandos no son rutas
  });
  it('referencia de una selección del editor para el agente', () => {
    expect(selectionRef('src\\a.py', 3, 3, 10)).toBe('@src\\a.py (línea 3) ');
    expect(selectionRef('a.py', 2, 5, 8)).toBe('@a.py (líneas 2-5) ');
    expect(selectionRef('a.py', 2, 5, 1)).toBe('@a.py (líneas 2-4) '); // acaba al principio de la línea 5
  });
  it('detecta el servidor de un proceso', () => {
    expect(serverUrl('python -m http.server 8000')).toBe('http://localhost:8000');
    expect(serverUrl('npx vite --port 5173')).toBe('http://localhost:5173');
    expect(serverUrl('python juego.py')).toBeNull();
  });
});

describe('problemas de las órdenes', () => {
  const run = (s: typeof initialAgent, detalle: string, salida: string) => agentReducer(s, { type: 'event', event: {
    tipo: 'paso', paso: 1, herramienta: 'ejecutar', detalle, resultado: salida.split('\n')[0], error: false, salida,
  } });
  const all = (s: typeof initialAgent) => Object.values(s.problems).flat();

  it('las pruebas que fallan salen aunque un filtro dé exit=0, y se van al repetir la orden bien', () => {
    const cmd = 'python -m pytest -v | findstr "PASSED FAILED"';
    let s = run(initialAgent, cmd, 'exit=0 (1.0s)\ntest_a.py::test_uno PASSED\ntest_a.py::test_dos FAILED [100%]');
    expect(all(s).map((p) => p.text)).toEqual([`test_a.py::test_dos FAILED [100%] — ${cmd}`]);
    s = run(s, cmd, 'exit=0 (1.0s)\ntest_a.py::test_dos PASSED');
    expect(all(s)).toEqual([]);
  });

  it('una traza y un exit distinto de cero son errores; buscar sin resultados y lo bloqueado no', () => {
    expect(all(run(initialAgent, 'python app.py', 'exit=1 (0.2s)\nTraceback (most recent call last):\n  File "app.py"\nKeyError: 1'))[0].text)
      .toContain('KeyError: 1');
    expect(all(run(initialAgent, 'npm run build', 'exit=2 (3s)\nfalta el módulo'))[0].text).toContain('exit=2: falta el módulo');
    expect(all(run(initialAgent, 'type app.py | findstr "x"', 'exit=1 (0.1s)\n'))).toEqual([]);
    expect(all(run(initialAgent, 'rm -rf x', 'BLOQUEADO: borra archivos'))).toEqual([]);
  });

  it('el aviso de puerto compartido llega a Problemas', () => {
    const s = run(initialAgent, 'python app.py', 'Proceso #1 en ejecución. Log inicial:\n...\n[El puerto 5000 de tu servidor también lo usa x.exe.]');
    expect(all(s)).toEqual([{ severity: 'warning', text: 'El puerto 5000 de tu servidor también lo usa x.exe.', source: 'ejecutar' }]);
  });
});

describe('historial por carpeta', () => {
  const messages = [{ sender: 'user' as const, text: 'haz la web', timestamp: '1' }];
  const worked = ev(agentReducer({ ...initialAgent, folder: 'C:\\a' }, { type: 'send', text: 'haz la web', now: 1 }),
    { tipo: 'aviso', texto: 'detalle' });

  it('vuelve con sus pasos, sin quedar ocupado', () => {
    const back = agentReducer(initialAgent, { type: 'history', folder: 'C:\\a', messages, view: viewOf(worked) });
    expect(back.items).toEqual(worked.items);
    expect([back.busy, back.phase, back.folder]).toEqual([false, 'idle', 'C:\\a']);
  });

  it('una vista de otra conversación o dañada no sustituye al chat', () => {
    for (const view of [viewOf(worked), 'no es json', '{}']) {
      const back = agentReducer(initialAgent, { type: 'history', messages: [{ ...messages[0], text: 'otra cosa' }], view });
      expect(back.items).toEqual([{ kind: 'user', text: 'otra cosa', time: '1' }]);
    }
  });
});

describe('panel pegado al final', () => {
  it('subir un poco lo suelta y bajar al final lo vuelve a pegar', () => {
    expect(followBottom(true, 500, 460, 40)).toBe(false);
    expect(followBottom(false, 460, 480, 80)).toBe(false);
    expect(followBottom(false, 480, 500, 10)).toBe(true);
    expect(followBottom(true, 500, 400, 0)).toBe(true); // se encogió el contenido
    expect(followBottom(true, 500, 500, 200)).toBe(true); // llegó texto nuevo antes del evento
  });
});
