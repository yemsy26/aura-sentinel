// Node lo carga antes que un script nuevo o cambiado en la tarea (agente/propio.py): no deja borrar lo que ya estaba en el
// proyecto. Igual que sitecustomize.py; no es un sandbox.
'use strict';
const fs = require('fs');
const path = require('path');

(function instalar() {
  let datos;
  try {
    datos = JSON.parse(fs.readFileSync(process.env.AURA_PREVIOS, 'utf8'));
  } catch {
    return;
  }
  const raiz = path.resolve(datos.raiz).toLowerCase();
  const rutas = new Set(datos.rutas);
  const podar = new Set(['.git', 'node_modules', '.venv', 'venv', 'target']);

  function estaba(ruta) {
    const entera = ruta.toLowerCase();
    if (!entera.startsWith(raiz + path.sep)) return false;
    const partes = entera.slice(raiz.length + 1).split(path.sep);
    if (partes[0] === '.agente') return false;
    if (rutas.has(partes.join('/'))) return true;
    return partes.slice(0, -1).some((x, i) => podar.has(x) && rutas.has(partes.slice(0, i + 1).join('/')));
  }

  function dentro(ruta) {
    let hijos;
    try {
      hijos = fs.readdirSync(ruta, { withFileTypes: true });
    } catch {
      return false;
    }
    return hijos.some((h) => {
      const hijo = path.join(ruta, h.name);
      return estaba(hijo) || (h.isDirectory() && dentro(hijo));
    });
  }

  function negar(destino) {
    if (typeof destino !== 'string' && !Buffer.isBuffer(destino) && !(destino instanceof URL)) return null;
    const ruta = path.resolve(destino instanceof URL ? require('url').fileURLToPath(destino) : String(destino));
    if (!estaba(ruta) && ruta.toLowerCase() !== raiz && !dentro(ruta)) return null;
    const e = new Error(`Aura: borrar ${ruta} necesita el permiso del usuario (ya estaba antes de la tarea). No lo borres ` +
      'desde un script ni lo intentes de otra forma (del, rmdir, renombrarlo): si no tienes permiso, déjalo y dilo en tu ' +
      'respuesta final.');
    e.code = 'EPERM';
    return e;
  }

  function envolver(objeto, nombre, forma) {
    const original = objeto[nombre];
    if (typeof original !== 'function') return;
    objeto[nombre] = function (destino, ...resto) {
      const e = negar(destino);
      if (!e) return original.call(this, destino, ...resto);
      if (forma === 'promesa') return Promise.reject(e);
      const respuesta = resto[resto.length - 1];
      if (forma === 'aviso' && typeof respuesta === 'function') return process.nextTick(respuesta, e);
      throw e;
    };
  }

  for (const nombre of ['unlink', 'rm', 'rmdir']) {
    envolver(fs, nombre, 'aviso');
    envolver(fs, `${nombre}Sync`, 'directa');
    envolver(fs.promises, nombre, 'promesa');
  }
  require('module').syncBuiltinESMExports();
})();
