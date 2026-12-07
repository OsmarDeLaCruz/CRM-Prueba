// Actividades: el día de una persona con su agenda. Abre «Mi agenda», la filtra por tipo y periodo, entra al detalle de
// una pendiente y de una cerrada, mira el panel de actividades de un contacto; una de cada 20 vueltas completa una
// tarea (a veces programando la siguiente) y una de cada 33 agenda una nueva sobre un contacto.
import { MUESTRAS, cualquiera, entrar, enviar, opciones, pagina, pausa, resumen } from "./comun.js";

const M = MUESTRAS.actividades;
export const options = opciones();
export const handleSummary = resumen("actividades");

const entero = (n) => Math.floor(Math.random() * n);
const pad = (n) => String(n).padStart(2, "0");
const fecha = (dias) => {
  const d = new Date(Date.now() + dias * 864e5);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

// Lo ya completado por este usuario virtual: completar dos veces la misma daría el aviso de «ya estaba cerrada».
const hechas = new Set();

export default function () {
  const s = entrar();
  const mias = M.mias[s.usuario] || { pendientes: [], cerradas: [] };
  pagina("/actividades/", "agenda");
  pausa();
  pagina(`/actividades/?tipo=${cualquiera(M.tipos)}`, "agenda tipo");
  pausa();
  pagina("/actividades/?periodo=este_mes", "agenda este mes");
  pausa();
  pagina(`/actividades/?periodo=mes&mes=${cualquiera(M.meses)}`, "agenda mes");
  pausa();
  const [anio, mes] = cualquiera(M.meses).split("-");
  pagina(`/actividades/?periodo=rango&desde=${anio}-${mes}-01&hasta=${anio}-${mes}-28`, "agenda rango");
  pausa();
  pagina(`/actividades/?responsable=${cualquiera(M.usuarios)}`, "agenda responsable");
  pausa();

  const pendientes = mias.pendientes.filter((pk) => !hechas.has(pk));
  if (pendientes.length) {
    pagina(`/actividades/${cualquiera(pendientes)}/`, "detalle");
    pausa();
  }
  if (mias.cerradas.length) {
    pagina(`/actividades/${cualquiera(mias.cerradas)}/`, "detalle cerrada");
    pausa();
  }
  pagina(`/contactos/${cualquiera(M.contactos)}/?pestana=actividades`, "panel del contacto");
  pausa();

  if (pendientes.length && Math.random() < 0.05) {
    const pk = cualquiera(pendientes);
    const datos = { resultado: "Listo, se habló con el cliente." };
    if (Math.random() < 0.3) {
      Object.assign(datos, {
        programar_siguiente: "on", sig_tipo: cualquiera(M.tipos), sig_titulo: "Dar seguimiento a la propuesta",
        sig_vence: fecha(3 + entero(20)),
      });
    }
    enviar(`/actividades/${pk}/completar/`, `/actividades/${pk}/completar/`, datos, "completar");
    hechas.add(pk);
    pausa();
  }
  if (Math.random() < 0.03) {
    const ref = `djangom_contactos.contacto:${cualquiera(M.contactos)}`;
    const ruta = `/actividades/nueva/?objeto=${encodeURIComponent(ref)}`;
    enviar(ruta, ruta, {
      objeto: ref, titulo: `Carga ${entero(1e9)}`, tipo: cualquiera(M.tipos), vence: fecha(2 + entero(30)), hora: "", notas: "",
    }, "alta");
    pausa();
  }
}
