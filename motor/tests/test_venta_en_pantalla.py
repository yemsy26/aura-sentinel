"""verificar vende desde la pantalla de «nueva venta» con un navegador oculto (m4141: dos entregas con una pantalla que no vendía y el
servidor sin fallar). Fallos: el desplegable de productos queda vacío porque el script falla, la venta no se guarda («agrega al menos un
producto» con un producto elegido) y el 500 al guardar. Y los silencios: la venta que se guarda, la pantalla de carrito, las librerías
que no cargan y los mensajes que ya estaban escritos antes de guardar."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import verificacion
from agente.recorrido_web import recorrer
from agente.verificacion import canal_navegador

MENU = '<nav><a href="/productos">Productos</a> <a href="/ventas">Ventas</a> <a href="/ventas/nueva">Nueva venta</a></nav>'
CLIENTE = '<select name="cliente_id"><option value="1">Ana</option></select>'
MENU_PANEL = '<nav><a href="/productos">Productos</a> <a href="/ventas">Ventas</a></nav>'  # sin enlace a la ruta de alta
PRODUCTOS_OPC = '<option value="">Selecciona un producto</option><option value="5">Tornillo</option>'

WEB = r'''import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

MODO = "__MODO__"
PRECIO = "__PRECIO__"   # "si" (la lista de productos enseña su precio) o "no"
VENTAS = []
CREADOS = []   # los productos que da de alta el formulario (PRECIO empieza por «alta»)
MENU = '__MENU__'
CLIENTE = '__CLIENTE__'
OPC = '__OPC__'
# una cantidad y un «Agregar» por producto; el formulario lleva el carrito oculto y, vacío, avisa y no se envía (m4312)
TABLA_AGREGAR = ('<h1>Nueva venta</h1><table>'
                 '<tr><td>Agotado</td><td><input type="number" id="cant-4" min="0" max="0" value="0"></td><td><button onclick="agregar(4)">Agregar</button></td></tr>'
                 '<tr><td>Tornillo</td><td><input type="number" id="cant-5" min="0" max="10" value="0"></td><td><button onclick="agregar(5)">Agregar</button></td></tr>'
                 '</table><form method="post" action="/ventas/nueva"><input type="hidden" name="items" id="items">'
                 '<button type="submit" onclick="return validar()">Registrar venta</button></form><script>var carro=[];'
                 'function agregar(id){var c=Number(document.getElementById("cant-"+id).value);if(c<1){alert("Indica una cantidad");return;}%s'
                 'document.getElementById("items").value=carro.join(",");}'
                 'function validar(){if(!carro.length){alert("El carrito está vacío");return false;}return true;}</script>')
DIRECTA = "__DIRECTA__"   # «si»: la propia lista /ventas es la pantalla de venta (punto de venta), sin botón de nueva venta

PAGINAS = {
    "ok": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_id">' + OPC + '</select>'
          '<input type="number" name="cantidad" value="1" min="1"><button type="submit">Guardar venta</button></form>',
    # lo que arma JavaScript con una variable que nadie define (m4141_neg4)
    "js_roto": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_0_id" class="prod-select"></select>'
               '<input type="number" name="producto_0_cantidad" value="1"><button type="submit">Finalizar Venta</button></form>'
               '<script>productosData.forEach(function(p){});</script>',
    # una librería de un CDN que no cargó: no es culpa de la pantalla
    "libreria": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_0_id" class="prod-select"></select>'
                '<button type="submit">Finalizar Venta</button></form><script>$(function(){});</script>',
    # el campo con las líneas fuera del <form> (m4141_neg2): un formulario solo envía sus propios campos
    "fuera": '<h1>Nueva venta</h1><form id="f" method="post" action="/ventas/nueva">' + CLIENTE + '<div id="filas"></div>'
             '<button type="button" onclick="agregar()">+ Agregar producto</button><button type="submit">Guardar venta</button></form>'
             '<input type="hidden" name="items" id="items"><script>function agregar(){var d=document.createElement("div");'
             'd.innerHTML=\'<select class="item-producto">' + OPC + '</select><input type="number" class="item-cant" value="1">\';'
             'document.getElementById("filas").appendChild(d);}</script>',
    # elegir, añadir al carrito y finalizar: lo elegido viaja en un campo oculto que rellena el botón de añadir
    "carrito": '<h1>Nueva venta</h1><select id="p" name="producto">' + OPC + '</select><input type="number" id="c" name="cantidad" value="1">'
               '<button type="button" onclick="meter()">Agregar al carrito</button><ul id="lista"></ul>'
               '<form method="post" action="/ventas/nueva"><input type="hidden" name="items" id="items"><button type="submit">Finalizar venta</button></form>'
               '<script>function meter(){var p=document.getElementById("p").value;if(!p){return;}'
               'document.getElementById("items").value=p;document.getElementById("lista").innerHTML="<li>"+p+"</li>";}</script>',
    # elegir y añadir al carrito, y guardar con el carrito vacío no envía nada (el navegador no deja pasar el formulario): sin mensaje ni petición
    "carrito_mudo": '<h1>Nueva venta</h1><select id="p" name="producto">' + OPC + '</select><input type="number" id="c" name="cantidad" value="1">'
                    '<button type="button" onclick="meter()">Agregar al carrito</button><ul id="lista"></ul>'
                    '<form method="post" action="/ventas/nueva" onsubmit="return document.getElementById(&#39;items&#39;).value !== &#39;&#39;;">'
                    '<input type="hidden" name="items" id="items"><button type="submit">Finalizar venta</button></form>'
                    '<script>function meter(){var p=document.getElementById("p").value;if(!p){return;}'
                    'document.getElementById("items").value=p;document.getElementById("lista").innerHTML="<li>"+p+"</li>";}</script>',
    # la venta se hace en la propia lista de ventas: un botón «+ Nueva venta» (sin type, fuera de todo form) abre el panel; la ruta de alta solo acepta POST (m4148_neg4)
    "panel": '<div id="p" style="display:none"><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_id">' + OPC + '</select>'
             '<input type="number" name="cantidad" value="1" min="1"><button type="submit">Registrar venta</button></form></div>'
             '<button onclick="document.getElementById(&#39;p&#39;).style.display=&#39;block&#39;">+ Nueva venta</button>',
    # la venta se hace en la propia lista (punto de venta): elegir, «+ Agregar» (un <button> sin type fuera de todo form) y «Finalizar Venta», que envía con fetch
    # y avisa con un alert si el carrito está vacío (avanzado_3)
    "carrito_sin_form": '<h1>Nueva venta</h1>' + CLIENTE + '<select id="p" name="producto">' + OPC + '</select><input type="number" id="c" value="1">'
                        '<button onclick="meter()">+ Agregar</button><ul id="lista"></ul><button onclick="vender()">Finalizar Venta</button>'
                        '<script>var items=[];function meter(){var p=document.getElementById("p").value;if(!p){return;}items.push(p);'
                        'document.getElementById("lista").innerHTML="<li>"+p+"</li>";}'
                        'function vender(){if(!items.length){alert("Agrega al menos un producto");return;}'
                        'fetch("/ventas/nueva",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:"items="+items.join(",")});}</script>',
    # el primer botón es el de quitar una fila (sin type, es «submit» pero no envía) y el que vende va después (neg150_B3)
    "equis_antes": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_id">' + OPC + '</select>'
                   '<input type="number" name="cantidad" value="1" min="1"><button type="button" onclick="this.parentNode.remove()">✕</button>'
                   '<button type="submit">✓ Finalizar Venta</button></form>',
    # un formulario con producto pero cuyo botón no habla de vender: no se sabe que sea una pantalla de venta
    "enviar": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_id">' + OPC + '</select>'
              '<input type="number" name="cantidad" value="1" min="1"><button type="submit">Enviar</button></form>',
    # la lista con un filtro por producto: no es una pantalla de venta, pulsar «Filtrar ventas» no vende nada
    "filtro": '<h1>Ventas</h1><p>Para hacer una nueva venta usa la caja.</p><form method="get" action="/ventas"><select name="producto_id">' + OPC + '</select>'
              '<button type="submit">Filtrar ventas</button></form>',
    # «Agrega al menos un producto» escrito en la propia pantalla antes de guardar: no es la respuesta del servidor
    "texto_fijo": '<h1>Nueva venta</h1><p>Agrega al menos un producto para continuar.</p><form method="post" action="/ventas/nueva">' + CLIENTE
                  + '<select name="producto_id">' + OPC + '</select><button type="submit">Guardar venta</button></form>',
    # un punto de venta con una tarjeta por producto: «Agregar» (la agotada, desactivada) y «Cobrar», que envía con fetch (m4311, tienda02)
    "tarjetas": '<h1>Punto de venta</h1><div><b>Tuerca</b><button disabled>Agregar</button></div><div><b>Tornillo</b><button onclick="meter(5)">Agregar</button></div>'
                '<ul id="lista"></ul><button id="b" disabled onclick="cobrar()">Cobrar</button>'
                '<script>var items=[];function meter(p){items.push(p);document.getElementById("b").disabled=false;}'
                'function cobrar(){fetch("/ventas/nueva",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:"items="+items.join(",")});}</script>',
    # el mostrador de la portada: un «+» por producto, el carrito y «Cobrar», que enseña lo que conteste la web (m4314)
    # Cada producto es una tarjeta que se pulsa entera, sin botón dentro; la primera está agotada (m4315).
    "mostrador_tarjetas": '<div id="rejilla"><div class="pv-card agotado" data-id="4" data-precio="1.20" data-stock="0">Pan 1.20</div>'
                 '<div class="pv-card" data-id="5" data-precio="21.31" data-stock="8"><span>Tornillo</span> <b>21.31</b></div></div>'
                 '<button id="cobrar" disabled>Cobrar</button><p id="m"></p><script>var items=[];'
                 'document.getElementById("rejilla").addEventListener("click",e=>{const t=e.target.closest("[data-id]");if(!t||t.dataset.stock==="0")return;'
                 'items.push(t.dataset.id);document.getElementById("cobrar").disabled=false;});'
                 'document.getElementById("cobrar").addEventListener("click",async()=>{const r=await fetch("/ventas/nueva",{method:"POST",'
                 'headers:{"Content-Type":"application/x-www-form-urlencoded"},body:"items="+items.join(",")});'
                 'document.getElementById("m").textContent=r.ok?"Venta registrada":await r.text();});</script>',
    "mostrador": '<div><b>Pan</b><button disabled>+</button></div><div><b>Tornillo</b><button onclick="meter(5)">+</button></div><ul id="lista"></ul>'
                 '<input type="text" name="cliente"><button onclick="cobrar()">Cobrar</button><p id="m"></p><script>var items=[];function meter(p){items.push(p);}'
                 'async function cobrar(){const r=await fetch("/ventas/nueva",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},'
                 'body:"items="+items.join(",")});document.getElementById("m").textContent=r.ok?"Venta registrada":await r.text();}</script>',
    "mostrador_no": '<div><b>Tornillo</b><button>+</button></div><button>Guardar cambios</button>',
    # las tarjetas con un buscador que las filtra según se escribe
    "tarjetas_buscador": '<h1>Punto de venta</h1><input type="text" placeholder="Buscar producto..." oninput="for(const d of document.querySelectorAll(&#39;div&#39;))d.style.display=this.value?&#39;none&#39;:&#39;&#39;">'
                         '<div><b>Tornillo</b><button onclick="meter(5)">Agregar</button></div><button id="b" disabled onclick="cobrar()">Cobrar</button>'
                         '<script>var items=[];function meter(p){items.push(p);document.getElementById("b").disabled=false;}'
                         'function cobrar(){fetch("/ventas/nueva",{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:"items="+items.join(",")});}</script>',
    # un botón «Agregar cliente» no es la tarjeta de un producto
    "sin_tarjetas": '<h1>Punto de venta</h1><button onclick="fetch(&#39;/ventas/nueva&#39;,{method:&#39;POST&#39;,body:&#39;x=1&#39;})">Agregar cliente</button><button>Cobrar</button>',
    # los productos llegan al script con las comillas escapadas: JSON.parse falla, la función de guardar no existe y no se envía nada (m4311, tienda00)
    "json_roto": '<h1>Nueva venta</h1><select id="p" name="producto_id">' + OPC + '</select><input type="number" name="cantidad" value="1">'
                 '<button type="button" onclick="guardar()">Guardar venta</button>'
                 '<script>const productos=JSON.parse("[{&#34;id&#34;:5}]");function guardar(){fetch("/ventas/nueva",{method:"POST",body:productos[0].id});}</script>',
    # el desplegable queda vacío y el script lo cuenta con console.error, sin lanzar nada (m4150_neg1: JSON roto en un atributo)
    "consola_rota": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_0_id" class="prod-select"></select>'
                    '<button type="submit">Finalizar Venta</button></form><script>console.error("Error parsing productos: SyntaxError");</script>',
    # igual de vacío pero sin decir nada (puede cargarse por fetch o ser legítimo): sin error de JavaScript no se acusa
    "consola_muda": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_0_id" class="prod-select"></select>'
                    '<button type="submit">Finalizar Venta</button></form>',
    # <form> sin method que un script intercepta, rellena el campo de las líneas y envía con this.submit(): el navegador lo manda por GET (m4161_neg1)
    "por_get": '<h1>Nueva venta</h1><form id="f">' + CLIENTE + '<select name="producto_id">' + OPC + '</select><input type="number" name="cantidad" value="1" min="1">'
               '<input type="hidden" name="items" id="items"><button type="submit">Guardar venta</button></form>'
               '<script>document.getElementById("f").addEventListener("submit",function(e){e.preventDefault();'
               'document.getElementById("items").value="5";this.submit();});</script>',
    # lo mismo, pero el script pone method=POST antes de enviar: la venta llega bien (m4141_neg2)
    "por_get_post_js": '<h1>Nueva venta</h1><form id="f" action="/ventas/nueva">' + CLIENTE + '<select name="producto_id">' + OPC + '</select>'
                       '<input type="number" name="cantidad" value="1" min="1"><input type="hidden" name="items" id="items"><button type="submit">Guardar venta</button></form>'
                       '<script>document.getElementById("f").addEventListener("submit",function(e){e.preventDefault();'
                       'document.getElementById("items").value="5";this.method="POST";this.submit();});</script>',
    # no se crea ningún desplegable porque el script falla al cargar con una variable que nadie define (m4161_neg2)
    "sin_desplegable_js": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<div id="filas"></div>'
                          '<button type="submit">Guardar venta</button></form><script>productosData.forEach(function(p){});</script>',
    # el error depende de los datos (una lista que no está): sin productos creados puede ser solo la lista vacía
    "sin_desplegable_tipo": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<div id="filas"></div>'
                            '<button type="submit">Guardar venta</button></form><script>var d;d.forEach(function(p){});</script>',
    # el script es un módulo: sus funciones no son globales y el onclick no las ve (tramos_neg1)
    "modulo": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<div id="filas"></div>'
              '<button type="button" onclick="agregar()">+ Agregar producto</button><button type="submit">Guardar venta</button></form>'
              '<script type="module">function agregar(){document.getElementById("filas").innerHTML="<p>x</p>";}</script>',
    # sin desplegable y sin ningún error: puede ser otra forma de vender, no se acusa
    "sin_desplegable_mudo": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<div id="filas"></div>'
                            '<button type="submit">Guardar venta</button></form>',
    # una tabla con una cantidad por producto; al cambiar, el script copia la línea a un campo oculto dentro del form
    "tabla_ok": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<table><tr><td>Tornillo</td><td>'
                '<input type="number" id="cant_0" value="0" min="0" max="10" onchange="actualizar()"></td></tr></table><div id="ocultos"></div>'
                '<button type="submit">Registrar venta</button></form><script>function actualizar(){var c=document.getElementById("cant_0").value;'
                'document.getElementById("ocultos").innerHTML=c>0?\'<input type="hidden" name="items" value="5|\'+c+\'">\':"";}</script>',
    # la misma tabla con el contenedor de los campos ocultos FUERA del <form>: nunca llegan (m4161_neg4)
    "tabla_fuera": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<table><tr><td>Tornillo</td><td>'
                   '<input type="number" id="cant_0" value="0" min="0" max="10" onchange="actualizar()"></td></tr></table>'
                   '<button type="submit">Registrar venta</button></form><div id="ocultos"></div><script>function actualizar(){'
                   'var c=document.getElementById("cant_0").value;document.getElementById("ocultos").innerHTML=c>0?\'<input type="hidden" name="items" value="5|\'+c+\'">\':"";}</script>',
    # la tabla de la panadería m4319: la cantidad solo con clase (sin name ni id) y el script llena un oculto dentro del form al escribir y al enviar
    "tabla_clase": '<h1>Nueva venta</h1><form id="formVenta" method="post" action="/ventas/nueva">' + CLIENTE + '<input type="hidden" name="items" id="ventaItems">'
                   '<table><tr><td>Tornillo</td><td><input type="number" class="input-cant" data-id="5" min="0" max="10" step="0.5" value="0"></td></tr></table>'
                   '<button type="submit">Registrar venta</button></form><script>function poner(){var c=document.querySelector(".input-cant").value;'
                   'document.getElementById("ventaItems").value=c>0?"5|"+c:"";}document.querySelector(".input-cant").addEventListener("input",poner);'
                   'document.getElementById("formVenta").addEventListener("submit",function(e){poner();if(!document.getElementById("ventaItems").value)'
                   '{e.preventDefault();alert("Agrega al menos un producto a la venta.");}});</script>',
    # cada producto con su cantidad y su «Agregar», y el primero agotado: hay que escribir la cantidad y pulsar el de esa fila (m4312)
    "tabla_agregar": TABLA_AGREGAR % "carro.push(id+'|'+c);",
    # la misma tabla, pero «Agregar» no guarda nada: la venta no se puede hacer
    "tabla_agregar_rota": TABLA_AGREGAR % "",
    # una tabla donde se marca el producto con una casilla: la prueba no sabe operarla y no acusa
    "tabla_casillas": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<table><tr><td><input type="checkbox" name="marcado" value="5"></td>'
                      '<td>Tornillo</td><td><input type="number" id="cant_0" value="0" min="0" max="10"></td></tr></table>'
                      '<button type="submit">Registrar venta</button></form>',
    # el buscador de productos: escribir llama a una API y la lista de sugerencias son divs que arman la venta al pulsarlos (m4134_neg2, m4133_neg4)
    "buscador": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<input type="text" id="buscarProducto" placeholder="Buscar producto...">'
                '<div id="sug" style="display:none"></div><table><tbody id="filas"></tbody></table><input type="hidden" name="items" id="items">'
                '<button type="submit">Confirmar venta</button></form>'
                '<script>var items=[];document.getElementById("buscarProducto").addEventListener("input",function(){if(this.value.length<2){return;}'
                'fetch("/api/buscar?q="+encodeURIComponent(this.value)).then(function(r){return r.json();}).then(function(d){var s=document.getElementById("sug");s.innerHTML="";'
                'd.forEach(function(p){var e=document.createElement("div");e.textContent=p.nombre;e.onclick=function(){elegir(p.id);};s.appendChild(e);});'
                's.style.display=d.length?"block":"none";});});'
                'function elegir(id){items.push({producto_id:id,cantidad:1});document.getElementById("items").value=JSON.stringify(items);'
                'document.getElementById("filas").innerHTML="<tr><td><input type=number name=cantidad value=1 min=1></td></tr>";'
                'document.getElementById("sug").style.display="none";}</script>',
    # la fila se rellena sola con el primer resultado al escribir, sin lista que pulsar (m4135_neg1)
    "buscador_rellena": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<input type="hidden" name="producto_id" id="pid">'
                        '<input type="text" class="producto-input" placeholder="Buscar producto..."><input type="number" name="cantidad" value="1" min="1">'
                        '<button type="submit">Confirmar venta</button></form>'
                        '<script>var q=document.querySelector(".producto-input");q.addEventListener("input",function(){var el=this;if(el.value.length<2){return;}'
                        'fetch("/api/buscar?q="+encodeURIComponent(el.value)).then(function(r){return r.json();}).then(function(d){'
                        'if(d.length){document.getElementById("pid").value=d[0].id;el.value=d[0].nombre;}});});</script>',
    # la lista está en la propia página y solo casa con el principio del nombre: «Aur» no sale, «Pro» sí (m4136_neg2)
    "buscador_local": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<input type="text" id="buscar_prod" placeholder="Escribe el nombre...">'
                      '<div id="sug"></div><input type="hidden" name="items" id="items"><button type="submit">Registrar venta</button></form>'
                      '<script>var lista=[{id:5,nombre:"Producto Prueba"}];document.getElementById("buscar_prod").addEventListener("input",function(){'
                      'var q=this.value.toLowerCase();var s=document.getElementById("sug");s.innerHTML="";'
                      'lista.filter(function(p){return p.nombre.toLowerCase().indexOf(q)===0;}).forEach(function(p){var e=document.createElement("div");'
                      'e.className="suggestion-item";e.textContent=p.nombre+" (Código: P1)";e.onclick=function(){document.getElementById("items").value=String(p.id);};'
                      's.appendChild(e);});});</script>',
    # buscar clientes no es buscar productos: no se escribe ahí
    "buscador_cliente": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva"><input type="text" id="cliente_buscar" placeholder="Buscar cliente...">'
                        '<input type="hidden" name="cliente_id" id="cid"><div id="sug"></div><button type="submit">Guardar venta</button></form>'
                        '<script>document.getElementById("cliente_buscar").addEventListener("input",function(){var s=document.getElementById("sug");s.innerHTML="";'
                        'var e=document.createElement("div");e.textContent="Producto Aura (cliente)";e.onclick=function(){document.getElementById("cid").value="1";};'
                        's.appendChild(e);});</script>',
    # un filtro en vivo de una tabla que ya está en la pantalla: quita filas, no arma ninguna venta
    "buscador_filtro": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<input type="text" id="buscar_producto" placeholder="Buscar producto...">'
                       '<table><tbody id="cat"><tr><td>Producto Aura</td></tr><tr><td>Otro</td></tr></tbody></table><button type="submit">Registrar venta</button></form>'
                       '<script>document.getElementById("buscar_producto").addEventListener("input",function(){var q=this.value.toLowerCase();'
                       'document.querySelectorAll("#cat tr").forEach(function(r){if(r.textContent.toLowerCase().indexOf(q)<0){r.remove();}});});</script>',
    # el desplegable de cliente trae «Sin cliente» por defecto y la pantalla envía con fetch: lo que pase con el cliente vacío lo decide el servidor (m4138_neg4)
    "defecto_fetch": '<h1>Nueva venta</h1><form id="f"><select name="cliente_id"><option value="">Sin cliente</option><option value="1">Ana</option></select>'
                     '<select name="producto_id">' + OPC + '</select><input type="number" name="cantidad" value="1" min="1">'
                     '<button type="button" onclick="enviar()">Guardar venta</button></form>'
                     '<script>function enviar(){fetch("/ventas/nueva",{method:"POST",body:new URLSearchParams(new FormData(document.getElementById("f")))})'
                     '.then(function(r){return r.text().then(function(t){if(!r.ok){alert(t);}else{location.reload();}});});}</script>',
    # lo mismo pero no mira la respuesta: la pantalla no cambia, pase lo que pase
    "defecto_mudo": '<h1>Nueva venta</h1><form id="f"><select name="cliente_id"><option value="">Sin cliente</option><option value="1">Ana</option></select>'
                    '<select name="producto_id">' + OPC + '</select><input type="number" name="cantidad" value="1" min="1">'
                    '<button type="button" onclick="enviar()">Guardar venta</button></form>'
                    '<script>function enviar(){fetch("/ventas/nueva",{method:"POST",body:new URLSearchParams(new FormData(document.getElementById("f")))});}</script>',
    # el valor por defecto es un «Selecciona…»: dejarlo así fallaría con razón, no se prueba
    "defecto_placeholder": '<h1>Nueva venta</h1><form id="f"><select name="cliente_id"><option value="">Selecciona un cliente</option><option value="1">Ana</option></select>'
                           '<select name="producto_id">' + OPC + '</select><input type="number" name="cantidad" value="1" min="1">'
                           '<button type="button" onclick="enviar()">Guardar venta</button></form>'
                           '<script>function enviar(){fetch("/ventas/nueva",{method:"POST",body:new URLSearchParams(new FormData(document.getElementById("f")))})'
                           '.then(function(r){return r.text().then(function(t){if(!r.ok){alert(t);}else{location.reload();}});});}</script>',
    # un script que no existe (404): la consola dice «Failed to load resource», que es de red y no del script de la pantalla
    "red_404": '<h1>Nueva venta</h1><form method="post" action="/ventas/nueva">' + CLIENTE + '<select name="producto_0_id" class="prod-select"></select>'
               '<button type="submit">Finalizar Venta</button></form><script src="/falta.js"></script>',
}


# el buscador con el campo de las líneas FUERA del <form>: nunca llega
PAGINAS["buscador_fuera"] = PAGINAS["buscador"].replace('<input type="hidden" name="items" id="items"><button type="submit">Confirmar venta</button></form>',
                                                        '<button type="submit">Confirmar venta</button></form><input type="hidden" name="items" id="items">')
# el buscador al que la API no devuelve nada
PAGINAS["buscador_vacio"] = PAGINAS["buscador"].replace('"/api/buscar?q="+encodeURIComponent(this.value)', '"/api/buscar?q=zzz"')
# el buscador con un texto que ya estaba en la pantalla y que parece una sugerencia: pulsarlo borra lo armado
PAGINAS["buscador_previo"] = PAGINAS["buscador"].replace("<h1>Nueva venta</h1>", "<h1>Nueva venta</h1><p onclick=\"document.getElementById('items').value=''\">"
                                                         "Producto Aura en oferta</p>", 1)
# el panel que envía con fetch y no mira la respuesta: la pantalla no cambia, pase lo que pase
# la pantalla de venta que envía con fetch y no mira la respuesta (la ruta no cambia): lo que hizo m4148_neg3
PAGINAS["ok_fetch"] = PAGINAS["ok"].replace('<form method="post" action="/ventas/nueva">', '<form onsubmit="fetch(&#39;/ventas/nueva&#39;,{method:&#39;POST&#39;,'
                                            'body:new URLSearchParams(new FormData(this))});return false;">')
PANEL_FETCH = PAGINAS["panel"].replace('<form method="post" action="/ventas/nueva">', '<form onsubmit="fetch(&#39;/ventas/nueva&#39;,{method:&#39;POST&#39;,'
                                       'body:new URLSearchParams(new FormData(this))});return false;">')


class Web(BaseHTTPRequestHandler):
    def responder(self, estado, cuerpo, cabeceras=()):
        self.send_response(estado)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for k, v in cabeceras:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo.encode())

    def do_GET(self):
        self.path, _, consulta = self.path.partition("?")  # un formulario que envía por GET llega con la consulta: la ruta es la misma
        if self.path == "/api/buscar":  # el buscador de productos: «Producto Aura» si lo escrito está en su nombre
            q = urllib.parse.parse_qs(consulta).get("q", [""])[0].lower()
            return self.responder(200, '[{"id": 5, "nombre": "Producto Aura"}]' if q and q in "producto aura" else "[]")
        if self.path == "/":
            return self.responder(200, "<h1>Inicio</h1>" + MENU + (PAGINAS[MODO.split("+")[0]] if MODO.startswith("mostrador") else ""))
        if self.path == "/productos":
            lista = "<p>Tornillo, precio 21.31</p>" if PRECIO == "si" else "<p>Producto Aura, precio 21.31</p>" if CREADOS else "<p>No hay productos.</p>"
            nuevo = '<a href="/productos/nuevo">Nuevo producto</a>' if PRECIO.startswith("alta") else ""
            return self.responder(200, "<h1>Productos</h1>" + MENU + nuevo + lista)
        if self.path == "/productos/nuevo" and PRECIO.startswith("alta"):
            compra = '<input type="number" name="precio_compra" value="0">' if PRECIO == "alta" else ""
            return self.responder(200, "<h1>Nuevo producto</h1>" + MENU + '<form method="post" action="/productos/nuevo"><input type="text" name="nombre">' + compra
                                  + '<input type="number" name="precio_venta" value="0"><input type="number" name="stock" value="0"><button type="submit">Guardar</button></form>')
        if self.path == "/ventas":
            if DIRECTA:  # la propia lista es la pantalla de venta
                return self.responder(200, "<h1>Ventas</h1>" + MENU + f"<p>{len(VENTAS)} ventas</p>" + PAGINAS[MODO.split("+")[0]])
            return self.responder(200, "<h1>Ventas</h1>" + MENU + f"<p>{len(VENTAS)} ventas</p>" + ((PANEL_FETCH if MODO.endswith("+silencio") else PAGINAS["panel"]) if MODO.startswith("panel") else ""))
        if self.path == "/ventas/nueva":
            if MODO.startswith(("panel", "mostrador")) or DIRECTA:
                return self.responder(405, "Method Not Allowed")
            return self.responder(200, MENU + PAGINAS[MODO.split("+")[0]])
        self.responder(404, "no")

    def do_POST(self):
        datos = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if self.path == "/productos/nuevo":
            CREADOS.append(datos)
            return self.responder(302, "", [("Location", "/productos")])
        if MODO.endswith("+lento"):  # un equipo cargado: la respuesta tarda más que la espera fija tras pulsar
            __import__("time").sleep(1.5)
        if "+nulo_" in MODO:  # la ruta no pone un dato que la base exige
            return self.responder(400, 'NOT NULL constraint failed: ventas.%s' % MODO.split("+nulo_")[1])
        if "+vacio" in MODO and not (datos.get("cliente_id") or [""])[0]:  # lo que hace la web cuando el cliente llega vacío
            como = MODO.split("+vacio")[1]
            if como == "500":
                try:
                    {}["cliente"]
                except Exception:
                    traceback.print_exc()
                    return self.responder(500, "Internal Server Error")
            if como == "error":
                return self.responder(400, "ERROR: FOREIGN KEY constraint failed")
            if como == "selecciona":
                return self.responder(400, "Selecciona un cliente")
            return self.responder(200, "")
        producto = (datos.get("producto_id") or datos.get("items") or datos.get("producto_0_id") or [""])[0]
        if not producto:
            return self.responder(200, MENU + "<p>Agrega al menos un producto.</p>" + PAGINAS[MODO.split("+")[0]])
        if MODO.endswith("+500"):
            try:
                {}["total"]
            except Exception:
                traceback.print_exc()
                return self.responder(500, "Internal Server Error")
        if MODO.endswith("+error"):  # el servidor captura la excepción, la enseña y no guarda
            return self.responder(200, MENU + "<p>Error al registrar venta: IntegrityError NOT NULL constraint failed</p>" + PAGINAS[MODO.split("+")[0]])
        if MODO.endswith("+local"):  # la cuenta ve el botón, pero no puede vender
            return self.responder(400, "Debes pertenecer a un local para registrar ventas.")
        if MODO.endswith("+caja"):  # falta algo que quien vende puede hacer
            return self.responder(400, "Debes abrir la caja antes de vender.")
        if MODO.endswith("+sinstock"):  # un rechazo con razón: la prueba no sabe cuánto hay
            return self.responder(200, MENU + "<p>Error: stock insuficiente</p>" + PAGINAS[MODO.split("+")[0]])
        if MODO.endswith("+invalidos"):  # la pantalla manda «id:precio» y el servidor lee «id:cantidad» (m4311, tienda99)
            return self.responder(200, MENU + "<p>No hay productos válidos en la venta.</p>" + PAGINAS[MODO.split("+")[0]])
        if MODO.endswith("+vaciado"):  # vendió, y la pantalla vuelve con el carrito vacío
            VENTAS.append(datos)
            return self.responder(200, MENU + "<p>Tu carrito está vacío</p>" + PAGINAS[MODO.split("+")[0]])
        if MODO.endswith("+rechazo"):  # dice algo, pero no guarda: ¿es un rechazo con razón? No se sabe
            return self.responder(200, MENU + "<p>Hubo un problema con la venta.</p>" + PAGINAS[MODO.split("+")[0]])
        if MODO.endswith("+silencio"):  # lo que hizo m4148_neg3: 200 con la misma pantalla, sin guardar y sin decir nada
            return self.responder(200, MENU + PAGINAS[MODO.split("+")[0]])
        VENTAS.append(datos)
        self.responder(302, "", [("Location", "/ventas")])


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 5000), Web).serve_forever()
'''


def hay_navegador() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            nav = canal_navegador(p)
            if nav is not None:
                nav.close()
            return nav is not None
    except Exception:
        return False


@unittest.skipUnless(hay_navegador(), "sin navegador")
class VentaEnPantalla(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_venta_pantalla_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def recorrer(self, modo: str, precio: str = "si", menu: str = MENU, directa: bool = False) -> dict:
        fuente = (WEB.replace("__MODO__", modo).replace("__PRECIO__", precio).replace("__MENU__", menu)
                  .replace("__CLIENTE__", CLIENTE).replace("__OPC__", PRODUCTOS_OPC).replace("__DIRECTA__", "si" if directa else ""))
        (self.dir / "app.py").write_text(fuente, encoding="utf-8")
        return recorrer(self.dir / "app.py", sys.executable, [], abrir_navegador=canal_navegador)

    def test_la_venta_que_se_guarda_no_dice_nada(self):
        r = self.recorrer("ok")
        self.assertEqual(r["errores"], [])
        self.assertEqual((r["venta"]["errores"], r["venta"]["guardadas"]), ([], 1))

    def test_tarjetas_de_producto(self):
        for pagina in ("tarjetas", "tarjetas_buscador"):
            with self.subTest(pagina):
                v = self.recorrer(pagina)["venta"]
                self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas/nueva", "guardada")]))

    def test_tarjetas_que_no_se_ven_vender_no_se_acusan(self):
        r = self.recorrer("tarjetas+silencio")
        self.assertEqual((r["venta"]["errores"], r["venta"]["guardadas"], r["venta"]["estados"]), ([], 0, [("/ventas/nueva", "tarjetas")]))
        self.assertIn("no vio que la venta quedara registrada", r["venta_motivo"])

    def test_tarjetas_con_el_servidor_que_falla(self):
        r = self.recorrer("tarjetas+500")
        self.assertEqual((r["venta"]["errores"], r["venta"]["guardadas"]), ([], 0))
        self.assertEqual([e["estado"] for e in r["errores"]], [500])

    def test_los_productos_que_son_tarjetas_sin_boton_se_pulsan(self):
        for precio in ("si", "no"):  # la tarjeta con precio ya dice que hay productos, aunque ninguna lista los enseñe
            v = self.recorrer("mostrador_tarjetas", precio, menu=MENU_PANEL)["venta"]
            self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/", "guardada")]), precio)

    def test_las_tarjetas_en_la_propia_lista_de_ventas_se_pulsan(self):
        v = self.recorrer("mostrador_tarjetas", "no", menu=MENU_PANEL, directa=True)["venta"]
        self.assertEqual((v["errores"], v["estados"]), ([], [("/", "guardada"), ("/ventas", "guardada")]))

    def test_quien_ve_el_boton_y_no_puede_vender_es_un_error_con_lo_que_dice_la_web(self):
        for modo in ("mostrador+local", "mostrador_tarjetas+local"):
            r = self.recorrer(modo, menu=MENU_PANEL)
            [e] = r["venta"]["errores"]
            self.assertEqual((e["pagina"], e["tipo"], e["mensaje"]), ("/", "sin_derecho", "Debes pertenecer a un local para registrar ventas."), modo)

    def test_lo_que_falta_hacer_antes_se_cita_y_no_se_acusa(self):
        for modo, dice in (("mostrador+caja", "Debes abrir la caja"), ("mostrador_tarjetas+sinstock", "stock insuficiente")):
            r = self.recorrer(modo, menu=MENU_PANEL)
            self.assertEqual(r["venta"]["errores"], [], modo)
            if "caja" in modo:
                self.assertIn(dice, r["venta_motivo"], modo)

    def test_el_mostrador_de_la_portada_vende(self):
        v = self.recorrer("mostrador", menu=MENU_PANEL)["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/", "guardada")]))

    def test_el_dato_que_la_base_exige_y_la_ruta_no_pone_se_acusa(self):
        r = self.recorrer("mostrador+nulo_local_id", menu=MENU_PANEL)
        self.assertEqual((r["venta"]["errores"], r["venta"]["guardadas"]), ([], 0))
        [e] = r["errores"]
        self.assertEqual((e["estado"], "pantalla / " in e["que"], "NOT NULL constraint failed: ventas.local_id" in e["traza"]), (400, True, True))

    def test_una_portada_con_mas_que_no_cobra_no_es_un_mostrador(self):
        self.assertIsNone(self.recorrer("mostrador_no", menu=MENU_PANEL)["venta"])

    def test_el_dato_que_falta_y_es_un_campo_de_la_pantalla_no_se_acusa(self):
        r = self.recorrer("mostrador+nulo_cliente", menu=MENU_PANEL)
        self.assertEqual((r["errores"], r["venta"]["errores"], r["venta"]["estados"]), ([], [], [("/", "tarjetas")]))

    def test_agregar_cliente_no_es_una_tarjeta(self):
        v = self.recorrer("sin_tarjetas")["venta"]
        self.assertEqual((v["errores"], v["estados"]), ([], [("/ventas/nueva", "sin_desplegable")]))

    def test_no_se_envia_nada_porque_el_script_falla(self):
        [e] = self.recorrer("json_roto")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "sin_envio"))
        self.assertIn("JSON", e["js"])

    def test_el_servidor_no_entiende_las_lineas(self):
        [e] = self.recorrer("ok+invalidos")["venta"]["errores"]
        self.assertEqual((e["tipo"], e["mensaje"]), ("mensaje", "No hay productos válidos"))

    def test_vendio_y_el_carrito_quedo_vacio(self):
        v = self.recorrer("ok+vaciado")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_el_desplegable_vacio_por_un_error_de_javascript(self):
        [e] = self.recorrer("js_roto")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "vacio"))
        self.assertIn("productosData is not defined", e["js"])

    def test_el_desplegable_vacio_que_el_script_cuenta_con_console_error(self):
        [e] = self.recorrer("consola_rota")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "vacio"))
        self.assertIn("Error parsing productos", e["js"])

    def test_el_desplegable_vacio_sin_ningun_error_no_se_acusa(self):
        self.assertEqual(self.recorrer("consola_muda")["venta"]["errores"], [])

    def test_un_404_de_un_script_no_es_el_fallo_de_la_pantalla(self):
        self.assertEqual(self.recorrer("red_404")["venta"]["errores"], [])

    def test_los_productos_a_cero_no_son_no_tener_productos(self):
        a_cero = PRODUCTOS_OPC.replace("Tornillo", "Tornillo (stock: 0)")
        with mock.patch.object(sys.modules[__name__], "PRODUCTOS_OPC", a_cero):
            v = self.recorrer("ok")["venta"]
        self.assertEqual((v["errores"], v["estados"]), ([], [("/ventas/nueva", "agotados")]))

    def test_con_uno_desactivado_que_si_tiene_no_se_dice_que_todos_estan_a_cero(self):
        mezcla = PRODUCTOS_OPC.replace('value="5">Tornillo', 'value="5" disabled>Tornillo (stock: 20)') + '<option value="6">Tuerca (stock: 0)</option>'
        with mock.patch.object(sys.modules[__name__], "PRODUCTOS_OPC", mezcla):
            v = self.recorrer("ok")["venta"]
        self.assertEqual(v["estados"], [("/ventas/nueva", "vacio")])

    def test_sin_productos_creados_no_se_dice_nada(self):
        self.assertEqual(self.recorrer("js_roto", precio="no")["venta"]["errores"], [])

    def test_una_libreria_que_no_cargo_no_es_el_fallo(self):
        self.assertEqual(self.recorrer("libreria")["venta"]["errores"], [])

    def test_las_lineas_fuera_del_formulario_no_llegan(self):
        [e] = self.recorrer("fuera")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "mensaje"))
        self.assertIn("al menos un producto", e["mensaje"].lower())

    def test_el_formulario_que_el_script_envia_por_get_se_ve(self):
        v = self.recorrer("por_get")["venta"]
        [e] = v["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "por_get"))
        self.assertIn("/ventas/nueva?", e["mensaje"])
        self.assertIn("items=5", e["mensaje"])
        self.assertEqual(v["guardadas"], 0)

    def test_el_formulario_cuyo_script_lo_pasa_a_post_no_dice_nada(self):
        v = self.recorrer("por_get_post_js")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_sin_desplegable_por_un_error_de_javascript_al_cargar(self):
        v = self.recorrer("sin_desplegable_js")["venta"]
        [e] = v["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "sin_desplegable"))
        self.assertIn("productosData", e["js"])

    def test_sin_desplegable_ni_error_ni_productos_no_se_acusa(self):
        self.assertEqual(self.recorrer("sin_desplegable_mudo")["venta"]["errores"], [])
        self.assertEqual(self.recorrer("sin_desplegable_tipo", precio="no")["venta"]["errores"], [])  # sin productos creados no hay de qué

    def test_sin_productos_creados_un_script_con_una_variable_que_no_existe_se_acusa(self):
        v = self.recorrer("sin_desplegable_js", precio="no")["venta"]
        [e] = v["errores"]
        self.assertEqual((e["pagina"], e["tipo"], e["modulo"]), ("/ventas/nueva", "js_roto", False))
        self.assertIn("productosData is not defined", e["js"])

    def test_con_productos_creados_el_error_de_la_variable_que_no_existe_sigue_siendo_el_de_antes(self):
        [e] = self.recorrer("sin_desplegable_js")["venta"]["errores"]
        self.assertEqual((e["tipo"], e["modulo"]), ("sin_desplegable", False))

    def test_el_script_de_modulo_con_onclick_se_acusa_con_la_marca_del_modulo(self):
        [e] = self.recorrer("modulo", precio="no")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"], e["modulo"]), ("/ventas/nueva", "js_roto", True))
        self.assertIn("agregar is not defined", e["js"])
        [e] = self.recorrer("modulo")["venta"]["errores"]
        self.assertEqual((e["tipo"], e["modulo"]), ("sin_desplegable", True))

    def test_la_tabla_de_cantidades_que_funciona_se_vende(self):
        v = self.recorrer("tabla_ok")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_la_tabla_con_cantidades_por_clase_se_vende(self):
        v = self.recorrer("tabla_clase")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_la_tabla_con_cantidades_por_clase_en_la_propia_lista_se_vende(self):
        v = self.recorrer("tabla_clase", menu=MENU_PANEL, directa=True)["venta"]  # «Registrar venta» no es un botón para abrir la venta
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_la_tabla_de_cantidades_con_los_campos_ocultos_fuera_del_form(self):
        [e] = self.recorrer("tabla_fuera")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "mensaje"))
        self.assertIn("al menos un producto", e["mensaje"].lower())

    def test_la_tabla_con_un_agregar_por_producto_se_vende(self):
        v = self.recorrer("tabla_agregar")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_la_tabla_con_un_agregar_que_no_agrega_se_acusa(self):
        [e] = self.recorrer("tabla_agregar_rota")["venta"]["errores"]
        self.assertEqual(e["pagina"], "/ventas/nueva")

    def test_la_tabla_sin_productos_creados_o_con_casillas_no_se_toca(self):
        self.assertEqual(self.recorrer("tabla_fuera", precio="no")["venta"]["errores"], [])
        self.assertEqual(self.recorrer("tabla_casillas")["venta"]["errores"], [])

    def test_el_buscador_con_sugerencias_vende(self):
        v = self.recorrer("buscador")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas/nueva", "guardada")]))

    def test_el_buscador_cuyo_campo_de_lineas_esta_fuera_del_form_se_acusa(self):
        [e] = self.recorrer("buscador_fuera")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "mensaje"))
        self.assertIn("al menos un producto", e["mensaje"].lower())

    def test_la_fila_que_se_rellena_sola_vende(self):
        v = self.recorrer("buscador_rellena")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_la_lista_local_se_prueba_con_otro_texto_si_el_primero_no_sale(self):
        v = self.recorrer("buscador_local")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_lo_que_ya_estaba_en_la_pantalla_no_se_pulsa(self):
        v = self.recorrer("buscador_previo")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_sin_resultados_el_buscador_no_se_acusa(self):
        v = self.recorrer("buscador_vacio")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 0, [("/ventas/nueva", "sin_desplegable")]))

    def test_el_buscador_de_clientes_o_un_filtro_de_tabla_no_arman_nada(self):
        for modo in ("buscador_cliente", "buscador_filtro"):
            v = self.recorrer(modo)["venta"]
            self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 0, [("/ventas/nueva", "sin_desplegable")]), modo)

    def test_sin_productos_creados_no_se_busca(self):
        v = self.recorrer("buscador", precio="no")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 0, [("/ventas/nueva", "sin_desplegable")]))

    def test_sin_productos_se_da_de_alta_uno_desde_el_formulario_y_la_venta_se_prueba(self):
        v = self.recorrer("buscador", precio="alta")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas/nueva", "guardada")]))

    def test_sin_campo_de_costo_el_formulario_no_se_usa(self):
        v = self.recorrer("buscador", precio="alta_sin_costo")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 0, [("/ventas/nueva", "sin_desplegable")]))

    def test_la_pantalla_de_carrito_que_funciona_no_dice_nada(self):
        v = self.recorrer("carrito")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))  # la primera vez sin añadir falla; elegir y añadir, no

    def test_el_mensaje_que_ya_estaba_antes_de_guardar_no_cuenta(self):
        v = self.recorrer("texto_fijo")["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_el_500_al_guardar_se_ve_con_su_traza(self):
        r = self.recorrer("carrito+500")  # con «ok» el recorrido sin JavaScript ya da el mismo 500 y no se cuenta dos veces
        [e] = [x for x in r["errores"] if "pantalla" in x["que"]]
        self.assertEqual(e["estado"], 500)
        self.assertIn("guardar la venta desde la pantalla /ventas/nueva", e["que"])
        self.assertIn("KeyError", e["traza"])

    def test_la_venta_que_no_se_registra_y_no_dice_nada(self):
        [e] = self.recorrer("ok+silencio")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"], e["mensaje"]), ("/ventas/nueva", "no_registrada", "POST /ventas/nueva -> 200"))

    def test_guardar_sin_que_salga_nada_se_intenta_con_el_carrito(self):
        v = self.recorrer("carrito_mudo")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas/nueva", "guardada")]))

    def test_si_la_web_dice_algo_pero_no_guarda_no_se_acusa(self):
        v = self.recorrer("ok+rechazo")["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 0, [("/ventas/nueva", "sin_confirmar")]))

    def test_el_error_que_la_web_enseña_y_no_guarda_se_dice(self):
        [e] = self.recorrer("ok+error")["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas/nueva", "rechazada"))
        self.assertIn("Error al registrar venta", e["mensaje"])

    def test_un_rechazo_con_razon_no_se_acusa(self):
        v = self.recorrer("ok+sinstock")["venta"]
        self.assertEqual((v["errores"], v["estados"]), ([], [("/ventas/nueva", "sin_confirmar")]))

    def test_sin_lista_que_comparar_no_se_dice_nada(self):
        menu = '<nav><a href="/ventas/nueva">Nueva venta</a></nav>'  # sin lista de ventas ni de productos: no hay con qué saber si se guardó
        v = self.recorrer("ok+silencio", menu=menu)["venta"]
        self.assertEqual((v["errores"], v["guardadas"]), ([], 1))

    def test_el_panel_de_nueva_venta_en_la_lista_se_abre_y_vende(self):
        v = self.recorrer("panel", menu=MENU_PANEL)["venta"]
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas", "guardada")]))

    def test_el_panel_que_no_registra_la_venta_tambien_se_ve(self):
        [e] = self.recorrer("panel+silencio", menu=MENU_PANEL)["venta"]["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas", "no_registrada"))

    def test_una_lista_de_ventas_sin_boton_de_nueva_venta_no_lanza_nada(self):
        self.assertIsNone(self.recorrer("js_roto", menu=MENU_PANEL)["venta"])  # sin ruta de alta ni botón en /ventas


    def directa(self, modo: str) -> dict:
        return self.recorrer(modo, menu=MENU_PANEL, directa=True)["venta"]

    def test_la_venta_que_esta_en_la_propia_lista_se_prueba(self):
        v = self.directa("ok")
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas", "guardada")]))

    def test_la_venta_directa_que_no_registra_y_no_dice_nada_se_ve(self):
        [e] = self.directa("ok_fetch+silencio")["errores"]
        self.assertEqual((e["pagina"], e["tipo"]), ("/ventas", "no_registrada"))

    def test_la_venta_directa_con_el_500_al_guardar_se_ve(self):
        r = self.recorrer("carrito+500", menu=MENU_PANEL, directa=True)  # con «ok» el recorrido sin JavaScript ya da el mismo 500 y no se cuenta dos veces
        [e] = [x for x in r["errores"] if "pantalla" in x["que"]]
        self.assertEqual(e["estado"], 500)
        self.assertIn("guardar la venta desde la pantalla /ventas", e["que"])

    def test_la_venta_directa_con_carrito_de_botones_sin_type_se_vende_tras_agregar(self):
        v = self.directa("carrito_sin_form")  # la primera vez sin añadir: alert «Agrega al menos un producto» y no cuenta
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas", "guardada")]))

    def test_la_venta_directa_pulsa_el_boton_que_vende_y_no_el_primero_que_envia(self):
        v = self.directa("equis_antes")
        self.assertEqual((v["errores"], v["guardadas"], v["estados"]), ([], 1, [("/ventas", "guardada")]))

    def test_la_lista_cuyo_boton_no_habla_de_vender_no_se_toma_por_pantalla_de_venta(self):
        v = self.directa("enviar")
        self.assertEqual((v["errores"], v["probadas"], v["estados"]), ([], 0, []))

    def test_la_lista_con_un_filtro_por_producto_no_se_toma_por_pantalla_de_venta(self):
        v = self.directa("filtro")
        self.assertEqual((v["errores"], v["probadas"], v["estados"]), ([], 0, []))


    def test_dejar_el_cliente_como_viene_da_500_se_acusa(self):
        r = self.recorrer("defecto_fetch+vacio500", menu=MENU_PANEL, directa=True)
        [e] = [x for x in r["errores"] if "como viene" in x["que"]]
        self.assertEqual(e["estado"], 500)
        self.assertIn("«cliente_id» (Sin cliente)", e["que"])
        self.assertIn("KeyError", e["traza"])

    def test_dejar_el_cliente_como_viene_y_que_la_web_diga_un_error_se_acusa(self):
        v = self.directa("defecto_fetch+vacioerror")
        [e] = v["errores"]
        self.assertEqual((e["pagina"], e["tipo"], v["defecto"]), ("/ventas", "defecto", [("/ventas", "rechazada")]))
        self.assertIn("FOREIGN KEY constraint failed", e["mensaje"])
        self.assertEqual(e["defecto"], "«cliente_id» (Sin cliente)")
        self.assertEqual((v["estados"], v["guardadas"]), ([("/ventas", "guardada")], 1))  # la primera vuelta, con un cliente elegido, sí vende

    def test_dejar_el_cliente_como_viene_y_que_no_registre_nada_ni_diga_nada_se_acusa(self):
        v = self.directa("defecto_mudo+vaciosilencio")
        [e] = v["errores"]
        self.assertEqual((e["tipo"], e["mensaje"]), ("defecto", "POST /ventas/nueva -> 200"))

    def test_el_valor_por_defecto_que_funciona_no_dice_nada(self):
        v = self.directa("defecto_fetch")
        self.assertEqual((v["errores"], v["defecto"], v["guardadas"]), ([], [("/ventas", "guardada")], 1))

    def test_una_respuesta_lenta_a_fetch_se_espera(self):
        v = self.directa("defecto_fetch+lento")
        self.assertEqual((v["errores"], v["defecto"], v["guardadas"]), ([], [("/ventas", "guardada")], 1))

    def test_un_alert_que_pide_cliente_no_se_acusa(self):
        v = self.directa("defecto_fetch+vacioselecciona")
        self.assertEqual((v["errores"], v["defecto"]), ([], [("/ventas", "sin_confirmar")]))

    def test_si_el_valor_por_defecto_es_un_selecciona_no_hay_segunda_vuelta(self):
        v = self.directa("defecto_placeholder+vacioerror")
        self.assertEqual((v["errores"], v["defecto"], v["guardadas"]), ([], [], 1))

    def test_con_una_sola_opcion_en_el_desplegable_no_hay_segunda_vuelta(self):
        v = self.recorrer("ok")["venta"]
        self.assertEqual((v["errores"], v["defecto"]), ([], []))


class MensajesDeVerificar(unittest.TestCase):
    def errores(self, venta: dict) -> list[str]:
        raiz = Path(tempfile.mkdtemp(prefix="test_venta_msg_"))
        self.addCleanup(shutil.rmtree, raiz, ignore_errors=True)
        (raiz / "app.py").write_text("print('x')\n", encoding="utf-8")
        falso = {"errores": [], "plantillas": [], "rotos": [], "raros": [], "enviados": [], "paginas": 3, "formularios": 2,
                 "usuario": "admin", "sin_entrar": False, "entrar_js": False, "navegador": None, "lineas": None,
                 "sin_formulario": [], "registro": False, "entrar_get": False, "sin_permiso": [], "login_vacio": None,
                 "empleado": None, "negocio": {}, "venta": venta}
        inf = verificacion.Informe()
        with mock.patch.object(verificacion, "recorrer", return_value=falso):
            verificacion.probar_web(raiz, raiz / "app.py", sys.executable, inf)
        self.assertEqual(inf.avisos, [])
        return inf.errores

    def test_desplegable_vacio(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "vacio", "js": "productosData is not defined", "mensaje": ""}]})
        self.assertIn("en la pantalla de venta /ventas/nueva, el desplegable de productos queda vacío", m)
        self.assertIn("«productosData is not defined»", m)
        self.assertIn("nadie puede vender desde esta pantalla", m)

    def test_no_se_envia_nada_por_un_error_de_javascript(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "sin_envio", "js": "Unexpected token", "mensaje": "", "modulo": False}]})
        self.assertIn("no se envía nada al servidor", m)
        self.assertIn("«Unexpected token»", m)
        self.assertIn("{{ datos|tojson }}", m)

    def test_la_venta_se_envia_por_get(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "por_get", "js": "",
                                         "mensaje": "/ventas/nueva?cliente_id=&items=%5B1%5D"}]})
        self.assertIn("al pulsar guardar el navegador envía los datos por GET (la dirección acaba en «/ventas/nueva?cliente_id=&items=%5B1%5D»)", m)
        self.assertIn('method="post"', m)
        self.assertIn("la venta no se guarda nunca", m)

    def test_sin_desplegable_por_un_error_de_javascript(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "sin_desplegable",
                                         "js": "Cannot read properties of undefined (reading 'toFixed')", "mensaje": ""}]})
        self.assertIn("en la pantalla de venta /ventas/nueva no aparece ningún desplegable de productos aunque hay productos creados", m)
        self.assertIn("«Cannot read properties of undefined (reading 'toFixed')»", m)
        self.assertIn("nadie puede vender desde esta pantalla", m)

    def test_script_roto_sin_productos_con_modulo(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "js_roto", "js": "agregarItem is not defined", "mensaje": "",
                                         "modulo": True}]})
        self.assertIn("la pantalla de venta /ventas/nueva tiene un error de JavaScript («agregarItem is not defined»)", m)
        self.assertIn("ningún desplegable de productos", m)
        self.assertIn('<script type="module">', m)
        self.assertIn("addEventListener", m)

    def test_script_roto_sin_modulo_no_habla_de_modulos(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "js_roto", "js": "createSelect is not defined", "mensaje": "",
                                         "modulo": False}]})
        self.assertIn("«createSelect is not defined»", m)
        self.assertNotIn("módulo", m)

    def test_sin_desplegable_con_productos_y_modulo_tambien_lo_dice(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "sin_desplegable", "js": "agregar is not defined", "mensaje": "",
                                         "modulo": True}]})
        self.assertIn("aunque hay productos creados", m)
        self.assertIn('<script type="module">', m)

    def test_la_venta_con_el_valor_por_defecto_falla(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas", "tipo": "defecto", "js": "", "mensaje": "FOREIGN KEY constraint failed",
                                         "defecto": "«cliente_id» (Sin cliente (público general))"}]})
        self.assertIn("en la pantalla de venta /ventas, la venta se registra eligiendo otra opción, pero con «cliente_id» (Sin cliente (público general)) "
                      "tal como viene", m)
        self.assertIn("«FOREIGN KEY constraint failed» y no se registra", m)
        self.assertIn("valor or None", m)

    def test_la_venta_no_se_guarda(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "mensaje", "js": "", "mensaje": "Agrega al menos un producto"}]})
        self.assertIn("tras elegir un producto y una cantidad y pulsar guardar, la web responde «Agrega al menos un producto»", m)
        self.assertIn("va fuera del <form>", m)

    def test_la_venta_no_se_registra(self):
        [m] = self.errores({"errores": [{"pagina": "/ventas/nueva", "tipo": "no_registrada", "js": "updateTotal is not defined",
                                         "mensaje": "POST /ventas/nueva -> 200"}]})
        self.assertIn("no se registra la venta (POST /ventas/nueva -> 200)", m)
        self.assertIn("ni la lista de ventas ni las existencias cambian (error de JavaScript: «updateTotal is not defined»)", m)
        self.assertIn("campo obligatorio que la plantilla no pinta", m)

    def test_la_venta_rechazada_con_un_error(self):
        [m] = self.errores({"errores": [{"pagina": "/", "tipo": "sin_derecho", "js": "", "mensaje": "Debes pertenecer a un local", "usuario": "admin"}]})
        self.assertIn("«admin» ve los productos y el botón de cobrar", m)
        self.assertIn("«Debes pertenecer a un local»", m)
        [m] = self.errores({"errores": [{"pagina": "/ventas", "tipo": "rechazada", "js": "", "mensaje": "Error de conexión"}]})
        self.assertIn("la web responde «Error de conexión» y la venta no se registra", m)
        self.assertIn("ni la lista de ventas ni las existencias cambian", m)

    def test_nada_si_no_hay_nada_que_decir(self):
        self.assertEqual(self.errores({"errores": [], "probadas": 1, "guardadas": 1}), [])
        self.assertEqual(self.errores(None), [])


if __name__ == "__main__":
    unittest.main()
