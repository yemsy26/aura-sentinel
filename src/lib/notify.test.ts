import { afterEach, describe, expect, it, vi } from 'vitest';

const invoke = vi.fn(async () => null);
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn() }));

const { alertUser, firstLine } = await import('./notify');

afterEach(() => { vi.restoreAllMocks(); invoke.mockClear(); });

describe('aviso al terminar', () => {
  it('muestra la notificación de Windows solo si Aura no está delante', () => {
    const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(true);
    alertUser('Aura terminó', 'x');
    expect(invoke).not.toHaveBeenCalled();
    focus.mockReturnValue(false);
    alertUser('Aura terminó', 'x');
    expect(invoke).toHaveBeenCalledWith('show_notice', { title: 'Aura terminó', body: 'x' });
  });

  it('resume la respuesta en una línea sin marcas', () => {
    expect(firstLine('\n## **Listo**, `app.py`\nmás')).toBe('Listo, app.py');
  });
});
