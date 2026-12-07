// Automatizaciones: las pantallas que un CRM armaría sobre las acciones del módulo (listado de reglas, detalle,
// historial de ejecuciones con filtros y detalle de una ejecución; ver declaraciones.py, el módulo aún no trae HTML)
// y el webhook entrante: POST firmado con HMAC-SHA256, ~5 % de las vueltas.
import http from "k6/http";
import { check } from "k6";
import crypto from "k6/crypto";
import exec from "k6/execution";
import { BASE, MUESTRAS, cualquiera, entrar, json, opciones, pausa, resumen } from "./comun.js";

const M = MUESTRAS.automatizaciones;
const P_WEBHOOK = Number(__ENV.P_WEBHOOK || 0.05);

export const options = opciones();
export const handleSummary = resumen("automatizaciones");

function webhook() {
  const w = cualquiera(M.webhooks);
  // Un id distinto por envío: el mismo id repetido no dispara dos veces y no mediría el trabajo de la regla.
  const id = `k6-${exec.vu.idInTest}-${exec.vu.iterationInInstance}-${Date.now()}`;
  const cuerpo = JSON.stringify({ evento: "pedido.pagado", pedido: id, total: 1234.5, cliente: { nombre: "Carga" } });
  const firma = `sha256=${crypto.hmac("sha256", w.secreto, cuerpo, "hex")}`;
  const r = http.post(`${BASE}/automatizaciones/webhook/${w.token}/`, cuerpo, {
    tags: { tipo: "pagina", nombre: "webhook entrante" },
    redirects: 0,
    headers: { "Content-Type": "application/json", "X-Djangom-Firma": firma, "X-Djangom-Id": id },
  });
  check(r, { "webhook entrante 202": (x) => x.status === 202 });
}

export default function () {
  entrar();
  json("/ui/automatizaciones/", "reglas listado");
  pausa();
  json(`/ui/automatizaciones/${cualquiera(M.reglas)}/`, "regla detalle");
  pausa();
  json("/ui/automatizaciones/ejecuciones/", "ejecuciones historial");
  pausa();
  json(`/ui/automatizaciones/ejecuciones/?regla=${cualquiera(M.reglas)}&limite=100`, "ejecuciones por regla");
  pausa();
  json(`/ui/automatizaciones/ejecuciones/?mes=${cualquiera(M.meses)}&estado=${cualquiera(M.estados)}`, "ejecuciones por mes y estado");
  pausa();
  json(`/ui/automatizaciones/ejecucion/${cualquiera(M.ejecuciones)}/`, "ejecucion detalle");
  pausa();
  if (Math.random() < P_WEBHOOK) {
    webhook();
    pausa();
  }
}
