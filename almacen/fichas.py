"""Ficha de registro (djangom.ui.registro) del conteo de inventario. `etapas_de_conteo` es pura: se prueba sin base."""

from djangom.formato import fecha_corta
from djangom.inventario.models import EstadoConteo
from djangom.ui.registro import Cabecera, Clave, Etapa, eventos_de_historial

from operacion.fichas import con_perdida, etapas, icono, nombre

ETAPAS_CONTEO = ["Contando", "Cerrado"]
TONOS = {EstadoConteo.ABIERTO: "aviso", EstadoConteo.APLICADO: "bien", EstadoConteo.CANCELADO: "neutro"}


def etapas_de_conteo(estado: str) -> list[Etapa]:
    """Contando → Cerrado (aplica los ajustes). Cancelado, perdida: las existencias no cambiaron."""
    if estado == EstadoConteo.CANCELADO:
        return con_perdida(ETAPAS_CONTEO, 0, "Cancelado")
    return etapas(ETAPAS_CONTEO, 0 if estado == EstadoConteo.ABIERTO else 2)


def siguiente_conteo(*, abierto: bool, puede_editar: bool, contadas: int, partidas: int) -> str:
    """Mientras falten claves, registrar es lo que sigue; con todo contado, cerrar."""
    if not (abierto and puede_editar):
        return ""
    return "cerrar" if partidas and contadas >= partidas else "registrar"


def ficha_conteo(conteo, *, registros) -> dict:
    estado = "Cerrado" if conteo.estado == EstadoConteo.APLICADO else conteo.get_estado_display()
    claves = [
        Clave("Almacén", str(conteo.almacen)),
        Clave("Claves contadas", f"{conteo.n_contadas} de {conteo.n_partidas}",
              tono="bien" if conteo.n_partidas and conteo.n_contadas >= conteo.n_partidas else None,
              nota="Todas" if conteo.n_partidas and conteo.n_contadas >= conteo.n_partidas else None),
        Clave("Con diferencia", str(conteo.n_diferencias), nota="Generan ajuste al cerrar" if conteo.abierto
              and conteo.n_diferencias else None, tono="aviso" if conteo.n_diferencias else None),
        Clave("Abierto", fecha_corta(conteo.creado), nota=nombre(conteo.creado_por) or None),
    ]  # fmt: skip
    if conteo.cerrado:
        claves.append(Clave("Cerrado", fecha_corta(conteo.cerrado), nota=nombre(conteo.cerrado_por) or None))
    cab = Cabecera(
        titulo=conteo.folio, subtitulo=conteo.notas or "Sin nombre", estado=estado, estado_tono=TONOS[conteo.estado],
        icono=icono("sheet"), claves=claves, etapas=etapas_de_conteo(conteo.estado), nivel=1,
    )  # fmt: skip
    return {"cab": cab, "eventos": eventos_de_historial(registros)}
