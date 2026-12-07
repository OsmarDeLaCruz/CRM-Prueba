// Pagos: el día de quien cobra. Revisa la bandeja de cobranza (vencidos, por tramo, por cliente, «mis clientes», por
// mes y por rango, búsqueda, páginas, fragmento htmx y JSON), la antigüedad de saldos (cobro y pago, a una fecha de
// corte), el estado de cuenta de un cliente (un mes y un rango) y su pestaña «Cuenta», abre recibos, la lista de
// pagos a proveedores y la pantalla de cobro de un cliente con la vista previa del reparto. Una de cada 20 vueltas
// registra un cobro y una de cada 100 exporta la bandeja y la antigüedad y saca el PDF del recibo y del estado de
// cuenta.
import { MUESTRAS, cualquiera, entrar, enviar, fragmento, json, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.pagos;
const JEFES = new Set(M.jefes);
// P_ESCRITURA y P_EXPORTE suben la proporción en la prueba de humo, para que toque los POST y los exportes.
const P_ESCRITURA = Number(__ENV.P_ESCRITURA || 0.05);
const P_EXPORTE = Number(__ENV.P_EXPORTE || 0.01);
export const options = opciones();
export const handleSummary = resumen("pagos");

const iso = (d) => d.toISOString().slice(0, 10);
function rango() {
  const fin = new Date(Date.now() - Math.floor(Math.random() * 300) * 864e5);
  return `periodo=rango&desde=${iso(new Date(fin.getTime() - 90 * 864e5))}&hasta=${iso(fin)}`;
}
function uuid() {
  return "xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx".replace(/x/g, () => Math.floor(Math.random() * 16).toString(16));
}
function cobro(cliente, venta, accion) {
  return {
    cliente: `${cliente}`, monto: (100 + Math.random() * 900).toFixed(2), fecha: iso(new Date()), forma_pago: "03",
    referencia: "Carga", moneda: "MXN", tipo_cambio: "1", anticipo: "on", notas: "", grupo: uuid(), accion,
    [`aplicar-${venta}`]: "",
  };
}

export default function () {
  const s = entrar();
  pagina("/pagos/", "bandeja");
  pausa();
  fragmento(`/pagos/?vencimiento=${cualquiera(["vencidos", "por_vencer", "1_30", "31_60", "61_90", "mas_90"])}`, "bandeja vencimiento");
  pausa();
  fragmento(`/pagos/?vendedor=yo&periodo=mes&mes=${cualquiera(M.meses)}`, "bandeja mes");
  pausa();
  fragmento(`/pagos/?${rango()}`, "bandeja rango");
  pausa();
  fragmento(`/pagos/?q=${encodeURIComponent(cualquiera(M.palabras))}&pagina=${1 + Math.floor(Math.random() * 5)}`, "bandeja busqueda");
  pausa();
  json(`/pagos/?vencimiento=vencidos&pagina=${1 + Math.floor(Math.random() * 5)}`, "bandeja json");
  pausa();
  const d = cualquiera(M.con_saldo);
  fragmento(`/pagos/?cliente=${d.cliente}`, "bandeja cliente");
  pausa();
  pagina(`/pagos/antiguedad/?corte=${iso(new Date(Date.now() - Math.floor(Math.random() * 60) * 864e5))}`, "antiguedad");
  pausa();
  if (Math.random() < 0.3) {
    pagina("/pagos/antiguedad/?direccion=pago", "antiguedad proveedores");
    pausa();
  }
  const c = cualquiera(M.clientes);
  pagina(`/pagos/cuenta/${c}/?periodo=mes&mes=${cualquiera(M.meses)}`, "cuenta mes");
  pausa();
  pagina(`/pagos/cuenta/${d.cliente}/?${rango()}`, "cuenta rango");
  pausa();
  pagina(`/contactos/${d.cliente}/?pestana=cuenta`, "contacto cuenta");
  pausa();
  const g = cualquiera(M.grupos);
  pagina(`/pagos/recibos/${g}/`, "recibo");
  pausa();
  pagina(`/ventas/${cualquiera(M.ventas)}/`, "venta cobros");
  pausa();
  if (Math.random() < 0.2) {
    pagina("/pagos/proveedores/", "proveedores");
    pausa();
  }
  if (Math.random() < 0.1) {
    pagina("/pagos/cobrar/", "cobrar elegir");
    pausa();
  }
  const formulario = `/pagos/cobrar/?cliente=${d.cliente}&venta=${d.venta}`;
  pagina(formulario, "cobrar");
  pausa();
  enviar(formulario, "/pagos/cobrar/previa/", cobro(d.cliente, d.venta, "previa"), "previa");
  pausa();
  if (Math.random() < P_ESCRITURA) {
    enviar(formulario, "/pagos/cobrar/", cobro(d.cliente, d.venta, "registrar"), "registrar cobro");
    pausa();
  }
  if (Math.random() < P_EXPORTE) {
    pagina("/pagos/exportar/?vencimiento=vencidos", "exportar bandeja");
    pagina("/pagos/antiguedad/exportar/", "exportar antiguedad");
    pagina(`/pagos/recibos/${g}/pdf/`, "recibo pdf");
    pagina(`/pagos/cuenta/${c}/pdf/?periodo=este_anio`, "cuenta pdf");
    pagina(`/pagos/cuenta/${c}/excel/?periodo=este_anio`, "cuenta excel");
    pausa();
  }
  if (JEFES.has(s.usuario) && Math.random() < 0.1) {
    pagina("/pagos/proveedores/nuevo/", "pago proveedor (form)");
    pausa();
  }
}
