// Marco de COEBSA: el selector de empresa se envía al cambiar (el botón queda para quien no tiene JS) y los
// desplegables de la barra superior (pendientes, cuenta) se cierran al hacer clic fuera o con Escape.
(function () {
  "use strict";
  document.documentElement.classList.add("co-js");
  document.addEventListener("change", function (evento) {
    var campo = evento.target;
    if (campo.matches && campo.matches("select[data-co-autoenvio]") && campo.form) campo.form.requestSubmit();
  });
  // Un campo de solo lectura para copiar (el enlace del levantamiento) se elige entero al hacer clic.
  document.addEventListener("click", function (evento) {
    var campo = evento.target;
    if (campo.matches && campo.matches("input[data-co-seleccionar]")) campo.select();
  });
  // «Copiar enlace»: copia el campo de solo lectura que nombra data-co-copiar (visible solo si el navegador deja copiar).
  document.querySelectorAll("button[data-co-copiar]").forEach(function (boton) {
    var campo = document.getElementById(boton.dataset.coCopiar);
    if (!campo || !navigator.clipboard) return;
    boton.hidden = false;
    boton.addEventListener("click", function () {
      navigator.clipboard.writeText(campo.value).then(function () {
        var texto = boton.textContent;
        boton.textContent = "Copiado";
        window.setTimeout(function () { boton.textContent = texto; }, 1800);
      }, function () { campo.select(); });
    });
  });
  function cerrar(excepto) {
    document.querySelectorAll("details.co-desplegable[open]").forEach(function (d) {
      if (d !== excepto && !d.contains(excepto)) d.removeAttribute("open");
    });
  }
  document.addEventListener("click", function (evento) {
    cerrar(evento.target.closest ? evento.target.closest("details.co-desplegable") : null);
  });
  document.addEventListener("keydown", function (evento) {
    if (evento.key !== "Escape") return;
    var abierto = document.querySelector("details.co-desplegable[open]");
    if (abierto) { abierto.removeAttribute("open"); abierto.querySelector("summary").focus(); }
  });
})();

// Barra lateral fija o suelta (pedido de COEBSA, 2026-11-13 y 2026-11-16): en pantallas anchas la barra queda fija; el
// botón junto al nombre de la empresa (IFB, COEBSA, CDM), en la esquina, la suelta o la vuelve a fijar. Suelta, la barra
// se reduce al riel de íconos de djangoM (la marca y las opciones) y se abre con rótulos al pasar el cursor; ahí mismo
// está el botón para fijarla. Se recuerda en este navegador. El botón lo pone este script: sin JS la barra es fija.
(function () {
  "use strict";
  var CLAVE = "coebsa:riel-suelto", SUELTA = "co-riel-suelto";
  var riel = document.querySelector(".dm-riel");
  var tope = riel && riel.querySelector(".dm-riel-tope");
  if (!tope) return;
  var raiz = document.documentElement;
  var suelto = false;
  try { suelto = window.localStorage.getItem(CLAVE) === "1"; } catch (e) { /* sin almacenamiento: queda fija */ }
  var icono = function (trazo) {
    return '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
      'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' + trazo + "</svg>";
  };
  var fijar = document.createElement("button");
  fijar.type = "button";
  fijar.className = "co-riel-fijar";
  fijar.innerHTML = icono('<rect x="2" y="2.5" width="12" height="11" rx="2"/><path d="M6 2.5v11"/>');
  function pintar() {
    raiz.classList.toggle(SUELTA, suelto);
    fijar.setAttribute("aria-pressed", suelto ? "true" : "false");
    var texto = suelto ? "Fijar la barra lateral" : "Soltar la barra lateral";
    fijar.setAttribute("aria-label", texto);
    fijar.title = texto;
  }
  // Al soltarla con el ratón encima, el cursor sigue sobre la barra y el riel se quedaba abierto hasta quitarlo, como si
  // el botón no hubiera funcionado. Mientras el cursor no salga de ella, el riel se queda cerrado (co-riel-soltando).
  var SOLTANDO = "co-riel-soltando";
  function cerrarAlSoltar() {
    raiz.classList.add(SOLTANDO);
    var terminar = function () {
      raiz.classList.remove(SOLTANDO);
      riel.removeEventListener("mouseleave", terminar);
    };
    riel.addEventListener("mouseleave", terminar);
  }
  fijar.addEventListener("click", function () {
    suelto = !suelto;
    try { window.localStorage.setItem(CLAVE, suelto ? "1" : "0"); } catch (e) { /* solo esta página */ }
    raiz.classList.remove(SOLTANDO);
    pintar();
    if (suelto) cerrarAlSoltar();
  });
  var marca = tope.querySelector(".dm-riel-marca");
  tope.insertBefore(fijar, marca ? marca.nextSibling : tope.firstChild);
  pintar();
})();

// Permisos de un usuario (configuracion/usuario_form.html): lo que se mueve se ve en el momento. Crear o editar sin ver
// no existe (nucleo.ajustes.normalizar): al prender «Crear» o «Editar» se prende «Ver», y al apagar «Ver» se apagan
// las otras dos; y la columna «Su rol» de la fila cambia sus letras en cuanto se mueve un interruptor («Ver y editar»,
// «Ver, crear y editar», «Ninguno»…), con una nota de lo que da el rol mientras sea distinto. Con algo sin guardar, el
// botón «Guardar permisos» se resalta y el navegador avisa antes de salir sin guardar. Nada se guarda al moverlo: solo
// con «Guardar permisos» (el texto de nucleo.ajustes.TEXTO_LETRAS es el mismo que este).
(function () {
  "use strict";
  var form = document.querySelector("form[data-co-permisos]");
  if (!form) return;
  var TEXTO = { "": "Ninguno", "V": "Ver", "VC": "Ver y crear", "VE": "Ver y editar", "VCE": "Ver, crear y editar" };
  var boton = form.querySelector("[data-co-guardar-permisos]");
  var aviso = form.querySelector("[data-co-permisos-aviso]");
  var sucio = false, enviando = false;
  function marcar() {
    sucio = true;
    if (boton) boton.classList.add("dm-btn-primario");
    if (aviso) aviso.hidden = false;
  }
  // Las letras que dicen hoy los interruptores de la fila de un módulo (C o E llevan siempre V).
  function letrasDe(fila) {
    var hay = function (l) { var c = fila.querySelector('input.co-interruptor[value="' + l + '"]'); return !!(c && c.checked); };
    var v = hay("V"), c = hay("C"), e = hay("E");
    return (v || c || e ? "V" : "") + (c ? "C" : "") + (e ? "E" : "");
  }
  // Pone en la columna «Su rol» lo que dicen ahora los interruptores y, si no es lo del rol, lo que da el rol.
  function pintarFila(fila) {
    var celda = fila.querySelector("[data-co-rol-celda]");
    if (!celda) return;
    var nivel = celda.querySelector("[data-co-nivel]"), nota = celda.querySelector("[data-co-base-nota]");
    var actual, texto;
    if (fila.hasAttribute("data-co-modulo")) {
      actual = letrasDe(fila);
      texto = TEXTO[actual] || actual;
    } else {
      var c = fila.querySelector("input.co-interruptor");
      actual = c && c.checked ? "1" : "0";
      texto = actual === "1" ? "Sí" : "No";
    }
    if (nivel) nivel.textContent = texto;
    if (nota) {
      nota.textContent = "Rol: " + celda.dataset.coBaseTexto;
      nota.hidden = actual === celda.dataset.coBase;
    }
  }
  form.addEventListener("change", function (evento) {
    var campo = evento.target;
    if (!campo.matches || !campo.matches("input.co-interruptor")) return;
    var fila = campo.closest("tr");
    if (/^m-/.test(campo.name)) {
      var letra = function (l) { return fila && fila.querySelector('input[name="' + campo.name + '"][value="' + l + '"]'); };
      if (campo.value !== "V" && campo.checked && letra("V")) letra("V").checked = true;
      if (campo.value === "V" && !campo.checked) ["C", "E"].forEach(function (l) { if (letra(l)) letra(l).checked = false; });
    }
    if (fila) pintarFila(fila);
    marcar();
  });
  form.addEventListener("submit", function () { enviando = true; });
  window.addEventListener("beforeunload", function (evento) {
    if (sucio && !enviando) { evento.preventDefault(); evento.returnValue = ""; }
  });
  form.querySelectorAll("tr[data-co-modulo], tr[data-co-bandera]").forEach(pintarFila);

  // Al elegir otro rol arriba, la tabla muestra lo que ese rol daría. Es solo una vista previa: «Guardar permisos» queda
  // apagado (ajustaría el rol anterior) y el rol se aplica al guardar los datos de la cuenta.
  var selector = document.getElementById("id_rol");
  var datos = document.getElementById("permisos-por-rol");
  var avisoRol = document.querySelector("[data-co-rol-aviso]");
  if (!selector || !datos) return;
  var porRol;
  try { porRol = JSON.parse(datos.textContent); } catch (e) { return; }
  var original = selector.value;
  var guardado = [];
  form.querySelectorAll("input.co-interruptor").forEach(function (c) { guardado.push([c, c.checked]); });
  form.querySelectorAll("[data-co-rol-celda]").forEach(function (c) {
    c.dataset.originalBase = c.dataset.coBase;
    c.dataset.originalBaseTexto = c.dataset.coBaseTexto;
  });
  function basar(fila, letras, texto) {
    var celda = fila.querySelector("[data-co-rol-celda]");
    if (!celda) return;
    celda.dataset.coBase = letras;
    celda.dataset.coBaseTexto = texto;
  }
  selector.addEventListener("change", function () {
    var rol = porRol[selector.value];
    var previa = selector.value !== original && !!rol;
    if (!previa) {
      guardado.forEach(function (par) { par[0].checked = par[1]; });
      form.querySelectorAll("[data-co-rol-celda]").forEach(function (c) {
        c.dataset.coBase = c.dataset.originalBase;
        c.dataset.coBaseTexto = c.dataset.originalBaseTexto;
      });
    } else {
      form.querySelectorAll("tr[data-co-modulo]").forEach(function (fila) {
        var d = rol.m[fila.dataset.coModulo];
        if (!d) return;
        basar(fila, d[1], d[0]);
        fila.querySelectorAll("input.co-interruptor").forEach(function (c) { c.checked = d[1].indexOf(c.value) !== -1; });
      });
      form.querySelectorAll("tr[data-co-bandera]").forEach(function (fila) {
        var si = !!rol.b[fila.dataset.coBandera];
        basar(fila, si ? "1" : "0", si ? "Sí" : "No");
        fila.querySelector("input.co-interruptor").checked = si;
      });
    }
    form.querySelectorAll("tr[data-co-modulo], tr[data-co-bandera]").forEach(pintarFila);
    if (boton) boton.disabled = previa;
    if (avisoRol) avisoRol.hidden = !previa;
  });
})();

// Color de la razón social (configuracion/_campo_color.html): el selector y el hexadecimal se copian entre sí y la
// muestra toma los tokens que tomaría el marco. Las cuentas son las de nucleo/color.py y djangom/color.py (contraste
// WCAG 2); si cambian allá, cambian aquí.
(function () {
  "use strict";
  var HEX = /^#[0-9a-fA-F]{6}$/;
  function rgb(h) { return [1, 3, 5].map(function (i) { return parseInt(h.slice(i, i + 2), 16); }); }
  function hex(c) { return "#" + c.map(function (v) { return ("0" + Math.max(0, Math.min(255, Math.round(v))).toString(16)).slice(-2); }).join(""); }
  function luz(h) {
    var c = rgb(h).map(function (v) { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function contraste(a, b) { var x = luz(a), y = luz(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }
  function mezclar(a, b, p) { var x = rgb(a), y = rgb(b); return hex(x.map(function (v, i) { return v * p + y[i] * (1 - p); })); }
  function oscurecer(h, contra) {
    var r = h, paso = 0;
    while (contraste(r, contra) < 4.5 && paso < 50) { paso += 1; r = mezclar(h, "#000000", 1 - paso * 0.02); }
    return r;
  }
  function tokens(h) {
    h = h.toLowerCase();
    var primario = oscurecer(h, "#ffffff"), fondo = mezclar(h, "#ffffff", 0.1);
    return { "--dm-primario": primario, "--dm-primario-oscuro": mezclar(primario, "#000000", 0.8),
      "--dm-primario-tinta": "#ffffff", "--dm-activo-fondo": fondo, "--dm-activo-tinta": oscurecer(primario, fondo) };
  }
  function pintar(caja, h) {
    var muestra = caja.querySelector("[data-co-color-muestra]");
    if (!muestra) return;
    muestra.removeAttribute("style");
    if (!HEX.test(h)) return;
    var t = tokens(h);
    Object.keys(t).forEach(function (k) { muestra.style.setProperty(k, t[k]); });
  }
  document.addEventListener("input", function (evento) {
    var campo = evento.target, caja = campo.closest && campo.closest("[data-co-color]");
    if (!caja) return;
    var selector = caja.querySelector("[data-co-color-selector]"), texto = caja.querySelector("[data-co-color-hex]");
    if (campo === selector) { texto.value = selector.value.toUpperCase(); pintar(caja, selector.value); }
    if (campo === texto) {
      var valor = texto.value.trim();
      if (HEX.test(valor)) selector.value = valor.toLowerCase();
      pintar(caja, valor);
    }
  });
})();
