// Contactos: lo que hace una vendedora en un día. Abre el listado, filtra, busca escribiendo (autocompletar por
// tecla), abre una ficha y sus pestañas; una de cada 20 vueltas da de alta un contacto.
import { BASE, MUESTRAS, cualquiera, entrar, enviar, fragmento, json, opciones, pagina, pausa, resumen } from "./comun.js";
import { sleep } from "k6";

const M = MUESTRAS.contactos;
export const options = opciones();
export const handleSummary = resumen("contactos");

export default function () {
  entrar();
  pagina("/contactos/", "listado");
  pausa();
  fragmento(`/contactos/?pagina=${1 + Math.floor(Math.random() * 20)}`, "listado pagina");
  pausa();
  fragmento("/contactos/?tipo=empresa&rol=cliente", "listado filtro");
  pausa();
  fragmento(`/contactos/?q=${encodeURIComponent(cualquiera(M.palabras))}`, "listado busqueda");
  pausa();
  // Autocompletar: una petición por tecla, a 250 ms, como lo dispara autocompletar.js.
  for (const p of cualquiera([M.prefijos.slice(0, 4), M.prefijos.slice(4, 7), M.prefijos.slice(7)])) {
    json(`/contactos/buscar/?q=${p}`, "autocompletar");
    sleep(0.25);
  }
  pausa();
  const pk = cualquiera(M.pks);
  pagina(`/contactos/${pk}/`, "detalle");
  pausa();
  fragmento(`/contactos/${pk}/?pestana=historial`, "detalle historial");
  pausa();
  if (Math.random() < 0.05) {
    const n = Math.floor(Math.random() * 1e9);
    enviar("/contactos/nuevo/", "/contactos/nuevo/", {
      tipo: "persona", nombre: `Carga ${n} Pérez`, es_cliente: "on", telefono: `33${n}`.slice(0, 10), es_otro: "1",
    }, "alta");
    pausa();
  }
}
