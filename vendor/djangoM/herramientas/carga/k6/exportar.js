// Exportar: ~5 % de las vueltas descarga un archivo (Excel o PDF del listado de contactos, con y sin filtros) mientras
// el resto navega el listado. El exporte de la tabla completa (estado=todos) va aparte, con su propia métrica
// «exportar contactos completo»; catalogo y ventas se incluyen solo si su siembra está en las muestras.
// Los exportes llevan tipo "exporte" y no entran en el umbral de 500 ms de las páginas.
import http from "k6/http";
import { check } from "k6";
import { BASE, MUESTRAS, cualquiera, entrar, fragmento, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.exportar;
const P_EXPORTE = Number(__ENV.P_EXPORTE || 0.05);
const P_COMPLETO = Number(__ENV.P_COMPLETO || 0.01);
const NOMBRES = [
  "exportar contactos excel sin filtros",
  "exportar contactos excel filtrado",
  "exportar contactos pdf sin filtros",
  "exportar contactos pdf filtrado",
  "exportar contactos completo",
  "exportar catalogo excel",
  "exportar ventas excel",
];

const base = opciones();
// Un umbral que siempre pasa solo para que k6 reporte la métrica de cada exporte por separado.
for (const n of NOMBRES) base.thresholds[`http_req_duration{nombre:${n}}`] = ["p(95)<300000"];
export const options = base;
export const handleSummary = resumen("exportar");

function descargar(ruta, nombre, tipoEsperado) {
  const r = http.get(`${BASE}${ruta}`, {
    tags: { tipo: "exporte", nombre },
    redirects: 0,
    responseType: "none",
    timeout: "180s",
  });
  check(r, {
    [`${nombre} 200`]: (x) => x.status === 200,
    [`${nombre} tipo`]: (x) => (x.headers["Content-Type"] || "").includes(tipoEsperado),
  });
}

const EXCEL = "spreadsheetml";
const PDF = "application/pdf";

export default function () {
  entrar();
  pagina("/contactos/", "listado");
  pausa();
  fragmento(`/contactos/?pagina=${1 + Math.floor(Math.random() * 20)}`, "listado pagina");
  pausa();
  fragmento(`/contactos/?q=${encodeURIComponent(cualquiera(M.palabras))}`, "listado busqueda");
  pausa();
  if (Math.random() < P_EXPORTE) {
    const q = encodeURIComponent(cualquiera(M.palabras));
    const caso = Math.floor(Math.random() * 4);
    if (caso === 0) descargar("/contactos/exportar/", "exportar contactos excel sin filtros", EXCEL);
    else if (caso === 1) descargar(`/contactos/exportar/?q=${q}&tipo=empresa`, "exportar contactos excel filtrado", EXCEL);
    else if (caso === 2) descargar("/exportes/contactos.pdf", "exportar contactos pdf sin filtros", PDF);
    else descargar(`/exportes/contactos.pdf?q=${q}`, "exportar contactos pdf filtrado", PDF);
    if (MUESTRAS.catalogo && Math.random() < 0.3) descargar("/catalogo/exportar/", "exportar catalogo excel", EXCEL);
    if (MUESTRAS.ventas && Math.random() < 0.3) descargar("/ventas/exportar/", "exportar ventas excel", EXCEL);
    pausa();
  }
  if (Math.random() < P_COMPLETO) {
    descargar("/contactos/exportar/?estado=todos", "exportar contactos completo", EXCEL);
    pausa();
  }
}
