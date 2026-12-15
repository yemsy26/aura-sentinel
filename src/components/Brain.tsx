import { useEffect, useState } from 'react';
import { api, errorText, onInstallStep, type BrainStatus, type Hardware, type InstallPlan, type InstallStep } from '../lib/api';
import { Icon } from './Icon';

type Toast = (text: string, error?: boolean) => void;

const percent = (b: BrainStatus) => (b.percent == null ? '' : ` ${Math.round(b.percent)}%`);

/** Packs de Basalt publicados en Hugging Face (tamaños de 2026-12-11). Aura solo ha probado el primero. */
const MODELS: [name: string, gib: number, repo: string, note?: string][] = [
  ['Qwen4 35B NVFP4', 32.0, 'Qwen4-35B-A3B', 'probado con Aura'],
  ['Qwen3.6 35B NVFP4', 21.1, 'Qwen3.6-35B-A3B'],
  ['Qwen3.8 27B NVFP4', 19.7, 'Qwen3.8-27B'],
  ['Inkling 2 Mini', 18.3, 'Inkling-2-Mini'],
  ['Gemma 4 12B', 13.4, 'Gemma-4'],
  ['Gemma 4 26B', 17.2, 'Gemma-4'],
  ['Gemma 4 31B', 24.3, 'Gemma-4'],
  ['Qwen4 35B MXFP8', 57.6, 'Qwen4-35B-A3B'],
  ['Qwen3.8 Flash Next (el menor)', 65.6, 'Qwen3.8-Flash-Next'],
  ['Hy4 flash', 147.8, 'Hy4-flash'],
  ['DeepSeek V4.1 Flash (el menor)', 242.1, 'DeepSeek-V4.1-Flash-1017'],
];

const gb = (n: number) => n.toLocaleString('es', { maximumFractionDigits: 1 });

/** Medido: el pack de 32 GiB ocupa casi toda la RAM y la VRAM de un equipo de 32 + 8 GB. */
export const fits = (gib: number, hw: Hardware) => gib <= hw.ramGib + (hw.gpu?.vramGib ?? 0) - 7;

/** Qué cerebro responde, para la barra inferior. */
export function brainLabel(b: BrainStatus | null): string {
  if (!b) return 'Cerebro';
  const names = [
    b.lm && `${b.lm} ✓`,
    b.basalt === 'ready' && 'Basalt ✓',
    b.basalt === 'starting' && `Basalt arrancando${percent(b)}`,
  ].filter(Boolean);
  return names.join(' · ') || 'Sin cerebro ✗';
}

/** Instala Basalt y el modelo probado; antes enseña cada pieza y pide confirmación. */
function Installer({ onToast, onInstalled, open }: {
  onToast: Toast; onInstalled: (carpeta: string, modelo: string, faltaVcredist: boolean) => Promise<boolean> | void; open: (page: string) => void;
}) {
  const [dest, setDest] = useState('');
  const [plan, setPlan] = useState<InstallPlan | null>(null);
  const [step, setStep] = useState<InstallStep | null>(null);
  const [installing, setInstalling] = useState(false);
  const [needsRuntime, setNeedsRuntime] = useState(false);
  useEffect(() => {
    // Con la ventana reabierta a mitad de una instalación, el siguiente aviso vuelve a mostrar el avance.
    const listening = onInstallStep((s) => setStep(s.paso ? s : null));
    return () => void listening.then((stop) => stop()).catch(() => undefined);
  }, []);

  const load = async (carpeta: string) => {
    try { setPlan(await api.installPlan(carpeta)); } catch (e) { setPlan(null); onToast(errorText(e), true); }
  };
  const choose = async () => {
    const { open: dialog } = await import('@tauri-apps/plugin-dialog');
    const chosen = await dialog({ directory: true, defaultPath: plan?.destino });
    if (typeof chosen === 'string') { setDest(chosen); await load(chosen); }
  };
  const run = async () => {
    setInstalling(true);
    try {
      const done = await api.installBasalt(dest);
      setNeedsRuntime(done.faltaVcredist);
      setPlan(null);
      const started = await onInstalled(done.carpeta, done.modelo, done.faltaVcredist);
      onToast(started ? 'Basalt instalado. Encendiéndose…' : 'Basalt instalado. Pulsa «Encender Basalt».');
    } catch (e) { onToast(errorText(e), true); }
    setInstalling(false);
    setStep(null);
  };
  const size = (bytes: number) => bytes >= 1 << 30 ? `${gb(bytes / 1024 ** 3)} GB` : bytes ? `${gb(bytes / 1024 ** 2)} MB` : 'según lo que falte';
  const running = installing || !!step;

  return <div className="card">
    <strong>Instalación automática</strong>
    {needsRuntime && <>
      <span className="warn">Falta Visual C++ Redistributable: instálalo desde Microsoft antes de encender.</span>
      <div><button className="btn small" onClick={() => open('vcredist')}>Página de Microsoft</button></div>
    </>}
    {running ? <>
      <span role="status">{step ? step.paso : 'Preparando…'}
        {step && step.total > 0 && ` · ${Math.floor((step.hecho / step.total) * 100)} % de ${size(step.total)}`}</span>
      {step && step.total > 0 && <progress value={step.hecho} max={step.total} style={{ width: '100%' }} />}
      <div><button className="btn small" onClick={() => void api.cancelInstall()}>Cancelar</button></div>
    </> : !plan ? <>
      <span className="muted">Aura descarga Basalt y el modelo probado. Antes te enseña qué va a bajar.</span>
      <div><button className="btn" onClick={() => void load(dest)}>Instalar Basalt</button></div>
    </> : <>
      <div className="card-head">
        <span className="grow mono">{plan.destino}</span>
        <button className="btn small" onClick={() => void choose()}>Cambiar carpeta</button>
      </div>
      {plan.piezas.map((p) => <div className="card-head" key={p.nombre}>
        <span className="grow">{p.nombre} <span className="muted">· {size(p.bytes)} · {p.origen}</span></span>
        <span className={p.hecho ? 'ok' : 'muted'}>{p.hecho ? 'ya está' : 'se descarga'}</span>
      </div>)}
      <span className="muted">Faltan por ocupar unos {size(plan.necesarioBytes)}
        {plan.libreGib != null && ` y hay ${gb(plan.libreGib)} GB libres`}. Cada archivo se comprueba; si se corta, continúa.
        {plan.faltaVcredist && ' Además falta Visual C++ Redistributable, que se instala aparte.'}</span>
      <div className="field-row">
        <button className="btn primary" onClick={() => void run()}>Confirmar e instalar</button>
        <button className="btn" onClick={() => setPlan(null)}>Ahora no</button>
      </div>
    </>}
  </div>;
}

export function BrainTab({ brain, busy, onToast, onChanged }: {
  brain: BrainStatus | null; busy: boolean; onToast: Toast; onChanged: () => void;
}) {
  const [folder, setFolder] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [choice, setChoice] = useState<BrainStatus['usa'] | null>(null);
  const [hardware, setHardware] = useState<Hardware | null>(null);
  const [autoChoice, setAutoChoice] = useState<boolean | null>(null);
  useEffect(() => { void api.hardware().then(setHardware).catch(() => undefined); }, []);
  const usa = choice ?? brain?.usa ?? 'lm';
  const carpeta = folder ?? brain?.carpeta ?? '';
  const modelo = model ?? brain?.modelo ?? '';
  const auto = autoChoice ?? !!brain?.auto;

  const pick = async (directory: boolean) => {
    const { open } = await import('@tauri-apps/plugin-dialog');
    const chosen = await open(directory
      ? { directory: true, defaultPath: carpeta || undefined }
      : { defaultPath: modelo || undefined, filters: [{ name: 'Modelo de Basalt', extensions: ['basalt'] }] });
    if (typeof chosen === 'string') (directory ? setFolder : setModel)(chosen);
  };
  const act = async (action: () => Promise<unknown>) => {
    setWorking(true);
    try { await action(); } catch (e) { onToast(errorText(e), true); }
    setWorking(false);
    onChanged();
  };
  const choose = (next: BrainStatus['usa']) => {
    setChoice(next);
    void act(() => api.saveBrain(carpeta, modelo, next));
  };
  const open = (page: string) => void api.openBrainPage(page).catch((e) => onToast(errorText(e), true));
  const row = (label: string, value: string, set: (v: string) => void, directory: boolean) => (
    <label className="field"><span>{label}</span>
      <div className="field-row">
        <input className="input grow mono" aria-label={label} value={value} onChange={(e) => set(e.target.value)} />
        <button className="btn" onClick={() => void pick(directory)}><Icon name="folder" />Elegir</button>
      </div>
    </label>
  );
  const on = !!brain && brain.basalt !== 'off';
  const basaltOk = !!hardware && !hardware.basaltProblem;
  // En un equipo que no sirve para Basalt, LM Studio va primero: es el camino que se enseña.
  const seg: { id: BrainStatus['usa']; label: string }[] = [
    { id: 'basalt', label: basaltOk ? 'Basalt (recomendado)' : 'Basalt' },
    { id: 'lm', label: 'LM Studio o Bionic' },
  ];
  if (hardware?.basaltProblem) seg.reverse();
  return <>
    <div className="dialog-body">
      <p className="muted" style={{ margin: 0 }}>El «cerebro» es el programa que ejecuta el modelo en tu equipo.</p>
      <div className={brain && !brain.lm && !on ? 'warn' : 'ok'}>Ahora: {brainLabel(brain)}</div>
      {hardware && <div className="card">
        <strong>Tu equipo</strong>
        <span>{hardware.gpu ? `${hardware.gpu.name} · ${gb(hardware.gpu.vramGib)} GB de VRAM` : 'No detecto GPU NVIDIA'}
          {' · '}{gb(hardware.ramGib)} GB de RAM
          {hardware.diskGib != null && ` · ${gb(hardware.diskGib)} GB libres en ${hardware.disk}`}</span>
        <span className={hardware.basaltProblem ? 'warn' : 'muted'}>
          {hardware.basaltProblem
            ? `Te recomiendo LM Studio. Basalt no sirve aquí: ${hardware.basaltProblem}`
            : 'Basalt es el cerebro de Aura y aquí funciona. LM Studio (o Bionic) sirve para probar otros modelos; no cargues un modelo en los dos a la vez.'}</span>
      </div>}
      <div className="seg" role="group" aria-label="Cerebro que usarás">
        {seg.map((s) => <button key={s.id} aria-pressed={usa === s.id} disabled={!brain} onClick={() => choose(s.id)}>{s.label}</button>)}
      </div>
      {usa === 'lm' ? <>
        <p className="muted" style={{ margin: 0 }}>Instálalo, descarga en él un modelo y cárgalo. Aura lo detecta sola.</p>
        <div><button className="btn" onClick={() => open('lmstudio')}>Descargar LM Studio</button></div>
      </> : <>
        <p className="muted" style={{ margin: 0 }}>Basalt corre en GPU NVIDIA RTX 40 con 8 GB o más. Si ya lo tienes,
          elige abajo dónde está; si no, instálalo aquí.</p>
        {hardware && !hardware.basaltProblem && <Installer onToast={onToast} open={open} onInstalled={async (c, m, falta) => {
          setFolder(c);
          setModel(m);
          // Instalado, se enciende solo; sin Visual C++ no arrancaría, así que ahí espera.
          let started = false;
          try {
            await api.saveBrain(c, m, 'basalt');
            if (!falta && !busy && !on) { await api.startBasalt(); started = true; }
          } catch (e) { onToast(errorText(e), true); }
          onChanged();
          return started;
        }} />}
        <div><button className="btn" onClick={() => open('basalt')}>Descargar Basalt a mano (versión probada)</button></div>
        {row('Carpeta de Basalt', carpeta, setFolder, true)}
        {row('Archivo del modelo (.basalt)', modelo, setModel, false)}
        <label className="field-row">
          <input type="checkbox" checked={auto} disabled={!brain} onChange={(e) => {
            const next = e.target.checked;
            setAutoChoice(next);
            void act(() => api.saveBrain(carpeta, modelo, usa, next));
          }} />
          <span>Encender Basalt al abrir Aura</span>
        </label>
        <span className="muted">Al encender, los demás .basalt de su carpeta quedan también en el selector de modelo. Basalt
          carga uno a la vez: cambiar de modelo tarda lo que tarde en leerlo del disco.</span>
        <div className="card">
          <strong>Modelos para Basalt</strong>
          <span className="muted">«Cabe» es justo: con el modelo probado quedaron 3 GB de RAM libres en un equipo
            de 32 GB. Cierra otros programas antes de encender.</span>
          {MODELS.map(([name, size, repo, note]) => <div className="card-head" key={name}>
            <span className="grow">{name} <span className="muted">· {gb(size)} GB · {note ?? 'sin probar con Aura'}</span></span>
            {hardware && <span className={fits(size, hardware) ? 'ok' : 'warn'}>{fits(size, hardware) ? 'cabe' : 'no cabe en memoria'}</span>}
            <button className="btn small" aria-label={`Página de ${name}`} onClick={() => open(repo)}>Ver</button>
          </div>)}
        </div>
      </>}
      {brain?.error && <pre className="err mono" style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{brain.error}</pre>}
      {brain?.error && usa === 'basalt' && <div><button className="btn" disabled={working} onClick={() => choose('lm')}>Usar LM Studio</button></div>}
      {on && !brain.mine && <div className="muted">Este Basalt no lo encendió Aura: ciérralo donde lo abriste.</div>}
    </div>
    <div className="dialog-foot">
      {usa === 'basalt' && <button className="btn" disabled={working} onClick={() => void act(async () => {
        await api.saveBrain(carpeta, modelo, usa);
        onToast('Cerebro guardado.');
      })}>Guardar</button>}
      {brain?.mine
        ? <button className="btn primary" disabled={working || busy} onClick={() => void act(api.stopBasalt)}>Apagar Basalt</button>
        : usa === 'basalt' && <button className="btn primary" disabled={working || busy || on} onClick={() => void act(async () => {
          await api.saveBrain(carpeta, modelo, usa);
          await api.startBasalt();
        })}>Encender Basalt</button>}
    </div>
  </>;
}
