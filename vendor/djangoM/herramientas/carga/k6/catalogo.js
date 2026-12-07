// Catálogo: lo que hace quien cotiza o administra precios en un día. Abre el listado, filtra por categoría y tipo,
// pagina, busca, usa el autocompletar de partidas (con lista y cantidad), abre fichas, revisa categorías y listas de
// precios (con su búsqueda y páginas); una de cada 20 vueltas cambia un precio y una de cada 100 exporta el Excel.
// El ajuste masivo pide «administrar»: solo lo abren los jefes.
import { MUESTRAS, cualquiera, entrar, enviar, json, opciones, pagina, pausa, resumen } from "./comun.js";
import { sleep } from "k6";

const M = MUESTRAS.catalogo;
const JEFES = new Set(M.jefes);
// P_ESCRITURA y P_EXPORTE suben la proporción en la prueba de humo, para que toque los POST y los exportes.
const P_ESCRITURA = Number(__ENV.P_ESCRITURA || 0.05);
const P_EXPORTE = Number(__ENV.P_EXPORTE || 0.01);
export const options = opciones();
export const handleSummary = resumen("catalogo");

export default function () {
  const s = entrar();
  pagina("/catalogo/", "listado");
  pausa();
  pagina(`/catalogo/?pagina=${1 + Math.floor(Math.random() * 40)}`, "listado pagina");
  pausa();
  pagina(`/catalogo/?categoria=${cualquiera(M.categorias)}&tipo=${cualquiera(["producto", "servicio", ""])}`, "listado filtro");
  pausa();
  pagina(`/catalogo/?q=${encodeURIComponent(cualquiera(M.palabras))}&estado=${cualquiera(["activos", "todos"])}`, "listado busqueda");
  pausa();
  // Autocompletar de la captura: una petición por tecla, con la lista y la cantidad de la venta.
  const lista = Math.random() < 0.5 ? cualquiera(M.listas) : "";
  for (const p of cualquiera([M.prefijos.slice(0, 4), M.prefijos.slice(4, 6), M.prefijos.slice(6, 10)])) {
    json(`/catalogo/buscar/?q=${encodeURIComponent(p)}&lista=${lista}&cantidad=${cualquiera([1, 10, 100])}`, "buscar");
    sleep(0.25);
  }
  json(`/catalogo/buscar/?q=${cualquiera(M.codigos)}`, "buscar codigo");
  pausa();
  const pk = cualquiera(M.pks);
  pagina(`/catalogo/${pk}/`, "detalle");
  pausa();
  if (Math.random() < 0.3) {
    pagina("/catalogo/categorias/", "categorias");
    pausa();
  }
  pagina("/catalogo/listas/", "listas");
  pausa();
  const l = cualquiera(M.listas);
  pagina(`/catalogo/listas/${l}/`, "lista");
  pausa();
  pagina(`/catalogo/listas/${l}/?q=${cualquiera(M.lista_palabras)}`, "lista busqueda");
  pausa();
  pagina(`/catalogo/listas/${l}/?pagina=${1 + Math.floor(Math.random() * 10)}`, "lista pagina");
  pausa();
  if (JEFES.has(s.usuario) && Math.random() < 0.2) {
    pagina("/catalogo/ajuste/", "ajuste");
    pausa();
  }
  if (Math.random() < P_ESCRITURA) {
    const precio = (50 + Math.random() * 5000).toFixed(2);
    enviar(`/catalogo/${pk}/`, `/catalogo/${pk}/precio/`, { precio, nota: "Carga: cambio de proveedor" }, "cambiar precio");
    pausa();
  }
  if (Math.random() < P_EXPORTE) {
    pagina(`/catalogo/?exportar=xlsx&categoria=${cualquiera(M.categorias)}`, "exportar");
    pausa();
  }
}
