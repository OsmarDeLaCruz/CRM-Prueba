// Embudo: el día de una vendedora. Abre el kanban, lo filtra, pide «Ver más» de una columna, abre oportunidades, revisa
// la lista con filtros y los indicadores (mes y rango); una de cada 20 vueltas mueve una tarjeta y una de cada 33 da de
// alta una oportunidad.
import http from "k6/http";
import { check } from "k6";
import { BASE, MUESTRAS, cualquiera, entrar, enviar, fragmento, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.embudo;
export const options = opciones();
export const handleSummary = resumen("embudo");

const entero = (n) => Math.floor(Math.random() * n);
const pad = (n) => String(n).padStart(2, "0");

// Las columnas del kanban y sus tarjetas, leídas del HTML igual que las lee tablero.js (data-dm-columna, data-dm-tarjeta).
function leerTablero(cuerpo) {
  const columnas = [];
  for (const parte of cuerpo.split('data-dm-columna="').slice(1)) {
    const valor = parte.slice(0, parte.indexOf('"'));
    const tarjetas = [...parte.matchAll(/data-dm-tarjeta="(\d+)"/g)].map((m) => m[1]);
    columnas.push({ valor, tarjetas });
  }
  return columnas;
}

// POST de mover como lo manda tablero.js: objeto, columna y desde, con el token CSRF y pidiendo JSON. Un 409 es otra
// persona que movió la misma tarjeta primero: respuesta válida del servidor, no una falla.
function moverTarjeta(pagina_) {
  const columnas = leerTablero(pagina_.body);
  const ruta = [...M.etapas.map(String), String(M.ganada)];
  const origen = columnas.filter((c) => c.tarjetas.length && ruta.slice(0, -1).includes(c.valor));
  if (!origen.length) return;
  const de = cualquiera(origen);
  const a = ruta[ruta.indexOf(de.valor) + 1];
  const token = (pagina_.body.match(/name="csrfmiddlewaretoken" value="([^"]+)"/) || [])[1];
  const r = http.post(`${BASE}/oportunidades/mover/`, { objeto: cualquiera(de.tarjetas), columna: a, desde: de.valor }, {
    tags: { tipo: "pagina", nombre: "tablero mover" },
    redirects: 0,
    headers: { "X-CSRFToken": token, Accept: "application/json", "X-Requested-With": "XMLHttpRequest", Referer: `${BASE}/oportunidades/` },
    responseCallback: http.expectedStatuses({ min: 200, max: 399 }, 409),
  });
  check(r, { "tablero mover ok": (x) => [200, 204, 409].includes(x.status) });
}

export default function () {
  entrar();
  const tablero = pagina("/oportunidades/", "tablero");
  pausa();
  fragmento("/oportunidades/?responsable=yo", "tablero mias");
  pausa();
  // «Ver N más» de una columna lleva a la lista de esa etapa; después se pagina.
  const etapa = cualquiera(M.etapas);
  pagina(`/oportunidades/lista/?etapa=${etapa}`, "tablero ver mas");
  pausa();
  fragmento(`/oportunidades/lista/?etapa=${etapa}&pagina=${2 + entero(5)}`, "tablero ver mas pagina");
  pausa();
  if (Math.random() < Number(__ENV.P_MOVER || 0.05)) {
    moverTarjeta(tablero);
    pausa();
  }

  pagina("/oportunidades/lista/", "lista");
  pausa();
  fragmento(`/oportunidades/lista/?pagina=${1 + entero(30)}`, "lista pagina");
  pausa();
  fragmento(`/oportunidades/lista/?estado=${cualquiera(["ganadas", "perdidas", "todas"])}`, "lista estado");
  pausa();
  fragmento(`/oportunidades/lista/?q=${encodeURIComponent(cualquiera(M.palabras))}`, "lista busqueda");
  pausa();
  fragmento(`/oportunidades/lista/?origen=${cualquiera(M.origenes)}&responsable=${cualquiera(M.vendedores)}`, "lista origen y responsable");
  pausa();
  const mes = cualquiera(M.meses);
  fragmento(`/oportunidades/lista/?estado=todas&cierre_periodo=mes&cierre_mes=${mes}`, "lista periodo mes");
  pausa();

  const abierta = cualquiera(M.abiertas);
  const detalle = pagina(`/oportunidades/${abierta}/`, "detalle");
  pausa();
  const contacto = (detalle.body.match(/\/contactos\/(\d+)\//) || [])[1];
  if (contacto) {
    fragmento(`/contactos/${contacto}/?pestana=oportunidades`, "detalle contacto oportunidades");
    pausa();
  }
  pagina(`/oportunidades/${cualquiera(M.cerradas)}/`, "detalle cerrada");
  pausa();

  pagina("/oportunidades/indicadores/", "indicadores");
  pausa();
  pagina(`/oportunidades/indicadores/?periodo=mes&mes=${cualquiera(M.meses)}`, "indicadores mes");
  pausa();
  const [anio, m] = cualquiera(M.meses).split("-");
  pagina(`/oportunidades/indicadores/?periodo=rango&desde=${anio}-${m}-01&hasta=${anio}-${m}-28&moneda=${cualquiera(["MXN", "USD"])}`, "indicadores rango");
  pausa();

  if (Math.random() < 0.03) {
    pagina("/oportunidades/nueva/", "alta formulario completo");
    pausa();
    const c = cualquiera(M.contactos);
    const cierre = new Date(Date.now() + (15 + entero(60)) * 864e5);
    enviar(`/oportunidades/nueva/?contacto=${c}`, `/oportunidades/nueva/?contacto=${c}`, {
      contacto_fijo: c,
      contacto: c,
      titulo: `Carga ${entero(1e9)}`,
      etapa: M.etapas[0],
      responsable: cualquiera(M.vendedores),
      monto: String(10000 + entero(500000)),
      moneda: "MXN",
      cierre_estimado: `${cierre.getFullYear()}-${pad(cierre.getMonth() + 1)}-${pad(cierre.getDate())}`,
      origen: cualquiera(M.origenes),
      notas: "Alta de la prueba de carga",
    }, "alta");
    pausa();
  }
}
