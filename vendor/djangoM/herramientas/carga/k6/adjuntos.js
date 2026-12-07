// Adjuntos: el expediente de un cliente. Abre su página de documentos, descarga archivos (uno de cada diez vueltas),
// baja todo en un .zip (una de cada cien), mira los documentos de una oportunidad y sube un archivo (una de cada 50).
import http from "k6/http";
import { check } from "k6";
import { BASE, MUESTRAS, cualquiera, entrar, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.adjuntos;
export const options = opciones();
export const handleSummary = resumen("adjuntos");

const entero = (n) => Math.floor(Math.random() * n);
const pdf = (n) => `%PDF-1.4\n1 0 obj<</Title(Carga ${n})>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n${"0".repeat(300)}`;

// Subir como lo hace el navegador: multipart con el token CSRF de la página, que responde con redirección.
function subir(ruta) {
  const f = http.get(`${BASE}${ruta}`, { tags: { tipo: "pagina", nombre: "subir (form)" }, redirects: 0 });
  const token = (f.body.match(/name="csrfmiddlewaretoken" value="([^"]+)"/) || [])[1];
  const n = entero(1e9);
  const r = http.post(`${BASE}${ruta}subir/`, {
    csrfmiddlewaretoken: token,
    archivos: http.file(pdf(n), `carga-${n}.pdf`, "application/pdf"),
    descripcion: "Subido por la prueba de carga",
    next: ruta,
  }, { tags: { tipo: "pagina", nombre: "subir" }, redirects: 0, headers: { Referer: `${BASE}${ruta}` } });
  check(r, { "subir ok": (x) => [200, 204, 302, 303].includes(x.status) });
}

export default function () {
  entrar();
  const e = cualquiera(M.expedientes);
  const ruta = `/adjuntos/de/${M.ct_contacto}/${e.contacto}/`;
  pagina(`/contactos/${e.contacto}/?pestana=documentos`, "ficha del contacto documentos");
  pausa();
  pagina(ruta, "expediente");
  pausa();
  pagina(`/adjuntos/${cualquiera(e.adjuntos)}/`, "descarga");
  pausa();
  if (Math.random() < 0.1) {
    pagina(`/adjuntos/${cualquiera(cualquiera(M.expedientes).adjuntos)}/?descargar=1`, "descarga adjunta");
    pausa();
  }
  if (Math.random() < 0.3) {
    const o = cualquiera(M.oportunidades);
    pagina(`/adjuntos/de/${M.ct_oportunidad}/${o.oportunidad}/`, "documentos de oportunidad");
    pausa();
    pagina(`/adjuntos/${o.adjunto}/`, "descarga de oportunidad");
    pausa();
  }
  if (Math.random() < 0.01) {
    pagina(`${ruta}zip/`, "zip");
    pausa();
  }
  if (Math.random() < 0.02) {
    subir(ruta);
    pausa();
  }
}
