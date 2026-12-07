// Importar contactos: ~2 % de los usuarios (jefes: la vista pide contactos.administrar) importa un .xlsx de 500 filas
// en tres pasos (subir, vista previa, confirmar); el resto navega el listado de contactos.
// Mitad de las importaciones usan el archivo con 5 % de errores (la vista no deja confirmarlo: 422) y mitad uno limpio
// que sí se aplica (los archivos se reparten entre las vueltas; repetir uno da «sin cambios»).
import http from "k6/http";
import { check } from "k6";
import { BASE, MUESTRAS, cualquiera, entrar, fragmento, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.importar;
const DATOS = __ENV.DATOS || "/datos";
const MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
const CON_ERRORES = open(`${DATOS}/${M.con_errores}`, "b");
const LIMPIOS = [];
for (let k = 0; k < M.limpios; k++) LIMPIOS.push(open(`${DATOS}/importar_limpio_${k}.xlsx`, "b"));
// Fracción de las vueltas de un jefe que importa: 2 % de 500 usuarios son 10 de los 50 jefes.
const P_IMPORTAR = Number(__ENV.P_IMPORTAR || 0.2);

export const options = opciones();
export const handleSummary = resumen("importar");

const RUTA = "/contactos/importar/";

function enviar(datos, nombre, aceptados, token) {
  const r = http.post(`${BASE}${RUTA}`, { csrfmiddlewaretoken: token, ...datos }, {
    tags: { tipo: "pagina", nombre },
    redirects: 0,
    headers: { Referer: `${BASE}${RUTA}` },
    timeout: "120s",
    responseCallback: http.expectedStatuses({ min: 200, max: 399 }, 422), // 422: confirmar un archivo con errores
  });
  check(r, { [`${nombre} ok`]: (x) => aceptados.includes(x.status) });
  return r;
}

function importar(archivo, nombreArchivo, confirmaDe) {
  const f = pagina(RUTA, "importar abrir");
  const csrf = (f.body.match(/name="csrfmiddlewaretoken" value="([^"]+)"/) || [])[1];
  pausa();
  const previa = enviar(
    { accion: "revisar", archivo: http.file(archivo, nombreArchivo, MIME) },
    "importar subir y vista previa", [200], csrf,
  );
  const token = (previa.body.match(/name="token" value="([0-9a-f]{32})"/) || [])[1];
  check(previa, { "importar previa trae token": () => Boolean(token) });
  if (!token) return;
  pausa();
  if (confirmaDe === "rechaza") {
    enviar({ accion: "confirmar", token }, "importar confirmar con errores", [422], csrf);
  } else {
    enviar({ accion: "confirmar", token }, "importar confirmar", [302, 303], csrf);
  }
}

export default function () {
  const s = entrar();
  pagina("/contactos/", "listado");
  pausa();
  fragmento(`/contactos/?pagina=${1 + Math.floor(Math.random() * 20)}`, "listado pagina");
  pausa();
  fragmento(`/contactos/?q=${encodeURIComponent(cualquiera(M.palabras))}`, "listado busqueda");
  pausa();
  if (M.jefes.includes(s.usuario) && Math.random() < P_IMPORTAR) {
    if (Math.random() < 0.5) importar(CON_ERRORES, "contactos-con-errores.xlsx", "rechaza");
    else importar(cualquiera(LIMPIOS), "contactos.xlsx", "aplica");
    pausa();
  }
}
