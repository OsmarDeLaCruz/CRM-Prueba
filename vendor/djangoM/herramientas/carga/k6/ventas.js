// Ventas: el día de una vendedora. Abre el listado (página y fragmento htmx), lo filtra por estado, por «mis ventas»,
// por cliente, por saldo y por periodo (un mes y un rango), busca por folio o cliente, pagina, pide el JSON, abre el
// detalle de una venta y la pestaña «Ventas» del cliente, edita un borrador y abre la pantalla de entrega de un
// pedido. Una de cada 20 vueltas da de alta una cotización con partidas (recalculando como captura.js) y una de cada
// 100 exporta el Excel y saca el PDF.
import { MUESTRAS, cualquiera, entrar, enviar, fragmento, json, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.ventas;
// P_ESCRITURA y P_EXPORTE suben la proporción en la prueba de humo, para que toque los POST y los exportes.
const P_ESCRITURA = Number(__ENV.P_ESCRITURA || 0.05);
const P_EXPORTE = Number(__ENV.P_EXPORTE || 0.01);
export const options = opciones();
export const handleSummary = resumen("ventas");

function rango() {
  const fin = new Date(Date.now() - Math.floor(Math.random() * 700) * 864e5);
  const inicio = new Date(fin.getTime() - (7 + Math.floor(Math.random() * 80)) * 864e5);
  const iso = (d) => d.toISOString().slice(0, 10);
  return `periodo=rango&desde=${iso(inicio)}&hasta=${iso(fin)}`;
}

function uuid() {
  return "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/x/g, () => Math.floor(Math.random() * 16).toString(16));
}

function altaCotizacion(cliente) {
  const n = 1 + Math.floor(Math.random() * 5);
  const datos = {
    token: uuid(), cliente: `${cliente}`, fecha: new Date().toISOString().slice(0, 10), moneda: "MXN",
    tipo_cambio: "1", condicion: "credito", dias_credito: "30", metodo_pago: "PPD", forma_pago: "", uso_cfdi: "G03",
    notas: "", notas_internas: "Carga", "partidas-TOTAL_FORMS": `${n}`, "partidas-INITIAL_FORMS": "0",
    "partidas-MIN_NUM_FORMS": "0", "partidas-MAX_NUM_FORMS": "200",
  };
  for (let i = 0; i < n; i++) {
    datos[`partidas-${i}-producto`] = `${cualquiera(M.productos)}`;
    datos[`partidas-${i}-cantidad`] = `${cualquiera([1, 2, 5, 10])}`;
    datos[`partidas-${i}-precio_unitario`] = "";
    datos[`partidas-${i}-descuento_porcentaje`] = "0";
    datos[`partidas-${i}-ORDER`] = `${i + 1}`;
  }
  enviar(`/ventas/nueva/?cliente=${cliente}`, "/ventas/calcular/", datos, "calcular");
  pausa();
  enviar("/ventas/nueva/", "/ventas/nueva/", datos, "alta");
}

export default function () {
  entrar();
  pagina("/ventas/", "listado");
  pausa();
  fragmento(`/ventas/?estado=${cualquiera(["abiertas", "cotizaciones", "pedidos", "entregada", "cancelada"])}`, "listado estado");
  pausa();
  fragmento(`/ventas/?vendedor=yo&periodo=mes&mes=${cualquiera(M.meses)}`, "listado mes");
  pausa();
  fragmento(`/ventas/?${rango()}&estado=pedidos`, "listado rango");
  pausa();
  fragmento(`/ventas/?q=${encodeURIComponent(cualquiera(M.palabras.concat(M.folios)))}`, "listado busqueda");
  pausa();
  fragmento(`/ventas/?estado=pedidos&pagina=${1 + Math.floor(Math.random() * 30)}`, "listado pagina");
  pausa();
  fragmento("/ventas/?extra=con_saldo", "listado con saldo");
  pausa();
  json(`/ventas/?periodo=este_mes&pagina=${1 + Math.floor(Math.random() * 3)}`, "listado json");
  pausa();
  const cliente = cualquiera(M.clientes);
  pagina(`/ventas/?cliente=${cliente}`, "listado cliente");
  pausa();
  pagina(`/contactos/${cliente}/?pestana=ventas`, "contacto ventas");
  pausa();
  const pk = cualquiera(M.pks);
  pagina(`/ventas/${pk}/`, "detalle");
  pausa();
  if (M.borradores.length && Math.random() < 0.3) {
    pagina(`/ventas/${cualquiera(M.borradores)}/editar/`, "editar");
    pausa();
  }
  if (M.por_entregar.length && Math.random() < 0.3) {
    pagina(`/ventas/${cualquiera(M.por_entregar)}/entrega/`, "entrega");
    pausa();
  }
  if (Math.random() < P_ESCRITURA) {
    altaCotizacion(cliente);
    pausa();
  }
  if (Math.random() < P_EXPORTE) {
    pagina(`/ventas/exportar/?periodo=mes&mes=${cualquiera(M.meses)}`, "exportar");
    pagina(`/ventas/${pk}/pdf/`, "pdf");
    pausa();
  }
}
