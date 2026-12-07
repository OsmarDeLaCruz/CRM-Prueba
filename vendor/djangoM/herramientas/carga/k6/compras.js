// Compras: el día de quien compra. Revisa el listado de órdenes (por estado, por proveedor, «mis compras», por mes y
// por rango, búsqueda, páginas y fragmento htmx), abre una orden y la pestaña «Compras» del proveedor, la pantalla de
// recepción de una orden por recibir, las facturas de proveedor (pendientes, vencidas, pagadas, por periodo) con su
// detalle, la captura con el buscador de productos. Una de cada 20 vueltas recibe mercancía de una orden y una de cada
// 100 exporta órdenes y facturas y saca el PDF de la orden.
import { MUESTRAS, cualquiera, entrar, enviar, fragmento, json, opciones, pagina, pausa, resumen } from "./comun.js";
import { sleep } from "k6";

const M = MUESTRAS.compras;
// P_ESCRITURA y P_EXPORTE suben la proporción en la prueba de humo, para que toque los POST y los exportes.
const P_ESCRITURA = Number(__ENV.P_ESCRITURA || 0.05);
const P_EXPORTE = Number(__ENV.P_EXPORTE || 0.01);
export const options = opciones();
export const handleSummary = resumen("compras");

const iso = (d) => d.toISOString().slice(0, 10);
function rango() {
  const fin = new Date(Date.now() - Math.floor(Math.random() * 700) * 864e5);
  return `periodo=rango&desde=${iso(new Date(fin - 60 * 864e5))}&hasta=${iso(fin)}`;
}

export default function () {
  entrar();
  pagina("/compras/", "listado");
  pausa();
  fragmento(`/compras/?estado=${cualquiera(["abiertas", "por_recibir", "recibida", "cancelada", "borrador"])}`, "listado estado");
  pausa();
  fragmento(`/compras/?comprador=yo&periodo=mes&mes=${cualquiera(M.meses)}`, "listado mes");
  pausa();
  fragmento(`/compras/?${rango()}`, "listado rango");
  pausa();
  fragmento(`/compras/?q=${encodeURIComponent(cualquiera(M.palabras.concat(M.folios)))}&pagina=${1 + Math.floor(Math.random() * 5)}`, "listado busqueda");
  pausa();
  const prov = cualquiera(M.proveedores);
  fragmento(`/compras/?proveedor=${prov}`, "listado proveedor");
  pausa();
  pagina(`/contactos/${prov}/?pestana=compras`, "contacto compras");
  pausa();
  pagina(`/compras/${cualquiera(M.pks)}/`, "detalle");
  pausa();
  pagina("/compras/facturas/", "facturas");
  pausa();
  fragmento(`/compras/facturas/?estado=${cualquiera(["vencidas", "pagada", "pagada_parcial", "todas"])}&periodo=mes&mes=${cualquiera(M.meses)}`, "facturas filtro");
  pausa();
  fragmento(`/compras/facturas/?proveedor=${prov}&estado=todas&${rango()}`, "facturas proveedor");
  pausa();
  pagina(`/compras/facturas/${cualquiera(M.facturas)}/`, "factura");
  pausa();
  const orden = M.por_recibir.length ? cualquiera(M.por_recibir) : null;
  if (orden) {
    pagina(`/compras/${orden.pk}/recibir/`, "recibir (pantalla)");
    pausa();
  }
  if (Math.random() < 0.2) {
    pagina("/compras/nueva/", "nueva");
    for (const p of cualquiera([M.prefijos.slice(0, 3), M.prefijos.slice(3, 6)])) {
      json(`/compras/productos/?q=${p}`, "buscar producto");
      sleep(0.25);
    }
    pausa();
  }
  if (M.borradores.length && Math.random() < 0.2) {
    pagina(`/compras/${cualquiera(M.borradores)}/editar/`, "editar");
    pausa();
  }
  if (orden && Math.random() < P_ESCRITURA) {
    enviar(`/compras/${orden.pk}/recibir/`, `/compras/${orden.pk}/recibir/`, {
      fecha: iso(new Date()), notas: "Carga", almacen: `${M.almacen}`, [`cantidad_${cualquiera(orden.partidas)}`]: "1",
    }, "recibir");
    pausa();
  }
  if (Math.random() < P_EXPORTE) {
    pagina(`/compras/exportar/?periodo=mes&mes=${cualquiera(M.meses)}`, "exportar");
    pagina("/compras/facturas/exportar/?estado=todas", "exportar facturas");
    pagina(`/compras/${cualquiera(M.pks)}/pdf/`, "pdf");
    pausa();
  }
}
