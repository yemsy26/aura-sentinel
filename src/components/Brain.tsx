import { useEffect, useState } from 'react';
import { api, errorText, type BrainStatus, type Hardware } from '../lib/api';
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

export function BrainTab({ brain, busy, onToast, onChanged }: {
  brain: BrainStatus | null; busy: boolean; onToast: Toast; onChanged: () => void;
}) {
  const [folder, setFolder] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [choice, setChoice] = useState<BrainStatus['usa'] | null>(null);
  const [hardware, setHardware] = useState<Hardware | null>(null);
  useEffect(() => { void api.hardware().then(setHardware).catch(() => undefined); }, []);
  const usa = choice ?? brain?.usa ?? 'lm';
  const carpeta = folder ?? brain?.carpeta ?? '';
  const modelo = model ?? brain?.modelo ?? '';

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
            : 'Puedes usar LM Studio (o Bionic) o Basalt. No cargues un modelo en los dos a la vez.'}</span>
      </div>}
      <div className="seg" role="group" aria-label="Cerebro que usarás">
        <button aria-pressed={usa === 'lm'} disabled={!brain} onClick={() => choose('lm')}>LM Studio o Bionic</button>
        <button aria-pressed={usa === 'basalt'} disabled={!brain} onClick={() => choose('basalt')}>Basalt</button>
      </div>
      {usa === 'lm' ? <>
        <p className="muted" style={{ margin: 0 }}>Instálalo, descarga en él un modelo y cárgalo. Aura lo detecta sola.</p>
        <div><button className="btn" onClick={() => open('lmstudio')}>Descargar LM Studio</button></div>
      </> : <>
        <p className="muted" style={{ margin: 0 }}>Basalt es opcional y solo para GPU NVIDIA RTX 40. Descarga el programa y un
          modelo, y elige aquí dónde quedaron. Además necesita Python 3.12, Visual C++ Redistributable y cuBLAS 13.</p>
        <div><button className="btn" onClick={() => open('basalt')}>Descargar Basalt (versión probada)</button></div>
        {row('Carpeta de Basalt', carpeta, setFolder, true)}
        {row('Archivo del modelo (.basalt)', modelo, setModel, false)}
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
