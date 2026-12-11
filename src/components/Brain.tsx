import { useState } from 'react';
import { api, errorText, type BrainStatus } from '../lib/api';
import { Icon } from './Icon';

type Toast = (text: string, error?: boolean) => void;

const percent = (b: BrainStatus) => (b.percent == null ? '' : ` ${Math.round(b.percent)}%`);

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
      <p className="muted" style={{ margin: 0 }}>El «cerebro» es el programa que ejecuta el modelo. Con Bionic o LM Studio no hay que
        configurar nada aquí: ábrelo y carga un modelo.</p>
      <div className={brain && !brain.lm && !on ? 'warn' : 'ok'}>Ahora: {brainLabel(brain)}</div>
      <p className="muted" style={{ margin: 0 }}><strong>Basalt</strong> es opcional: necesita una GPU NVIDIA RTX 40. Aura solo lo ha
        probado con Qwen4 NVFP4.</p>
      {row('Carpeta de Basalt', carpeta, setFolder, true)}
      {row('Archivo del modelo (.basalt)', modelo, setModel, false)}
      {brain?.error && <pre className="err mono" style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{brain.error}</pre>}
      {on && !brain.mine && <div className="muted">Este Basalt no lo encendió Aura: ciérralo donde lo abriste.</div>}
    </div>
    <div className="dialog-foot">
      <button className="btn" disabled={working} onClick={() => void act(async () => {
        await api.saveBrain(carpeta, modelo);
        onToast('Cerebro guardado.');
      })}>Guardar</button>
      {brain?.mine
        ? <button className="btn primary" disabled={working || busy} onClick={() => void act(api.stopBasalt)}>Apagar Basalt</button>
        : <button className="btn primary" disabled={working || busy || on} onClick={() => void act(async () => {
          await api.saveBrain(carpeta, modelo);
          await api.startBasalt();
        })}>Encender Basalt</button>}
    </div>
  </>;
}
