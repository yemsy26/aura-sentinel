import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { confirmar } from '../lib/confirmar';
import { api, errorText, type Addon, type AgentSettings, type Extensions, type McpSuggestion, type BrainStatus, type ModelProbe, type ProfileSnapshot, type UserProfile } from '../lib/api';
import { BrainTab } from './Brain';
import { Icon, type IconName } from './Icon';

export interface PaletteCommand { id: string; label: string; icon: IconName; hint?: string; run: () => void }

export function CommandPalette({ commands, files, onOpenFile, onClose }: {
  commands: PaletteCommand[]; files: { path: string; label: string }[]; onOpenFile: (path: string) => void; onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    const cmd = q.startsWith('>') ? q.slice(1).trim() : q;
    const cmds = commands.filter((c) => c.label.toLowerCase().includes(cmd))
      .map((c) => ({ key: c.id, label: c.label, icon: c.icon, hint: c.hint, run: c.run }));
    if (q.startsWith('>')) return cmds;
    const fs = files.filter((f) => f.label.toLowerCase().includes(q)).slice(0, 40)
      .map((f) => ({ key: f.path, label: f.label, icon: 'file' as IconName, hint: 'archivo', run: () => onOpenFile(f.path) }));
    return q ? [...fs, ...cmds] : [...cmds, ...fs];
  }, [query, commands, files, onOpenFile]);
  useEffect(() => { setIndex(0); }, [query]);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [index]);
  const choose = (i: number) => { const item = items[i]; if (!item) return; onClose(); item.run(); };
  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="dialog palette" role="dialog" aria-label="Paleta de comandos" onMouseDown={(e) => e.stopPropagation()}>
        <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Archivo o comando (> solo comandos)"
          aria-label="Buscar archivo o comando"
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') { e.preventDefault(); setIndex((i) => Math.min(i + 1, items.length - 1)); }
            if (e.key === 'ArrowUp') { e.preventDefault(); setIndex((i) => Math.max(i - 1, 0)); }
            if (e.key === 'Enter') { e.preventDefault(); choose(index); }
            if (e.key === 'Escape') onClose();
          }} />
        <div className="palette-list" ref={list} role="listbox">
          {items.map((item, i) => (
            <button key={item.key} className="palette-item" role="option" aria-selected={i === index}
              onMouseEnter={() => setIndex(i)} onClick={() => choose(i)}>
              <Icon name={item.icon} className="muted" /><span className="ellipsis">{item.label}</span>
              {item.hint && <span className="hint">{item.hint}</span>}
            </button>
          ))}
          {!items.length && <div className="empty">Nada coincide.</div>}
        </div>
      </div>
    </div>
  );
}

const STYLES: [string, string][] = [['', 'Sin preferencia'], ['conciso', 'Conciso'], ['detallado', 'Detallado'], ['paso a paso', 'Paso a paso']];
const LANGUAGES: [string, string][] = [['', 'Sin preferencia'], ['es', 'Español'], ['en', 'English'], ['pt', 'Português']];

export function SettingsDialog({ initialTab, workspace, onClose, onToast, onEngineChanged, brain, busy, onBrainChanged }: {
  brain: BrainStatus | null; busy: boolean; onBrainChanged: () => void;
  initialTab: 'engine' | 'brain' | 'profile' | 'keys'; workspace: string | null; onClose: () => void;
  onToast: (t: string, error?: boolean) => void; onEngineChanged: () => void;
}) {
  const [tab, setTab] = useState(initialTab);
  const [engine, setEngine] = useState<AgentSettings | null>(null);
  const [folder, setFolder] = useState('');
  const [snapshot, setSnapshot] = useState<ProfileSnapshot | null>(null);
  const [profile, setProfile] = useState<UserProfile>({ autoRememberFacts: false });

  useEffect(() => {
    void api.agentSettings().then((s) => { setEngine(s); setFolder(s.carpeta); });
    void api.profile(workspace).then((s) => { setSnapshot(s); setProfile(s.profile); }).catch(() => undefined);
  }, [workspace]);

  const pickFolder = async () => {
    const { open } = await import('@tauri-apps/plugin-dialog');
    const dir = await open({ directory: true, defaultPath: folder || undefined });
    if (typeof dir === 'string') setFolder(dir);
  };
  const recheck = () => void api.agentSettings().then((s) => { setEngine(s); setFolder(s.carpeta); });
  const installEngine = async () => {
    try {
      await api.installEngine();
      onToast('Se abrió el instalador del motor en otra ventana. Cuando termine, pulsa «Comprobar de nuevo».');
    } catch (e) { onToast(errorText(e), true); }
  };
  const saveEngine = async () => {
    try {
      setEngine(await api.saveAgentSettings(folder));
      onToast('Carpeta de Agente Local guardada.');
      onEngineChanged();
    } catch (e) { onToast(errorText(e), true); }
  };
  const saveProfile = async () => {
    try { setProfile(await api.saveProfile(profile)); onToast('Perfil guardado.'); } catch (e) { onToast(errorText(e), true); }
  };
  const field = (key: keyof UserProfile, label: string, placeholder = '') => (
    <label className="field"><span>{label}</span>
      <input className="input" value={(profile[key] as string | null | undefined) ?? ''} placeholder={placeholder}
        onChange={(e) => setProfile({ ...profile, [key]: e.target.value || null })} />
    </label>
  );
  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="dialog" role="dialog" aria-label="Configuración" onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={(e) => { if (e.key === 'Escape') onClose(); }}>
        <div className="dialog-head">
          <h2 className="grow">Configuración</h2>
          <div className="seg">
            <button aria-pressed={tab === 'engine'} onClick={() => setTab('engine')}>Motor</button>
            <button aria-pressed={tab === 'brain'} onClick={() => setTab('brain')}>Cerebro</button>
            <button aria-pressed={tab === 'profile'} onClick={() => setTab('profile')}>Perfil</button>
            <button aria-pressed={tab === 'keys'} onClick={() => setTab('keys')}>Atajos</button>
          </div>
          <button className="icon-btn" aria-label="Cerrar" onClick={onClose}><Icon name="close" /></button>
        </div>
        {tab === 'brain' && <BrainTab brain={brain} busy={busy} onToast={onToast} onChanged={onBrainChanged} />}
        {tab === 'engine' && <>
          <div className="dialog-body">
            <p className="muted" style={{ margin: 0 }}>Las misiones las ejecuta <strong>Agente Local</strong> con el modelo del cerebro encendido (pestaña Cerebro).
              El modelo se elige en la barra superior; si no está cargado, el agente lo carga ajustado a la VRAM.</p>
            <label className="field"><span>Carpeta de Agente Local</span>
              <div className="field-row">
                <input className="input grow mono" value={folder} onChange={(e) => setFolder(e.target.value)} />
                <button className="btn" onClick={pickFolder}><Icon name="folder" />Elegir</button>
              </div>
            </label>
            {engine?.instalado && <div className="ok">✓ Motor instalado y listo</div>}
            {engine && !engine.instalado && engine.motor && (
              <div className="card" style={{ borderColor: 'var(--warn-line)' }}>
                <span className="warn">El motor está en esta carpeta pero falta instalarlo (su entorno de Python, las dependencias
                  y el registro en Bionic). Tarda unos minutos y solo se hace una vez.</span>
                <div className="field-row">
                  <button className="btn primary" onClick={installEngine}>Instalar motor</button>
                  <button className="btn" onClick={recheck}>Comprobar de nuevo</button>
                </div>
              </div>
            )}
            {engine && !engine.motor && <div className="err">✗ Aquí no está Agente Local (falta agente\__main__.py).</div>}
            {engine?.instalado && <Addons onToast={onToast} />}
            {engine?.instalado && <ExtensionsPanel onToast={onToast} />}
          </div>
          <div className="dialog-foot"><button className="btn primary" onClick={saveEngine} disabled={!folder.trim()}>Guardar</button></div>
        </>}
        {tab === 'profile' && <>
          <div className="dialog-body">
            <p className="muted" style={{ margin: 0 }}>Se comparte con el agente al empezar cada conversación, salvo el nombre. Se guarda solo en este equipo.</p>
            <div className="field-row">{field('displayName', 'Nombre')}
              <label className="field grow"><span>Idioma</span>
                <select className="input" value={profile.preferredLanguage ?? ''} onChange={(e) => setProfile({ ...profile, preferredLanguage: e.target.value || null })}>
                  {LANGUAGES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </label>
            </div>
            <div className="field-row">{field('city', 'Ciudad')}{field('homeCountry', 'País (código de 2 letras)', snapshot?.windowsRegionSuggestion ?? 'ES')}</div>
            <div className="field-row">{field('timeZone', 'Zona horaria', 'Europe/Madrid')}
              <label className="field grow"><span>Estilo de respuesta</span>
                <select className="input" value={profile.responseStyle ?? ''} onChange={(e) => setProfile({ ...profile, responseStyle: e.target.value || null })}>
                  {STYLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </label>
            </div>
            <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input type="checkbox" checked={profile.autoRememberFacts} onChange={(e) => setProfile({ ...profile, autoRememberFacts: e.target.checked })} />
              Recordar datos que diga explícitamente («me llamo…», «vivo en…»)
            </label>
          </div>
          <div className="dialog-foot">
            <button className="btn danger" onClick={async () => {
              if (!(await confirmar('¿Borrar el perfil local?'))) return;
              await api.clearProfile(); setProfile({ autoRememberFacts: false }); onToast('Perfil borrado.');
            }}>Borrar perfil</button>
            <button className="btn primary" onClick={saveProfile}>Guardar</button>
          </div>
        </>}
        {tab === 'keys' && <div className="dialog-body"><Shortcuts /></div>}
      </div>
    </div>
  );
}

export const SHORTCUTS: [string, string][] = [
  ['Ctrl+K / Ctrl+P', 'Paleta: archivos y comandos'], ['Ctrl+S', 'Guardar archivo'], ['Ctrl+L', 'Escribir al agente'],
  ['Ctrl+J', 'Mostrar u ocultar el panel inferior'], ['Ctrl+B', 'Mostrar u ocultar el panel lateral'],
  ['Ctrl+Shift+F', 'Buscar en el proyecto'], ['Ctrl+Shift+E', 'Explorador'], ['Ctrl+W', 'Cerrar pestaña'],
  ['Esc', 'Cerrar diálogos'],
];

/** La activación ocurre en otra ventana: al volver a la de Aura se lee de nuevo el estado real. */
function useLoadAndOnFocus(load: () => void) {
  useEffect(() => {
    load();
    window.addEventListener('focus', load);
    return () => window.removeEventListener('focus', load);
  }, []);
}

/** Motores complementarios: cada uno vive en su repositorio de GitHub y el usuario decide si lo activa. */
function Addons({ onToast }: { onToast: (t: string, error?: boolean) => void }) {
  const [addons, setAddons] = useState<Addon[] | null>(null);
  const load = () => void api.addons().then(setAddons).catch((e) => onToast(errorText(e), true));
  useLoadAndOnFocus(load);
  const activate = async (a: Addon) => {
    try {
      await api.activateAddon(a.id);
      onToast(`Se abrió la activación de ${a.nombre} en otra ventana. Al volver a Aura se comprueba sola.`);
    } catch (e) { onToast(errorText(e), true); }
  };
  const deactivate = async (a: Addon) => {
    try { setAddons(await api.deactivateAddon(a.id)); onToast(`${a.nombre} desactivado.`); } catch (e) { onToast(errorText(e), true); }
  };
  return (
    <section className="card" aria-label="Motores complementarios">
      <strong>Motores complementarios</strong>
      <span className="muted">Cerebros opcionales: cada uno vive en su repositorio de GitHub. Al activarlo se descarga su
        versión publicada (o se compila desde el código) y el agente gana sus herramientas.</span>
      {addons?.map((a) => (
        <div key={a.id} className="addon">
          <div className="field-row">
            <strong className="grow">{a.nombre}</strong>
            {a.activo ? <span className="ok">✓ Activo</span> : <span className="muted">No activado</span>}
          </div>
          <span className="muted">{a.aporta}</span>
          {a.usa.map((u) => <span key={u.nombre} className="muted">Usa {u.nombre}: {u.papel}.</span>)}
          {a.origen && <span className="muted mono">{a.origen}</span>}
          <div className="field-row">
            {a.activo
              ? <button className="btn" onClick={() => void deactivate(a)}>Desactivar</button>
              : <button className="btn primary" onClick={() => void activate(a)}>Activar</button>}
            <button className="btn" onClick={() => void api.openAddonRepo(a.id).catch((e) => onToast(errorText(e), true))}>
              <Icon name="external" />Ver en GitHub</button>
            <button className="btn" onClick={load}>Comprobar de nuevo</button>
          </div>
        </div>
      ))}
    </section>
  );
}

/** Servidores MCP y skills del usuario: se guardan en la instalación del motor y valen desde la siguiente misión. */
function ExtensionsPanel({ onToast }: { onToast: (t: string, error?: boolean) => void }) {
  const [ext, setExt] = useState<Extensions | null>(null);
  const [name, setName] = useState('');
  const [command, setCommand] = useState('');
  const [args, setArgs] = useState('');
  const [skillName, setSkillName] = useState('');
  const [skillText, setSkillText] = useState('');
  useLoadAndOnFocus(() => void api.extensions().then(setExt).catch((e) => onToast(errorText(e), true)));
  const run = async (job: () => Promise<Extensions>, done: string) => {
    try { setExt(await job()); onToast(done); return true; } catch (e) { onToast(errorText(e), true); return false; }
  };
  const addServer = async (nombre: string, comando: string, argumentos: string[]) => {
    const orden = [comando, ...argumentos].join(' ');
    const sure = await confirmar(`Un servidor MCP es un programa que se ejecutará en este equipo cada vez que Aura lo use.\n\n`
      + `Se agregará «${nombre}» con la orden:\n${orden}\n\n¿Confías en él?`);
    if (!sure) return false;
    return run(() => api.addMcpServer({ nombre, command: comando, args: argumentos }), `Servidor ${nombre} agregado.`);
  };
  const suggest = (c: McpSuggestion) => void addServer(c.nombre, c.command, c.args);
  const custom = async () => {
    const lineas = args.split('\n').map((l) => l.trim()).filter(Boolean);
    if (await addServer(name.trim(), command.trim(), lineas)) { setName(''); setCommand(''); setArgs(''); }
  };
  const remove = async (kind: 'mcp' | 'skill', n: string) => {
    if (await confirmar(`¿Quitar ${kind === 'mcp' ? 'el servidor' : 'el skill'} «${n}»?`)) {
      void run(() => api.extensionAction(`${kind}-quitar`, n), `«${n}» quitado.`);
    }
  };
  const addSkill = async () => {
    if (await run(() => api.addSkill(skillName.trim(), skillText), `Skill ${skillName.trim()} agregado.`)) {
      setSkillName(''); setSkillText('');
    }
  };
  return (
    <section className="card" aria-label="Servidores MCP y skills">
      <strong>Servidores MCP</strong>
      <span className="muted">Herramientas externas para el agente. Cada servidor es un programa que se ejecuta aquí: agrega solo
        los que conozcas. Los cambios valen desde la siguiente misión. En «Automático» el servidor solo se ofrece (y se
        arranca) cuando la orden lo nombra, menciona su tema o el proyecto tiene sus archivos (máximo 3 a la vez): así no
        saturan al modelo.</span>
      {ext?.mcp.length === 0 && <span className="muted">Ninguno configurado.</span>}
      {ext?.mcp.map((m) => (
        <div key={m.nombre} className="addon">
          <div className="field-row">
            <strong className="grow">{m.nombre}</strong>
            {m.activo ? <span className="ok">✓ Activo</span> : <span className="muted">Desactivado</span>}
          </div>
          <span className="muted mono">{m.command}{m.args ? ` (+${m.args} argumentos)` : ''}{m.claves.length ? ` · claves: ${m.claves.join(', ')}` : ''}</span>
          <div className="field-row">
            <button className="btn" onClick={() => void run(() => api.extensionAction(m.activo ? 'mcp-desactivar' : 'mcp-activar', m.nombre),
              `${m.nombre} ${m.activo ? 'desactivado' : 'activado'}.`)}>{m.activo ? 'Desactivar' : 'Activar'}</button>
            {m.modo && <select className="input" aria-label={`Cuándo usar ${m.nombre}`} value={m.modo}
              onChange={(e) => void run(() => api.setMcpMode(m.nombre, e.target.value as 'siempre' | 'auto'),
                `${m.nombre}: ${e.target.value === 'auto' ? 'automático según la tarea' : 'siempre disponible'}.`)}>
              <option value="siempre">Siempre disponible</option>
              <option value="auto">Automático (según la tarea)</option>
            </select>}
            <button className="btn" onClick={() => void remove('mcp', m.nombre)}>Quitar</button>
          </div>
        </div>
      ))}
      {ext && ext.catalogo.length > 0 && <>
        <span className="muted">Sugeridos (necesitan npx o uvx instalado):</span>
        {ext.catalogo.map((c) => (
          <div key={c.nombre} className="field-row">
            <span className="grow"><strong>{c.nombre}</strong> <span className="muted">{c.aporta}</span></span>
            <button className="btn" onClick={() => suggest(c)}>Agregar</button>
          </div>
        ))}
      </>}
      <details>
        <summary>Agregar otro servidor</summary>
        <label className="field"><span>Nombre (minúsculas y guiones)</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="field"><span>Programa</span>
          <input className="input mono" value={command} onChange={(e) => setCommand(e.target.value)} placeholder="npx" /></label>
        <label className="field"><span>Argumentos (uno por línea)</span>
          <textarea className="input mono" rows={3} value={args} onChange={(e) => setArgs(e.target.value)} /></label>
        <button className="btn" disabled={!name.trim() || !command.trim()} onClick={() => void custom()}>Agregar servidor</button>
      </details>
      <strong>Skills</strong>
      <span className="muted">Guías propias que el agente puede abrir cuando la tarea las pide.</span>
      {ext?.skills.length === 0 && <span className="muted">Ninguno.</span>}
      {ext?.skills.map((k) => (
        <div key={k.nombre} className="addon">
          <div className="field-row">
            <strong className="grow">{k.nombre}</strong>
            {k.activo ? <span className="ok">✓ Activo</span> : <span className="muted">Desactivado</span>}
          </div>
          {k.descripcion && <span className="muted">{k.descripcion}</span>}
          <div className="field-row">
            <button className="btn" onClick={() => void run(() => api.extensionAction(k.activo ? 'skill-desactivar' : 'skill-activar', k.nombre),
              `${k.nombre} ${k.activo ? 'desactivado' : 'activado'}.`)}>{k.activo ? 'Desactivar' : 'Activar'}</button>
            {!k.carpeta && <button className="btn" onClick={() => void remove('skill', k.nombre)}>Quitar</button>}
          </div>
        </div>
      ))}
      <details>
        <summary>Agregar un skill</summary>
        <label className="field"><span>Nombre (minúsculas, números, guiones)</span>
          <input className="input" value={skillName} onChange={(e) => setSkillName(e.target.value)} /></label>
        <label className="field"><span>Contenido (la primera línea es su descripción)</span>
          <textarea className="input" rows={6} value={skillText} onChange={(e) => setSkillText(e.target.value)} /></label>
        <button className="btn" disabled={!skillName.trim() || !skillText.trim()} onClick={() => void addSkill()}>Agregar skill</button>
      </details>
    </section>
  );
}

const FORMATO = { nativo: 'nativas (las convierte el servidor)', texto: 'como texto (las entiende el agente)', ninguno: 'no llamó a ninguna' };

/** «Probar modelo»: si el modelo sirve para el agente en este equipo, y por qué. */
export function ModelProbeDialog({ model, onClose, onDone, probe = api.probeModel }: {
  model: string; onClose: () => void; onDone?: () => void; probe?: (model: string) => Promise<ModelProbe>;
}) {
  const [result, setResult] = useState<ModelProbe | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let vivo = true;
    probe(model).then((r) => { if (vivo) setResult(r); }).catch((e) => { if (vivo) setError(errorText(e)); }).finally(() => onDone?.());
    return () => { vivo = false; };
  }, [model]); // eslint-disable-line react-hooks/exhaustive-deps
  const d = result?.detalles;
  const fila = (k: string, v: string | number | null | undefined) => (v === undefined || v === null || v === '' ? null
    : <Fragment key={k}><span className="dim">{k}</span><span>{v}</span></Fragment>);
  const tono = result?.veredicto === 'apto' ? 'ok' : result?.veredicto === 'no apto' ? 'err' : 'warn';
  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="dialog" role="dialog" aria-label="Probar modelo" onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={(e) => { if (e.key === 'Escape') onClose(); }}>
        <div className="dialog-head">
          <h2 className="grow">Probar modelo</h2>
          <button className="icon-btn" aria-label="Cerrar" onClick={onClose}><Icon name="close" /></button>
        </div>
        <div className="dialog-body">
          {!result && !error && <p className="muted" style={{ margin: 0 }}>Probando <strong>{model}</strong>… Si no está cargado, se carga
            ajustado a tu VRAM (puede tardar unos minutos) y se le pide crear un archivo con una herramienta y terminar,
            como en una misión.</p>}
          {error && <p className="err" role="alert" style={{ margin: 0 }}>{error}</p>}
          {result && <>
            <p style={{ margin: 0 }}><span className={`probe-verdict ${tono}`}>{result.veredicto}</span> <strong>{d?.nombre ?? result.modelo}</strong></p>
            {result.motivos.length > 0 && <ul className="probe-list err">{result.motivos.map((m) => <li key={m}>{m}</li>)}</ul>}
            {result.limites.length > 0 && <ul className="probe-list warn">{result.limites.map((m) => <li key={m}>{m}</li>)}</ul>}
            <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '4px 14px', fontSize: 13 }}>
              {fila('Tamaño', d?.tamano_gb ? `${d.tamano_gb} GB${d.cuantizacion ? ` (${d.cuantizacion})` : ''}` : undefined)}
              {fila('Memoria', d?.memoria)}
              {fila('Contexto', d?.contexto ? `${d.contexto.toLocaleString('es')} tokens${d.contexto_max ? ` (máx. ${d.contexto_max.toLocaleString('es')})` : ''}` : undefined)}
              {fila('Velocidad', d?.tokens_s ? `~${d.tokens_s} tokens/s` : undefined)}
              {fila('Herramientas', d?.formato ? FORMATO[d.formato] : undefined)}
              {fila('Razonamiento', d?.razonamiento ? (d.razonamiento.includes('off') ? 'se puede apagar' : 'siempre activo') : undefined)}
              {fila('Duración', result.segundos !== undefined ? `${result.segundos} s` : undefined)}
            </div>
          </>}
        </div>
      </div>
    </div>
  );
}

export function Shortcuts() {
  return (
    <div className="shortcuts" style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '6px 18px' }}>
      {SHORTCUTS.map(([k, d]) => <Fragment key={k}><span className="kbd" style={{ color: 'var(--accent-soft)' }}>{k}</span><span>{d}</span></Fragment>)}
    </div>
  );
}
