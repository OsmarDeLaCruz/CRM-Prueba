// Inventario: el día del almacenista. Revisa existencias (por almacén, categoría y estado, buscando y paginando),
// abre el kardex de productos (todo, por almacén, de un mes y de un rango), el detalle de movimientos, almacenes y el
// conteo abierto, y abre los formularios de movimiento. Una de cada 20 vueltas registra un ajuste o un traspaso y una
// de cada 100 exporta existencias y kardex.
import { MUESTRAS, cualquiera, entrar, enviar, fragmento, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.inventario;
// P_ESCRITURA y P_EXPORTE suben la proporción en la prueba de humo, para que toque los POST y los exportes.
const P_ESCRITURA = Number(__ENV.P_ESCRITURA || 0.05);
const P_EXPORTE = Number(__ENV.P_EXPORTE || 0.01);
export const options = opciones();
export const handleSummary = resumen("inventario");

const iso = (d) => d.toISOString().slice(0, 10);
function mes() {
  const d = new Date(Date.now() - Math.floor(Math.random() * 1000) * 864e5);
  return d.toISOString().slice(0, 7);
}

export default function () {
  entrar();
  pagina("/inventario/", "existencias");
  pausa();
  fragmento(`/inventario/?almacen=${cualquiera(M.almacenes)}&estado=${cualquiera(["", "con_existencia", "apartados", "bajo_minimo"])}`, "existencias filtro");
  pausa();
  fragmento(`/inventario/?categoria=${cualquiera(M.categorias)}&pagina=${1 + Math.floor(Math.random() * 10)}`, "existencias categoria");
  pausa();
  fragmento(`/inventario/?q=${encodeURIComponent(cualquiera(M.palabras))}`, "existencias busqueda");
  pausa();
  const pk = cualquiera(M.productos);
  pagina(`/inventario/producto/${pk}/`, "kardex");
  pausa();
  pagina(`/inventario/producto/${pk}/?almacen=${cualquiera(M.almacenes)}&periodo=mes&mes=${mes()}`, "kardex mes");
  pausa();
  const fin = new Date(Date.now() - Math.floor(Math.random() * 400) * 864e5);
  pagina(`/inventario/producto/${cualquiera(M.productos)}/?periodo=rango&desde=${iso(new Date(fin - 180 * 864e5))}&hasta=${iso(fin)}`, "kardex rango");
  pausa();
  pagina(`/inventario/movimientos/${cualquiera(M.movimientos)}/`, "movimiento");
  pausa();
  if (Math.random() < 0.2) {
    pagina("/inventario/almacenes/", "almacenes");
    pausa();
    pagina("/inventario/conteos/", "conteos");
    pausa();
    pagina(`/inventario/conteos/${cualquiera(M.conteos)}/`, "conteo");
    pausa();
  }
  if (Math.random() < 0.3) {
    pagina(`/inventario/movimientos/nuevo/${cualquiera(["entrada", "salida", "traspaso", "ajuste"])}/`, "movimiento nuevo");
    pausa();
  }
  if (Math.random() < P_ESCRITURA) {
    const codigo = cualquiera(M.codigos);
    if (Math.random() < 0.7) {
      enviar("/inventario/movimientos/nuevo/ajuste/", "/inventario/movimientos/nuevo/ajuste/", {
        producto: codigo, almacen: `${M.almacenes[0]}`, cantidad: `${1 + Math.floor(Math.random() * 5)}`, costo: "",
        motivo: "Carga: conteo cíclico",
      }, "ajuste");
    } else {
      enviar("/inventario/movimientos/nuevo/entrada/", "/inventario/movimientos/nuevo/entrada/", {
        producto: codigo, almacen: `${cualquiera(M.almacenes)}`, cantidad: "10", costo: "25.50", motivo: "Carga: compra",
      }, "entrada");
    }
    pausa();
  }
  if (Math.random() < P_EXPORTE) {
    pagina(`/inventario/?exportar=xlsx&almacen=${cualquiera(M.almacenes)}`, "exportar existencias");
    pagina(`/inventario/producto/${pk}/?exportar=xlsx`, "exportar kardex");
    pausa();
  }
}
