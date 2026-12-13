// Aviso cuando el agente termina o pregunta: un timbre suave propio y, si Aura no está delante, la notificación de Windows.
import { api } from './api';

/** Timbre de Aura: tres notas suaves que suben (mi, si, sol#). Se genera aquí; no hay archivo de audio. */
export function chime(): void {
  const Ctx = window.AudioContext;
  if (!Ctx) return;
  const audio = new Ctx();
  [659.25, 987.77, 1661.22].forEach((frequency, i) => {
    const at = audio.currentTime + i * 0.11;
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    tone.frequency.value = frequency;
    volume.gain.setValueAtTime(0, at);
    volume.gain.linearRampToValueAtTime(0.08, at + 0.02);
    volume.gain.exponentialRampToValueAtTime(0.001, at + 0.5);
    tone.connect(volume).connect(audio.destination);
    tone.start(at);
    tone.stop(at + 0.55);
  });
  setTimeout(() => void audio.close(), 1200);
}

/** Primera línea con texto, sin marcas de Markdown: es lo que cabe en la notificación. */
export function firstLine(text: string): string {
  return text.split('\n').map((l) => l.replace(/[#*`_>]+/g, '').trim()).find(Boolean) ?? '';
}

export function alertUser(title: string, body: string): void {
  try { chime(); } catch { /* sin audio */ }
  if (!document.hasFocus()) void api.notice(title, body).catch(() => undefined);
}
