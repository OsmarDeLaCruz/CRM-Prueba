// Lo que comparten los escenarios: sesión por usuario virtual, pausas humanas, umbrales y modos de carga.
// MODO=sostenido (VUS usuarios durante DURACION) | techo (rampa hasta que el p95 pase de 1 s).
import http from "k6/http";
import { check, sleep } from "k6";
import exec from "k6/execution";
import { SharedArray } from "k6/data";

export const BASE = __ENV.BASE || "http://app:8000";
const DATOS = __ENV.DATOS || "/datos";
// Una sola copia para todos los usuarios virtuales: con un JSON.parse por VU, 600 VUs y las muestras de los 13 módulos
// k6 llegó a 4.2 GB y el kernel lo mató (OOM global del VPS, 2026-10-31). Cada VU decodifica solo el módulo que lee.
const SESIONES = new SharedArray("sesiones", () => JSON.parse(open(`${DATOS}/sesiones.json`)));
const _CRUDAS = new SharedArray("muestras", () =>
  Object.entries(JSON.parse(open(`${DATOS}/muestras.json`))).map(([modulo, datos]) => JSON.stringify([modulo, datos])),
);
const _CLAVES = new SharedArray("claves", () => Object.keys(JSON.parse(open(`${DATOS}/muestras.json`))));
const _LEIDAS = {};
export const MUESTRAS = new Proxy({}, {
  has: (_, modulo) => _CLAVES.includes(modulo),
  get(_, modulo) {
    if (!(modulo in _LEIDAS)) {
      const i = _CLAVES.indexOf(modulo);
      _LEIDAS[modulo] = i < 0 ? undefined : JSON.parse(_CRUDAS[i])[1];
    }
    return _LEIDAS[modulo];
  },
});
const VUS = Number(__ENV.VUS || 500);
const PAUSA_MIN = Number(__ENV.PAUSA_MIN || 3);
const PAUSA_MAX = Number(__ENV.PAUSA_MAX || 8);

// Un minuto de calentamiento (20 usuarios) antes de medir: workers recién levantados, caché vacía y pool abriendo
// conexiones daban picos de 2 s que el p95 acumulado de k6 arrastraba toda la corrida. Los umbrales solo miran el
// escenario medido; el techo real lo calcula por_pantalla.py por ventanas de 15 s, no con el acumulado.
const CALENTAMIENTO = {
  executor: "constant-vus",
  vus: 20,
  duration: __ENV.CALENTAMIENTO || "1m",
  gracefulStop: "0s",
};
const DESPUES = __ENV.CALENTAMIENTO || "1m";
const TENDENCIAS = ["avg", "med", "p(90)", "p(95)", "p(99)", "max"];

export function opciones() {
  if (__ENV.MODO === "techo") {
    return {
      scenarios: {
        calentamiento: CALENTAMIENTO,
        techo: {
          executor: "ramping-vus",
          startTime: DESPUES,
          startVUs: Number(__ENV.TECHO_INICIO || 1),
          stages: [{ duration: __ENV.RAMPA || "15m", target: Number(__ENV.TECHO_MAX || 5000) }],
          gracefulRampDown: "0s",
        },
      },
      thresholds: {
        // Solo freno de mano, tarde y holgado: el techo sale de las ventanas de por_pantalla.py. Un freno a los 30 s
        // cortaba la rampa por el primer golpe de páginas con la caché fría.
        "http_req_failed{scenario:techo}": [{ threshold: "rate<0.05", abortOnFail: true, delayAbortEval: "2m" }],
        "http_req_duration{tipo:pagina,scenario:techo}": [{ threshold: "p(95)<4000", abortOnFail: true, delayAbortEval: "2m" }],
      },
      summaryTrendStats: TENDENCIAS,
    };
  }
  return {
    scenarios: {
      calentamiento: CALENTAMIENTO,
      sostenido: {
        executor: "ramping-vus",
        startTime: DESPUES,
        startVUs: 20,
        stages: [
          { duration: "1m", target: VUS },
          { duration: __ENV.DURACION || "5m", target: VUS },
        ],
        gracefulRampDown: "10s",
      },
    },
    thresholds: {
      "http_req_failed{scenario:sostenido}": ["rate<0.001"],
      "http_req_duration{tipo:pagina,scenario:sostenido}": ["p(95)<500", "p(99)<1000"],
    },
    summaryTrendStats: TENDENCIAS,
  };
}

// Cada usuario virtual entra con la sesión de una cuenta distinta (vuelve a empezar si hay más VUs que cuentas).
export function entrar() {
  const s = SESIONES[(exec.vu.idInTest - 1) % SESIONES.length];
  http.cookieJar().set(BASE, "sessionid", s.sesion);
  return s;
}

export function pausa(min = PAUSA_MIN, max = PAUSA_MAX) {
  sleep(min + Math.random() * (max - min));
}

export function cualquiera(lista) {
  return lista[Math.floor(Math.random() * lista.length)];
}

const HTMX = { "HX-Request": "true" };
const JSON_ = { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" };

// GET de una página completa; `nombre` agrupa las URL con pk distinto en una sola métrica.
export function pagina(ruta, nombre, extra = {}) {
  const r = http.get(`${BASE}${ruta}`, { tags: { tipo: "pagina", nombre }, redirects: 0, ...extra });
  check(r, { [`${nombre} 200`]: (x) => x.status === 200 });
  return r;
}

export function fragmento(ruta, nombre) {
  return pagina(ruta, nombre, { headers: HTMX });
}

export function json(ruta, nombre) {
  return pagina(ruta, nombre, { headers: JSON_ });
}

// POST de formulario con el token CSRF de la página del formulario; 200, 204 o redirección cuentan como éxito.
export function enviar(rutaFormulario, rutaPost, datos, nombre, extra = {}) {
  const f = http.get(`${BASE}${rutaFormulario}`, { tags: { tipo: "pagina", nombre: `${nombre} (form)` }, redirects: 0 });
  const token = (f.body.match(/name="csrfmiddlewaretoken" value="([^"]+)"/) || [])[1];
  const r = http.post(`${BASE}${rutaPost}`, { csrfmiddlewaretoken: token, ...datos }, {
    tags: { tipo: "pagina", nombre },
    redirects: 0,
    headers: { Referer: `${BASE}${rutaFormulario}`, ...(extra.headers || {}) },
  });
  check(r, { [`${nombre} ok`]: (x) => [200, 204, 302, 303].includes(x.status) });
  return r;
}

export function resumen(modulo) {
  return (data) => {
    const salida = `${__ENV.RESULTADOS || "/resultados"}/${modulo}-${__ENV.MODO || "sostenido"}-${__ENV.ETIQUETA || "local"}.json`;
    return { [salida]: JSON.stringify(data, null, 1), stdout: textoResumen(data) };
  };
}

function textoResumen(data) {
  const medido = __ENV.MODO === "techo" ? "techo" : "sostenido";
  const d = data.metrics[`http_req_duration{tipo:pagina,scenario:${medido}}`] || data.metrics.http_req_duration;
  const v = d.values;
  const fallas = data.metrics.http_req_failed.values.rate;
  const rps = data.metrics.http_reqs.values.rate;
  const vus = data.metrics.vus.values.max;
  return `\nVUs max ${vus}  req/s ${rps.toFixed(1)}  p50 ${v.med.toFixed(0)} ms  p95 ${v["p(95)"].toFixed(0)} ms  p99 ${v["p(99)"].toFixed(0)} ms  max ${v.max.toFixed(0)} ms  fallas ${(fallas * 100).toFixed(2)} %\n`;
}
