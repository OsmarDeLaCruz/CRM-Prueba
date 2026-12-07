/* Conversión de un precio al cambiar la moneda de la cotización (editor y su prueba en node).
   Un tipo de cambio es «pesos por una unidad de la moneda»; el del peso es 1. precio_nuevo = precio × tc_viejo / tc_nuevo,
   a centavos. Sin tipo de cambio válido de alguno de los dos lados, devuelve null: el precio se deja como estaba. */
(function (raiz) {
  "use strict";
  function tasa(moneda, tc) {
    if (moneda === "MXN") return 1;
    const n = parseFloat(tc);
    return Number.isFinite(n) && n > 0 ? n : null;
  }
  function convertir(monto, deMoneda, deTc, aMoneda, aTc) {
    const m = parseFloat(monto);
    if (!Number.isFinite(m)) return null;
    if (deMoneda === aMoneda) return m.toFixed(2);
    const de = tasa(deMoneda, deTc);
    const a = tasa(aMoneda, aTc);
    if (de === null || a === null) return null;
    return (Math.round((m * de / a + Number.EPSILON) * 100) / 100).toFixed(2);
  }
  const api = { convertir };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else raiz.CoMoneda = api;
})(typeof window !== "undefined" ? window : globalThis);
