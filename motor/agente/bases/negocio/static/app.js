// Ayudas de pantalla: total al vender, buscador en tablas y confirmar antes de borrar.
document.querySelectorAll("form[data-venta]").forEach((formulario) => {
  const salida = formulario.querySelector("[data-total]");
  if (!salida) return;
  const sumar = () => {
    let total = 0;
    formulario.querySelectorAll("input.cantidad[data-precio]").forEach((campo) => {
      total += (parseFloat(campo.value) || 0) * parseFloat(campo.dataset.precio);
    });
    salida.textContent = "Total: " + salida.dataset.moneda + " " + total.toFixed(2);
  };
  formulario.addEventListener("input", sumar);
  sumar();
});

document.querySelectorAll("table[data-filtrable], form[data-venta] table").forEach((tabla) => {
  const filas = tabla.querySelectorAll("tr[data-nombre]");
  if (filas.length < 8) return;
  const buscador = document.createElement("input");
  buscador.type = "search";
  buscador.className = "buscador";
  buscador.placeholder = "Buscar por nombre";
  buscador.setAttribute("aria-label", "Buscar por nombre");
  buscador.addEventListener("input", () => {
    const texto = buscador.value.trim().toLowerCase();
    filas.forEach((fila) => { fila.hidden = !fila.dataset.nombre.toLowerCase().includes(texto); });
  });
  // Enter en el buscador no debe cobrar la venta.
  buscador.addEventListener("keydown", (evento) => { if (evento.key === "Enter") evento.preventDefault(); });
  tabla.parentElement.before(buscador);
});

document.querySelectorAll("form[data-confirmar]").forEach((formulario) => {
  formulario.addEventListener("submit", (evento) => {
    if (!window.confirm(formulario.dataset.confirmar)) evento.preventDefault();
  });
});
