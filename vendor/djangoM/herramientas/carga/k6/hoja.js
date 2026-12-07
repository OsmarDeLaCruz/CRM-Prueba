// Hoja de contactos: abrir, filtrar, buscar, ordenar, paginar; ~10 % de las vueltas edita una celda y ~1 % hace una
// edición masiva con vista previa. Las filas y los valores originales salen de la propia página, como los ve una persona.
import http from "k6/http";
import { check } from "k6";
import { BASE, MUESTRAS, cualquiera, entrar, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.hoja;
const RUTA = "/hoja/contactos/";
export const options = opciones();
export const handleSummary = resumen("hoja");

const JSON_ = { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" };

// Filas de la página: [{pk, celdas: {campo: original}}] con las celdas editables.
function filas(cuerpo) {
  const salida = [];
  for (const trozo of cuerpo.split("<tr data-pk=").slice(1)) {
    const pk = (trozo.match(/^"(\d+)"/) || [])[1];
    if (!pk) continue;
    const celdas = {};
    for (const m of trozo.matchAll(/<td data-campo="([a-z_]+)"[^>]*data-original="([^"]*)"/g)) celdas[m[1]] = m[2];
    salida.push({ pk, celdas });
  }
  return salida;
}

// La página de la hoja del proyecto de carga no lleva el token (no hay hx-headers en su base): se toma de un
// formulario, solo cuando la vuelta escribe.
function token() {
  const f = pagina("/contactos/nuevo/", "hoja token (form)");
  return (f.body.match(/name="csrfmiddlewaretoken" value="([^"]+)"/) || [])[1] || "";
}

function post(ruta, cuerpo, nombre, csrf, aceptados) {
  const r = http.post(`${BASE}${ruta}`, cuerpo, {
    tags: { tipo: "pagina", nombre },
    redirects: 0,
    headers: { ...JSON_, "X-CSRFToken": csrf, "Content-Type": "application/x-www-form-urlencoded" },
  });
  check(r, { [`${nombre} ok`]: (x) => aceptados.includes(x.status) });
  return r;
}

const EDITABLES = {
  telefono: () => `33${Math.floor(10000000 + Math.random() * 89999999)}`,
  correo: () => `hoja${Math.floor(Math.random() * 1e9)}@ejemplo.mx`,
  sitio: () => `https://ejemplo${Math.floor(Math.random() * 1e6)}.mx`,
  nombre_comercial: () => `Comercial ${Math.floor(Math.random() * 1e6)}`,
};

export default function () {
  entrar();
  const r = pagina(RUTA, "hoja abrir");
  pausa();
  pagina(`${RUTA}?orden=${cualquiera(["nombre", "-nombre", "telefono", "-creado", "responsable"])}`, "hoja ordenar");
  pausa();
  pagina(`${RUTA}?tipo=empresa&es_cliente=si&orden=nombre`, "hoja filtrar");
  pausa();
  pagina(`${RUTA}?responsable=${cualquiera(M.responsables)}`, "hoja filtrar responsable");
  pausa();
  const pag = pagina(`${RUTA}?q=${encodeURIComponent(cualquiera(M.palabras))}`, "hoja buscar");
  pausa();
  pagina(`${RUTA}?pagina=${1 + Math.floor(Math.random() * 20)}&orden=nombre`, "hoja paginar");
  pausa();
  pagina(`${RUTA}?periodo=este_mes`, "hoja periodo");
  pausa();

  const visibles = filas(pag.body).length ? filas(pag.body) : filas(r.body);
  if (visibles.length && Math.random() < Number(__ENV.P_EDITAR || 0.1)) {
    const csrf = token();
    const fila = cualquiera(visibles);
    const campo = cualquiera(Object.keys(EDITABLES).filter((c) => c in fila.celdas));
    if (campo) {
      const cuerpo = `valor=${encodeURIComponent(EDITABLES[campo]())}&original=${encodeURIComponent(fila.celdas[campo])}`;
      post(`${RUTA}celda/${fila.pk}/${campo}/`, cuerpo, "hoja editar celda", csrf, [200, 409]);
      pausa();
    }
  }
  if (visibles.length > 2 && Math.random() < Number(__ENV.P_MASIVO || 0.01)) {
    const csrf = token();
    const ids = visibles.slice(0, 20).map((f) => `ids=${f.pk}`).join("&");
    const valor = encodeURIComponent(`https://masivo${Math.floor(Math.random() * 1e6)}.mx`);
    const base = `campo=sitio&valor=${valor}&${ids}`;
    post(`${RUTA}masivo/`, `${base}&previa=1`, "hoja masivo previa", csrf, [200]);
    pausa();
    post(`${RUTA}masivo/`, base, "hoja masivo aplicar", csrf, [200]);
    pausa();
  }
}
