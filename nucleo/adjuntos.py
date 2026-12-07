"""Quién llega a los archivos de un registro: el módulo del dueño y sus filas mandan, por cualquier ruta.

djangom.adjuntos pide su módulo «adjuntos», que casi todos los internos tienen, y `permisos.obtener` del dueño, que solo
mira alcances por fila: Taller descargaba los documentos de un cliente con la URL. Un alcance sobre Contacto no sirve:
afectaría a toda consulta por `permisos.visibles`, no solo a sus archivos. Por eso se resguardan las rutas
(nucleo.urls_adjuntos) y /media/ (nucleo.media) con estas reglas.

Módulo sin permiso responde 403 y fila ajena 404, igual que las pantallas de cada módulo. «ver» basta para abrir y
descargar; subir, reemplazar y archivar piden «editar» del dueño, como las vistas propias (`levantamientos.editar`,
`equipos.editar`). Un modelo sin regla no da acceso a nadie más que al administrador.
"""

from functools import wraps

from django.http import Http404
from django.views.decorators.http import require_POST, require_safe
from djangom import permisos
from djangom.adjuntos import vistas as vistas_adjuntos
from djangom.adjuntos.servicios import modelo_permitido
from djangom.compras.models import FacturaProveedor
from djangom.contactos.models import Contacto

from abasto.models import SolicitudCompra
from comercial.vistas_cotizaciones import visibles as cotizaciones_visibles
from comercial.vistas_levantamientos import visibles as levantamientos_visibles
from nucleo.alcance import ots_visibles, remisiones_visibles, solicitudes_visibles, ve_costos_de_compra
from nucleo.empresa import de_mis_empresas
from operacion.models import Equipo, OrdenTrabajo, Remision

# DJANGOM["ADJUNTOS_MODELOS"] -> módulos de nucleo.roles; basta uno. Los del contacto dependen de la fila: modulos_de.
MODULOS = {
    "djangom_contactos.contacto": ("clientes", "proveedores"),
    "djangom_embudo.oportunidad": ("crm",),
    "djangom_catalogo.producto": ("productos",),
    "comercial.levantamiento": ("levantamientos",),
    "comercial.cotizacion": ("cotizaciones",),
    "operacion.ordentrabajo": ("ordenes_trabajo",),
    "operacion.equipo": ("equipos",),
    "operacion.remision": ("remisiones",),
    "abasto.solicitudcompra": ("ordenes_compra",),
    "djangom_compras.facturaproveedor": ("ordenes_compra",),
}

# El «solo lo propio» de estos vive en sus vistas, no en `permisos.registrar_alcance`.
_FILAS = {
    "comercial.cotizacion": cotizaciones_visibles,
    "comercial.levantamiento": levantamientos_visibles,
    "operacion.remision": lambda usuario: remisiones_visibles(usuario, Remision.objects.all()),
    # Lo de otra empresa no se abre ni por la URL del archivo.
    "operacion.ordentrabajo": lambda usuario: ots_visibles(
        usuario, de_mis_empresas(permisos.visibles(usuario, OrdenTrabajo.objects.all()), usuario)),
    "operacion.equipo": lambda usuario: de_mis_empresas(permisos.visibles(usuario, Equipo.objects.all()), usuario),
    "abasto.solicitudcompra": lambda usuario: solicitudes_visibles(
        usuario, de_mis_empresas(permisos.visibles(usuario, SolicitudCompra.objects.all()), usuario)),
    # La factura del proveedor es costo de compra: quien vende no la ve, ni la de otra empresa.
    "djangom_compras.facturaproveedor": lambda usuario: (
        de_mis_empresas(FacturaProveedor.objects.all(), usuario, "coebsa__razon_social")
        if ve_costos_de_compra(usuario) else FacturaProveedor.objects.none()),
}


def modulos_de(dueno) -> tuple[str, ...]:
    if isinstance(dueno, Contacto):
        return tuple(m for m, es in (("clientes", dueno.es_cliente), ("proveedores", dueno.es_proveedor)) if es)
    return MODULOS.get(dueno._meta.label_lower, ())


def _llega_al_modulo(usuario, dueno, nivel: str) -> bool:
    return permisos.es_admin(usuario) or any(permisos.puede(usuario, m, nivel) for m in modulos_de(dueno))


def _ve_la_fila(usuario, dueno) -> bool:
    filas = _FILAS.get(dueno._meta.label_lower)
    consulta = filas(usuario) if filas else permisos.visibles(usuario, type(dueno)._default_manager.all())
    return consulta.filter(pk=dueno.pk).exists()


def puede_ver_archivo(usuario, adjunto) -> bool:
    """La regla de las vistas para quien llega al archivo por /media/."""
    if not permisos.puede(usuario, "adjuntos.ver") or modelo_permitido(adjunto.content_type) is None:
        return False
    dueno = adjunto.objeto
    return dueno is not None and _llega_al_modulo(usuario, dueno, "ver") and _ve_la_fila(usuario, dueno)


def _sin_acceso(request, dueno, nivel: str):
    """La respuesta de negativa, o None si puede pasar."""
    if not _llega_al_modulo(request.user, dueno, nivel):
        return permisos.sin_permiso(request, modulo=next(iter(modulos_de(dueno)), None))
    if not _ve_la_fila(request.user, dueno):
        raise Http404("Registro no encontrado")
    return None


def _metodo(nivel: str):
    """El método se revisa antes de buscar al dueño: un GET a una ruta de escritura sigue siendo 405, no 404."""
    return require_safe if nivel == "ver" else require_POST


def _modulo_adjuntos(nivel: str):
    """Sin el módulo «adjuntos», 403 antes de buscar al dueño: desde djangoM 0.10 `_dueno` y `_adjunto` responden 404 a
    quien no llega al módulo dueño, y aquí un módulo sin permiso es 403, como en las pantallas."""
    return vistas_adjuntos.con_permiso(nivel)


def por_registro(vista, nivel: str):
    """Para las rutas `de/<ct>/<oid>/`. El dueño lo resuelve djangoM: mismos modelos permitidos y mismos 404."""

    @_metodo(nivel)
    @_modulo_adjuntos(nivel)
    @wraps(vista)
    def envoltura(request, ct: int, oid: str):
        dueno = vistas_adjuntos._dueno(request, ct, oid)
        return _sin_acceso(request, dueno, nivel) or vista(request, ct, oid)

    return envoltura


def por_archivo(vista, nivel: str):
    """Para las rutas `<pk>/`."""

    @_metodo(nivel)
    @_modulo_adjuntos(nivel)
    @wraps(vista)
    def envoltura(request, pk: int):
        dueno = vistas_adjuntos._adjunto(request, pk).objeto
        return _sin_acceso(request, dueno, nivel) or vista(request, pk)

    return envoltura
