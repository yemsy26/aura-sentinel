import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Tauri simulado: comandos con respuestas fijas y eventos que la prueba emite.
const listeners = new Map<string, (e: { payload: unknown }) => void>();
const calls: [string, Record<string, unknown> | undefined][] = [];
let missionDone: (value: string) => void = () => undefined;

let nuevaVersion: string | null = null;
let cerebro: Record<string, unknown> | null = null;
const sinCerebro = { lm: null, basalt: 'off', percent: null, mine: false, error: null, carpeta: '', modelo: '', usa: 'lm' };
const responses: Record<string, (args?: Record<string, unknown>) => unknown> = {
  get_workspace_tree: () => JSON.stringify([
    { name: 'index.html', path: 'C:\\ws\\index.html', parent_path: 'C:\\ws', is_dir: false },
    { name: 'js', path: 'C:\\ws\\js', parent_path: 'C:\\ws', is_dir: true },
    { name: 'app.js', path: 'C:\\ws\\js\\app.js', parent_path: 'C:\\ws\\js', is_dir: false },
  ]),
  load_chat_history: () => JSON.stringify([{ sender: 'agent', text: 'Hola **anterior**', timestamp: '' }]),
  get_brain_status: () => cerebro,
  get_models: () => ['qwen3.6-35b-a3b', 'qwen3.5-9b'],
  probe_model: (args) => ({ modelo: args?.model, veredicto: 'apto con límites', motivos: [],
    limites: ['lento en este equipo (~3 tokens/s): una misión puede tardar horas'],
    detalles: { nombre: 'Qwen 9B', tamano_gb: 6.2, cuantizacion: 'Q4_K', contexto: 32768, formato: 'texto', tokens_s: 3 }, segundos: 41 }),
  get_agent_rules: () => ({ reglas: '- usa pytest', lecciones: '' }),
  get_system_stats: () => ({ cpu: 12, ramUsed: 21.4, ramTotal: 31.8, gpu: { used: 7183, total: 8188, util: 30 } }),
  get_git_info: () => ({ branch: 'main', changes: [], log: [] }),
  list_checkpoints: () => [{ numero: 1, paso: 4, fecha: '2026-10-16 10:00', archivos: ['index.html'] }],
  get_pending_mission: () => null,
  get_mission_baseline: () => null,
  save_chat_message: () => null,
  save_chat_view: () => null,
  load_chat_view: () => null,
  process_user_prompt: () => new Promise((resolve) => { missionDone = resolve; }),
  agent_order: (args) => ({ tipo: 'fin', orden: (args?.order as { tipo: string }).tipo, estado: 'ok',
    respuesta: 'VERIFICACIÓN (web): 0 ERRORES, 0 AVISOS', uso: '', datos: [] }),
  submit_user_answer: () => null,
  run_command: (args) => ({ code: 0, output: `salida de ${args?.command}\n`, ms: 30 }),
  get_agent_settings: () => ({ carpeta: 'C:\\motor', instalado: true, motor: true }),
  get_addons: () => [{ id: 'sat-hibrido', nombre: 'Sat-hibrido-rust', repo: 'https://github.com/yemsy26/Sat-hibrido-rust',
    aporta: 'Resolvedor SAT.', herramientas: ['resolver_sat'], usa: [{ nombre: 'Chronos-VFS', repo: '', papel: 'trazas' }],
    activo: false, origen: '' }],
  deactivate_addon: () => [],
  set_mcp_mode: () => ({ mcp: [{ nombre: 'web', command: 'uvx', args: 1, claves: [], activo: true, modo: 'siempre' }], skills: [],
    catalogo: [{ nombre: 'memoria', command: 'npx', args: ['-y', 'x'], aporta: 'Memoria.', requiere: 'npx' }] }),
  get_extensions: () => ({ mcp: [{ nombre: 'web', command: 'uvx', args: 1, claves: [], activo: true, modo: 'auto' }],
    skills: [{ nombre: 'mi-guia', descripcion: 'Mi guía', activo: true, carpeta: false }],
    catalogo: [{ nombre: 'memoria', command: 'npx', args: ['-y', 'x'], aporta: 'Memoria.', requiere: 'npx' }] }),
  extension_action: () => ({ mcp: [{ nombre: 'web', command: 'uvx', args: 1, claves: [], activo: false }], skills: [], catalogo: [] }),
  add_mcp_server: () => ({ mcp: [{ nombre: 'web', command: 'uvx', args: 1, claves: [], activo: true }], skills: [], catalogo: [] }),
  check_update: () => nuevaVersion,
  install_update: () => null,
};
let respuestaAsk = false;
vi.mock('@tauri-apps/plugin-dialog', () => ({  // la confirmación nativa de Windows
  ask: vi.fn(async (texto: string) => { calls.push(['plugin:dialog|ask', { texto }]); return respuestaAsk; }),
  open: vi.fn(async () => null),
}));

vi.mock('@tauri-apps/api/core', () => ({
  invoke: vi.fn(async (cmd: string, args?: Record<string, unknown>) => {
    calls.push([cmd, args]);
    return responses[cmd]?.(args) ?? null;
  }),
}));
vi.mock('@tauri-apps/api/event', () => ({
  listen: vi.fn(async (name: string, handler: (e: { payload: unknown }) => void) => {
    listeners.set(name, handler);
    return () => listeners.delete(name);
  }),
}));
vi.mock('./components/EditorArea', async () => {
  const { forwardRef } = await import('react');
  return {
    EditorArea: forwardRef(function FakeEditor(p: { tabs: string[]; welcome: unknown; onAskAgent?: (t: string) => void }, _ref) {
      return <>
        <div data-testid="editor">{p.tabs.length ? p.tabs.join(',') : (p.welcome as never)}</div>
        <button onClick={() => p.onAskAgent?.('@index.html (líneas 2-4) ')}>pedir desde el editor</button>
      </>;
    }),
  };
});

import App from './App';

const emit = (name: string, payload: unknown) => act(() => listeners.get(name)?.({ payload }));
const called = (cmd: string) => calls.filter(([c]) => c === cmd).map(([, a]) => a);

beforeEach(() => {
  calls.length = 0;
  cerebro = null;
  localStorage.clear();
  localStorage.setItem('aura_last_workspace', JSON.stringify('C:\\ws'));
});
afterEach(cleanup);

describe('Aura Sentinel', () => {
  it('al abrir actualiza los complementos y ofrece instalar la versión ya descargada', async () => {
    nuevaVersion = '9.9.9';
    render(<App />);
    expect(await screen.findByText('Aura 9.9.9 ya está descargada.')).toBeTruthy();
    expect(calls.some(([c]) => c === 'update_addons')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Actualizar' }));
    expect(calls.some(([c]) => c === 'install_update')).toBe(true);
    nuevaVersion = null;
  });

  it('nombra el cerebro que responde y no avisa mientras haya uno', async () => {
    cerebro = { ...sinCerebro, lm: 'LM Studio' };
    render(<App />);
    expect(await screen.findByText('LM Studio ✓')).toBeTruthy();
    expect(screen.queryByText(/No hay ningún cerebro/)).toBeNull();
  });

  it('la pestaña muestra el equipo, qué modelos caben y abre páginas por su nombre', async () => {
    cerebro = { ...sinCerebro, carpeta: 'C:\\basalt' };
    responses.get_hardware = () => ({ gpu: { name: 'RTX 4060', vramGib: 8 }, ramGib: 31.7, diskGib: 120, disk: 'C:', basaltProblem: 'No detecto una GPU NVIDIA.' });
    const abiertas: unknown[] = [];
    responses.open_brain_page = (args?: unknown) => { abiertas.push(args); return null; };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Configurar' }));
    expect(await screen.findByText(/RTX 4060 · 8 GB de VRAM/)).toBeTruthy();
    expect(screen.getByText(/Te recomiendo LM Studio/)).toBeTruthy();
    expect(screen.queryByText('Modelos para Basalt')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Descargar LM Studio' }));
    fireEvent.click(screen.getByRole('button', { name: /^Basalt/ }));
    expect(screen.getAllByText('cabe').length).toBe(7);
    expect(screen.getAllByText('no cabe en memoria').length).toBe(4);
    fireEvent.click(screen.getByRole('button', { name: 'Página de Hy4 flash' }));
    expect(abiertas).toEqual([{ page: 'lmstudio' }, { page: 'Hy4-flash' }]);
  });

  it('instala Basalt solo tras enseñar las piezas y confirmar', async () => {
    cerebro = { ...sinCerebro, usa: 'basalt' };
    responses.get_hardware = () => ({ gpu: { name: 'RTX 4060', vramGib: 8 }, ramGib: 31.7, diskGib: 120, disk: 'C:', basaltProblem: null });
    responses.basalt_install_plan = () => ({ destino: 'C:\\Users\\x\\Basalt', necesarioBytes: 100 * 1024 ** 2, libreGib: 120, faltaVcredist: true,
      piezas: [{ nombre: 'Basalt', bytes: 70 * 1024 ** 2, origen: 'GitHub', hecho: false }] });
    responses.install_basalt = () => ({ carpeta: 'C:\\Users\\x\\Basalt\\ada', modelo: 'C:\\Users\\x\\Basalt\\m.basalt', faltaVcredist: true });
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /^Cerebro/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Instalar Basalt' }));
    expect(await screen.findByText('se descarga')).toBeTruthy();
    expect(called('install_basalt')).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Confirmar e instalar' }));
    expect(await screen.findByRole('button', { name: 'Página de Microsoft' })).toBeTruthy();
    expect((screen.getByLabelText('Carpeta de Basalt') as HTMLInputElement).value).toBe('C:\\Users\\x\\Basalt\\ada');
  });

  it('antes de saber qué hay guardado, elegir cerebro no borra las rutas', async () => {
    render(<App />);  // `get_brain_status` todavía no ha respondido
    fireEvent.click(await screen.findByRole('button', { name: /^Cerebro/ }));
    fireEvent.click(within(screen.getByRole('group', { name: 'Cerebro que usarás' })).getByRole('button', { name: /^Basalt/ }));
    expect(called('save_brain_settings')).toEqual([]);
  });

  it('con LM Studio elegido el aviso no ofrece encender Basalt', async () => {
    cerebro = { ...sinCerebro, carpeta: 'C:\\basalt', modelo: 'C:\\m.basalt' };
    render(<App />);
    expect(await screen.findByText(/No hay ningún cerebro/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Encender Basalt' })).toBeNull();
  });

  it('sin cerebro avisa, ofrece configurarlo y el aviso se puede cerrar', async () => {
    cerebro = sinCerebro;
    render(<App />);
    expect(await screen.findByText(/No hay ningún cerebro/)).toBeTruthy();
    expect(screen.getByText('Sin cerebro ✗')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Configurar' }));
    expect(screen.queryByLabelText('Carpeta de Basalt')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /^Basalt/ }));
    expect(screen.getByLabelText('Carpeta de Basalt')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar aviso' }));
    expect(screen.queryByText(/No hay ningún cerebro/)).toBeNull();
  });

  it('con Basalt configurado lo enciende desde el aviso y muestra cómo va cargando', async () => {
    cerebro = { ...sinCerebro, usa: 'basalt', carpeta: 'C:\\basalt', modelo: 'C:\\m.basalt' };
    responses.start_basalt = () => { cerebro = { ...cerebro, basalt: 'starting', percent: 40, mine: true }; return null; };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Encender Basalt' }));
    expect(await screen.findByText('Basalt arrancando 40%')).toBeTruthy();
    fireEvent.click(screen.getByText('Basalt arrancando 40%'));
    fireEvent.click(screen.getByRole('button', { name: 'Apagar Basalt' }));
    expect(calls.some(([c]) => c === 'stop_basalt')).toBe(true);
  });

  const conRutas = { ...sinCerebro, usa: 'basalt', carpeta: 'C:\\basalt', modelo: 'C:\\m.basalt' };

  it('con la casilla marcada enciende Basalt una sola vez al abrir', async () => {
    cerebro = { ...conRutas, auto: true };
    responses.start_basalt = () => null;  // sigue apagado: no debe insistir
    render(<App />);
    await waitFor(() => expect(called('start_basalt').length).toBe(1));
    fireEvent.click(await screen.findByRole('button', { name: /^Cerebro|Sin cerebro/ }));
    await waitFor(() => expect(called('get_brain_status').length).toBeGreaterThan(2));
    expect(called('start_basalt').length).toBe(1);
  });

  it.each([
    ['sin la casilla', conRutas],
    ['con LM Studio elegido', { ...conRutas, auto: true, usa: 'lm' }],
    ['si ya responde un Basalt', { ...conRutas, auto: true, basalt: 'ready' }],
  ])('%s no enciende Basalt al abrir', async (_caso, estado) => {
    cerebro = estado;
    render(<App />);
    expect(await screen.findByText(/LM Studio ✓|Basalt ✓|Sin cerebro ✗/)).toBeTruthy();
    expect(called('start_basalt')).toEqual([]);
  });

  it('si no puede encender al abrir, dice por qué', async () => {
    cerebro = { ...conRutas, auto: true };
    responses.start_basalt = () => { throw 'Bionic tiene un modelo cargado.'; };
    render(<App />);
    expect(await screen.findByText(/Bionic tiene un modelo cargado/)).toBeTruthy();
    expect(called('start_basalt').length).toBe(1);
  });

  it('quien aún no eligió y ya tiene LM Studio abierto no recibe el aviso si Basalt no arranca', async () => {
    cerebro = { ...conRutas, auto: true, elegido: false, lm: 'LM Studio' };
    responses.start_basalt = () => { throw 'No arranca.'; };
    render(<App />);
    await waitFor(() => expect(called('start_basalt').length).toBe(1));
    expect(await screen.findByText('LM Studio ✓')).toBeTruthy();
    expect(screen.queryByText(/No arranca/)).toBeNull();
  });

  it('en un equipo compatible Basalt va primero y se recomienda', async () => {
    cerebro = { ...sinCerebro, usa: 'basalt' };
    responses.get_hardware = () => ({ gpu: { name: 'RTX 4060', vramGib: 8 }, ramGib: 31.7, diskGib: 120, disk: 'C:', basaltProblem: null });
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Instalar Basalt' }));
    const botones = within(await screen.findByRole('group', { name: 'Cerebro que usarás' })).getAllByRole('button');
    expect(botones.map((b) => b.textContent)).toEqual(['Basalt (recomendado)', 'LM Studio o Bionic']);
  });

  const equipoBueno = () => ({ gpu: { name: 'RTX 4060', vramGib: 8 }, ramGib: 31.7, diskGib: 120, disk: 'C:', basaltProblem: null });

  it('primer arranque en un equipo compatible: abre el instalador una sola vez y sin errores', async () => {
    cerebro = { ...sinCerebro, usa: 'basalt', elegido: false, auto: true };
    responses.get_hardware = equipoBueno;
    responses.basalt_install_plan = () => ({ destino: 'C:\\Users\\x\\Basalt', necesarioBytes: 1, libreGib: 120, faltaVcredist: false, piezas: [] });
    const { unmount } = render(<App />);
    expect(await screen.findByText('Instalación automática')).toBeTruthy();
    expect(called('start_basalt')).toEqual([]);
    expect(screen.queryByText(/No hay carpeta|no encuentro/i)).toBeNull();
    unmount();
    cleanup();
    render(<App />);
    expect(await screen.findByText('Sin cerebro ✗')).toBeTruthy();
    expect(screen.queryByText('Instalación automática')).toBeNull();
  });

  it('primer arranque en un equipo que no sirve: enseña LM Studio primero', async () => {
    cerebro = { ...sinCerebro, usa: 'lm', elegido: false };
    responses.get_hardware = () => ({ gpu: null, ramGib: 16, diskGib: 120, disk: 'C:', basaltProblem: 'No detecto una GPU NVIDIA.' });
    render(<App />);
    const grupo = await screen.findByRole('group', { name: 'Cerebro que usarás' });
    expect(await screen.findByText(/Te recomiendo LM Studio/)).toBeTruthy();
    expect(within(grupo).getAllByRole('button').map((b) => b.textContent)).toEqual(['LM Studio o Bionic', 'Basalt']);
    expect(screen.getByRole('button', { name: 'Descargar LM Studio' })).toBeTruthy();
  });

  it('con Basalt ya instalado el primer arranque no abre la pestaña: lo enciende', async () => {
    cerebro = { ...conRutas, elegido: false, auto: true };
    render(<App />);
    await waitFor(() => expect(called('start_basalt').length).toBe(1));
    expect(screen.queryByRole('group', { name: 'Cerebro que usarás' })).toBeNull();
  });

  it('si Basalt no puede encenderse, el aviso ofrece usar LM Studio', async () => {
    cerebro = { ...conRutas, auto: true };
    responses.start_basalt = () => { throw 'Falta cuBLAS.'; };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Usar LM Studio' }));
    await waitFor(() => expect(called('save_brain_settings')).toEqual([
      { carpeta: 'C:\\basalt', modelo: 'C:\\m.basalt', usa: 'lm', auto: undefined }]));
  });

  it('si Basalt se cerró solo, la pestaña también ofrece usar LM Studio', async () => {
    cerebro = { ...conRutas, error: 'Basalt se cerró (1).\nfalta una DLL' };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Ver por qué' }));
    expect(await screen.findByText(/falta una DLL/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Usar LM Studio' }));
    await waitFor(() => expect(called('save_brain_settings').length).toBe(1));
  });

  it('la casilla se guarda al marcarla y no enciende en ese momento', async () => {
    cerebro = conRutas;
    render(<App />);
    fireEvent.click(await screen.findByText('Sin cerebro ✗'));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Encender Basalt al abrir Aura' }));
    await waitFor(() => expect(called('save_brain_settings')).toEqual([
      { carpeta: 'C:\\basalt', modelo: 'C:\\m.basalt', usa: 'basalt', auto: true }]));
    expect(called('start_basalt')).toEqual([]);
  });

  it('abre la última carpeta con su árbol, historial y modelos', async () => {
    render(<App />);
    expect(await screen.findByText('index.html')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Cambiar espacio de trabajo/ }).textContent).toContain('ws');
    expect(await screen.findByText('anterior')).toBeTruthy(); // historial en markdown
    await waitFor(() => expect((screen.getByLabelText('Modelo activo').parentElement!.querySelector('select') as HTMLSelectElement).value)
      .toBe('qwen3.6-35b-a3b'));
    expect(screen.getByText(/7,0 \/ 8,0 GB/)).toBeTruthy();
    fireEvent.click(screen.getByText('js'));
    fireEvent.click(await screen.findByText('app.js'));
    expect(screen.getByTestId('editor').textContent).toBe('C:\\ws\\js\\app.js');
  });

  it('guarda lo que se ve de cada carpeta y lo muestra igual al volver', async () => {
    const view = { items: [{ kind: 'run', id: 0, entries: [{ kind: 'note', note: { level: 'aviso', text: 'detalle guardado' } }] },
      { kind: 'agent', text: 'Hola **anterior**', time: '', status: 'FINISH' }], plan: [], problems: {}, changed: [], step: 1 };
    responses.load_chat_view = () => JSON.stringify(view);
    render(<App />);
    expect(await screen.findByText('detalle guardado')).toBeTruthy();
    await waitFor(() => expect(called('save_chat_view').length).toBeGreaterThan(0));
    expect(JSON.parse(called('save_chat_view').at(-1)?.view as string).items).toEqual(view.items);
    responses.load_chat_view = () => null;
  });

  it('envía una misión y muestra plan, pasos, confirmación y respuesta', async () => {
    render(<App />);
    await screen.findByText('index.html');
    await waitFor(() => expect(listeners.has('agent-event')).toBe(true));
    const box = screen.getByLabelText('Instrucción para el agente');
    fireEvent.change(box, { target: { value: 'mejora @index.html ', selectionStart: 19 } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));
    expect(called('process_user_prompt')[0]).toMatchObject({
      userMessage: 'mejora @index.html\n\n(Archivos que menciono: index.html)', workspacePath: 'C:\\ws', model: 'qwen3.6-35b-a3b',
    });
    emit('agent-event', { tipo: 'paso', paso: 1, herramienta: 'plan', detalle: '', resultado: 'OK', error: false, salida: '',
      plan: '- [x] 1. Estructura\n- [ ] 2. Verificar en el navegador' });
    emit('agent-event', { tipo: 'paso', paso: 2, herramienta: 'ver_pantalla', detalle: 'index.html', error: true,
      resultado: 'VISUAL: PROBLEMAS en index.html', salida: 'VISUAL: PROBLEMAS\n- texto tapado por el canvas' });
    expect(screen.getByText('1 de 2')).toBeTruthy();
    expect(screen.getByText('Verificar en el navegador')).toBeTruthy();
    expect(screen.getAllByText('texto tapado por el canvas').length).toBeGreaterThan(0); // tarjeta y panel de problemas
    emit('agent-ask-user', { id: 'q1', question: 'El agente quiere ejecutar:\nrmdir /s /q dist', options: ['Permitir', 'Bloquear'], context: '' });
    fireEvent.click(screen.getByRole('button', { name: 'Permitir' }));
    expect(called('submit_user_answer')[0]).toEqual({ id: 'q1', answer: 'Permitir' });
    await act(async () => missionDone(JSON.stringify({ status: 'FINISH', respuesta_conversacional: 'Hecho: **catálogo** listo' })));
    expect(await screen.findByText('catálogo')).toBeTruthy();
    expect(screen.queryByText('Sin terminar')).toBeNull();
    expect(called('save_chat_message').map((a) => (a?.message as { sender: string }).sender)).toEqual(['user', 'agent']);
  });

  it('durante una misión se puede escribir al agente sin detenerla', async () => {
    responses.send_indication = () => true;
    render(<App />);
    await screen.findByText('index.html');
    await waitFor(() => expect(listeners.has('agent-event')).toBe(true));
    const box = screen.getByLabelText('Instrucción para el agente') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'crea la tienda', selectionStart: 14 } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));
    fireEvent.change(box, { target: { value: 'usa fondo azul', selectionStart: 14 } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(box.value).toBe(''));
    expect(called('send_indication')).toEqual([{ text: 'usa fondo azul' }]);
    expect(called('process_user_prompt')).toHaveLength(1);
    expect(screen.getByText('usa fondo azul')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /Detener/ }).length).toBeGreaterThan(0);
  });

  it('con el agente trabajando no cambia de carpeta ni empieza otra conversación', async () => {
    localStorage.setItem('aura_recent_workspaces', JSON.stringify(['C:\\otra']));
    render(<App />);
    await screen.findByText('anterior');
    respuestaAsk = true;
    const box = screen.getByLabelText('Instrucción para el agente') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'crea la tienda', selectionStart: 14 } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    const input = screen.getByLabelText('Buscar archivo o comando');
    fireEvent.change(input, { target: { value: 'nueva conversación' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByText(/El agente está trabajando/)).toBeTruthy();
    expect(called('plugin:dialog|ask')).toHaveLength(0);
    expect(called('clear_chat_history')).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: 'Cambiar espacio de trabajo' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /otra/ }));
    await act(async () => undefined);
    expect(called('load_chat_history')).toHaveLength(1);
    expect(screen.getByText('crea la tienda')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /Detener/ }).length).toBeGreaterThan(0);
  });

  it('una misión sin terminar se marca como tal y conserva su resultado', async () => {
    render(<App />);
    await screen.findByText('index.html');
    await waitFor(() => expect(listeners.has('file-updated')).toBe(true));
    const box = screen.getByLabelText('Instrucción para el agente');
    fireEvent.change(box, { target: { value: 'crea la tienda', selectionStart: 14 } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));
    emit('agent-event', { tipo: 'paso', paso: 1, herramienta: 'verificar', detalle: '', resultado: 'VERIFICACIÓN (web): 1 ERRORES, 0 AVISOS',
      error: true, salida: '' });
    emit('file-updated', { path: 'C:\\ws\\index.html' });
    await act(async () => missionDone(JSON.stringify({ status: 'INCOMPLETE', respuesta_conversacional: 'Se alcanzó el máximo de 150 pasos.' })));
    expect((await screen.findByText('Sin terminar')).closest('.msg-agent')!.className).toContain('INCOMPLETE');
    const card = screen.getByRole('region', { name: 'Resultado de la misión' });
    expect(card.textContent).toContain('1 ERRORES');
    expect(card.textContent).toContain('1 archivo cambiado');
  });

  it('las preguntas del agente aceptan una opción o una respuesta libre, y el permiso muestra su motivo', async () => {
    render(<App />);
    await screen.findByText('index.html');
    await waitFor(() => expect(listeners.has('agent-ask-user')).toBe(true));
    emit('agent-ask-user', { id: 'p1', question: '¿En qué lenguaje?', options: ['Go', 'Rust'], context: 'pregunta' });
    expect(screen.getByText('El agente pregunta')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Rust' }));
    expect(called('submit_user_answer')[0]).toEqual({ id: 'p1', answer: 'Rust' });
    emit('agent-ask-user', { id: 'p2', question: '¿Puerto?', options: [], context: 'pregunta' });
    const caja = screen.getByLabelText('Respuesta al agente');
    fireEvent.change(caja, { target: { value: '9090' } });
    fireEvent.keyDown(caja, { key: 'Enter' });
    expect(called('submit_user_answer')[1]).toEqual({ id: 'p2', answer: '9090' });
    emit('agent-ask-user', { id: 'c1', question: 'El agente quiere conectarse o publicar fuera de este equipo:\nssh u@h "ls"',
      options: ['Permitir', 'Bloquear'], context: 'Agente Local' });
    expect(screen.getByText('¿Permitir este comando?')).toBeTruthy();
    expect(screen.getByText(/conectarse o publicar fuera de este equipo/)).toBeTruthy();
    expect(screen.getByText('ssh u@h "ls"')).toBeTruthy();
  });

  it('el modo se recuerda y viaja con la misión; al terminar se ve el resultado', async () => {
    render(<App />);
    await screen.findByText('index.html');
    await waitFor(() => expect(listeners.has('file-updated')).toBe(true));
    const mode = screen.getByLabelText('Modo') as HTMLSelectElement;
    expect(mode.value).toBe('asistido');
    fireEvent.change(mode, { target: { value: 'autonomo' } });
    expect(localStorage.getItem('aura_modo')).toContain('autonomo');
    fireEvent.click(screen.getByRole('button', { name: 'pedir desde el editor' }));
    const box = screen.getByLabelText('Instrucción para el agente') as HTMLTextAreaElement;
    expect(box.value).toBe('@index.html (líneas 2-4) ');
    fireEvent.change(box, { target: { value: `${box.value}añade un título`, selectionStart: 40 } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));
    expect(called('process_user_prompt')[0]).toMatchObject({ mode: 'autonomo' });
    emit('agent-event', { tipo: 'paso', paso: 1, herramienta: 'verificar', detalle: '', resultado: 'VERIFICACIÓN (web): 0 ERRORES, 0 AVISOS',
      error: false, salida: '' });
    emit('file-updated', { path: 'C:\\ws\\index.html' });
    await act(async () => missionDone(JSON.stringify({ status: 'FINISH', respuesta_conversacional: 'Hecho' })));
    const card = await screen.findByRole('region', { name: 'Resultado de la misión' });
    expect(card.textContent).toContain('0 ERRORES');
    expect(card.textContent).toContain('1 archivo cambiado');
    fireEvent.click(within(card).getByRole('button', { name: 'index.html' }));
    expect(screen.getByTestId('editor').textContent).toContain('C:\\ws\\index.html');
  });

  it('las acciones rápidas usan las órdenes del agente', async () => {
    render(<App />);
    await screen.findByText('index.html');
    fireEvent.click(screen.getByRole('button', { name: 'Verificar' }));
    await waitFor(() => expect(called('agent_order').some((a) => (a?.order as { tipo: string }).tipo === 'verificar')).toBe(true));
    expect(await screen.findByText(/0 ERRORES/)).toBeTruthy();
  });

  it('la paleta abre archivos y ejecuta comandos', async () => {
    render(<App />);
    await screen.findByText('index.html');
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    const input = screen.getByLabelText('Buscar archivo o comando');
    fireEvent.change(input, { target: { value: 'app' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.getByTestId('editor').textContent).toBe('C:\\ws\\js\\app.js');
  });

  it('nueva conversación pregunta antes y no borra nada si el usuario cancela', async () => {
    render(<App />);
    await screen.findByText('anterior');
    respuestaAsk = false;
    fireEvent.click(screen.getByRole('button', { name: 'Nueva conversación' }));
    await waitFor(() => expect(called('plugin:dialog|ask')).toHaveLength(1));
    expect(called('clear_chat_history')).toHaveLength(0);
    expect(screen.getByText('anterior')).toBeTruthy();
    respuestaAsk = true;
    fireEvent.click(screen.getByRole('button', { name: 'Nueva conversación' }));
    await waitFor(() => expect(called('clear_chat_history')).toHaveLength(1));
    await waitFor(() => expect(screen.queryByText('anterior')).toBeNull());
  });

  it('reabre una conversación anterior y se la recuerda al agente solo en el primer mensaje', async () => {
    responses.list_chats = () => [{ id: '1000', title: 'catálogo de la tienda', messages: 2 }];
    responses.open_chat = () => [{ sender: 'user', text: 'haz el catálogo', timestamp: '10:00' }];
    render(<App />);
    await screen.findByText('anterior');
    fireEvent.click(screen.getByRole('button', { name: 'Anteriores' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /catálogo de la tienda/ }));
    await screen.findByText('haz el catálogo');
    expect(called('open_chat')[0]).toMatchObject({ id: '1000' });
    const box = screen.getByLabelText('Instrucción para el agente');
    fireEvent.change(box, { target: { value: 'añade precios' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));
    expect(JSON.stringify(called('process_user_prompt')[0])).toContain('haz el catálogo');
    expect(called('save_chat_message')[0]).toMatchObject({ message: { text: 'añade precios' } });
  });

  it('el menú «Anteriores» se cierra al empezar una misión y no reaparece al terminar', async () => {
    responses.list_chats = () => [{ id: '1000', title: 'catálogo de la tienda', messages: 2 }];
    render(<App />);
    await screen.findByText('anterior');
    fireEvent.click(screen.getByRole('button', { name: 'Anteriores' }));
    await screen.findByRole('menu', { name: 'Conversaciones anteriores' });
    const box = screen.getByLabelText('Instrucción para el agente');
    fireEvent.change(box, { target: { value: 'añade precios' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(called('process_user_prompt')).toHaveLength(1));
    await act(async () => missionDone(JSON.stringify({ status: 'FINISH', respuesta_conversacional: 'Hecho' })));
    await screen.findByText('Hecho');
    expect(screen.queryByRole('menu', { name: 'Conversaciones anteriores' })).toBeNull();
  });

  it('al quedar listo Basalt elige su modelo y respeta el que elijas después', async () => {
    const antes = responses.get_models;
    responses.get_models = () => ['qwen3.6-35b-a3b', 'qwen4-nvfp4'];
    localStorage.setItem('aura_model', 'qwen3.6-35b-a3b');
    cerebro = { ...sinCerebro, basalt: 'ready', basaltModel: 'qwen4-nvfp4' };
    try {
      render(<App />);
      await screen.findByText('index.html');
      const select = screen.getByLabelText('Modelo activo').parentElement!.querySelector('select') as HTMLSelectElement;
      await waitFor(() => expect(select.value).toBe('qwen4-nvfp4'));
      fireEvent.change(select, { target: { value: 'qwen3.6-35b-a3b' } });
      expect(select.value).toBe('qwen3.6-35b-a3b');
    } finally { responses.get_models = antes; }
  });

  it('probar modelo dice si el elegido sirve y por qué', async () => {
    render(<App />);
    await screen.findByText('index.html');
    const select = screen.getByLabelText('Modelo activo').parentElement!.querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('qwen3.6-35b-a3b'));
    fireEvent.change(select, { target: { value: 'qwen3.5-9b' } });
    fireEvent.click(screen.getByRole('button', { name: 'Probar' }));
    const dialogo = await screen.findByRole('dialog', { name: 'Probar modelo' });
    expect(await within(dialogo).findByText('apto con límites')).toBeTruthy();
    expect(dialogo.textContent).toContain('lento en este equipo');
    expect(dialogo.textContent).toContain('como texto (las entiende el agente)');
    expect(called('probe_model')).toEqual([{ model: 'qwen3.5-9b' }]);
  });

  it('los motores complementarios se activan desde Configuración y enlazan a su repositorio', async () => {
    render(<App />);
    await screen.findByText('index.html');
    fireEvent.click(screen.getByRole('button', { name: 'Configuración' }));
    const seccion = await screen.findByRole('region', { name: 'Motores complementarios' });
    expect(await within(seccion).findByText('Sat-hibrido-rust')).toBeTruthy(); // la lista llega después que la sección
    expect(seccion.textContent).toContain('Usa Chronos-VFS');
    fireEvent.click(screen.getByRole('button', { name: 'Activar' }));
    await waitFor(() => expect(called('activate_addon')).toEqual([{ id: 'sat-hibrido' }]));
    fireEvent.click(screen.getByRole('button', { name: /Ver en GitHub/ }));
    await waitFor(() => expect(called('open_addon_repo')).toEqual([{ id: 'sat-hibrido' }]));
  });

  it('al volver a la ventana tras activar un motor, el panel muestra el estado nuevo', async () => {
    const antes = responses.get_addons;
    render(<App />);
    await screen.findByText('index.html');
    fireEvent.click(screen.getByRole('button', { name: 'Configuración' }));
    const seccion = await screen.findByRole('region', { name: 'Motores complementarios' });
    expect(await within(seccion).findByText('No activado')).toBeTruthy();
    responses.get_addons = () => (antes(undefined) as object[]).map((a) => ({ ...a, activo: true }));
    try {
      fireEvent.focus(window);
      expect(await within(seccion).findByText('✓ Activo')).toBeTruthy();
    } finally {
      responses.get_addons = antes;
    }
  });

  it('los servidores MCP y skills se gestionan desde Configuración y agregar uno pide confirmación', async () => {
    render(<App />);
    await screen.findByText('index.html');
    fireEvent.click(screen.getByRole('button', { name: 'Configuración' }));
    const seccion = await screen.findByRole('region', { name: 'Servidores MCP y skills' });
    expect(await within(seccion).findByText('web')).toBeTruthy();
    expect(seccion.textContent).toContain('mi-guia');
    fireEvent.change(within(seccion).getByLabelText('Cuándo usar web'), { target: { value: 'siempre' } });
    await waitFor(() => expect(called('set_mcp_mode')).toEqual([{ name: 'web', mode: 'siempre' }]));
    respuestaAsk = false;
    fireEvent.click(within(seccion).getByRole('button', { name: 'Agregar' }));
    await waitFor(() => expect(seccion.textContent).toContain('Memoria.'));
    await new Promise((r) => setTimeout(r, 20));
    expect(called('add_mcp_server')).toEqual([]); // sin confirmar no se agrega nada
    respuestaAsk = true;
    fireEvent.click(within(seccion).getByRole('button', { name: 'Agregar' }));
    await waitFor(() => expect(called('add_mcp_server')).toEqual([{ server: { nombre: 'memoria', command: 'npx', args: ['-y', 'x'] } }]));
    respuestaAsk = false;
    fireEvent.click(within(seccion).getAllByRole('button', { name: 'Desactivar' })[0]);
    await waitFor(() => expect(called('extension_action')).toEqual([{ action: 'mcp-desactivar', name: 'web' }]));
  });

  it('la búsqueda del panel no se repite cada vez que se consultan las cifras del equipo', async () => {
    render(<App />);
    await screen.findByText('index.html');
    fireEvent.keyDown(window, { key: 'f', ctrlKey: true, shiftKey: true });
    fireEvent.change(screen.getByLabelText('Buscar en el proyecto'), { target: { value: 'hola' } });
    await waitFor(() => expect(called('search_workspace')).toHaveLength(1));
    const consultas = called('get_system_stats').length;
    await waitFor(() => expect(called('get_system_stats').length).toBeGreaterThan(consultas), { timeout: 6000 });
    await new Promise((r) => setTimeout(r, 400)); // más que la espera de 250 ms antes de buscar
    expect(called('search_workspace')).toHaveLength(1);
  }, 12000);

  it('mientras se arrastra un separador la vista previa no se queda con el puntero', async () => {
    render(<App />);
    await screen.findByText('index.html');
    const [separador] = screen.getAllByRole('separator');
    for (const fin of ['pointerup', 'pointercancel']) {
      fireEvent.pointerDown(separador);
      expect(document.body.classList.contains('arrastrando')).toBe(true);
      fireEvent(window, new Event(fin));
      expect(document.body.classList.contains('arrastrando')).toBe(false);
    }
  });

  it('la terminal no tumba la interfaz aunque scrollIntoView devuelva una Promise (WebView2 reciente)', async () => {
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = vi.fn(() => Promise.resolve()) as never;
    try {
      render(<App />);
      await screen.findByText('index.html');
      fireEvent.click(screen.getByRole('tab', { name: 'Terminal' }));
      for (const comando of ['python saludo.py', 'git status']) {
        const caja = screen.getByLabelText('Comando');
        fireEvent.change(caja, { target: { value: comando } });
        fireEvent.submit(caja.closest('form')!);
        expect(await screen.findByText(new RegExp(`salida de ${comando}`))).toBeTruthy();
      }
      expect(screen.getAllByText(/código 0/)).toHaveLength(2);
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });
});
