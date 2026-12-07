"""Fuentes de la paleta (⌘K) por tipo de registro. Las registra NucleoConfig.ready().

Cada fuente tiene `permiso=` (sin el módulo no aparece) y filtra con el mismo alcance que la lista de su pantalla:
la empresa activa (`filtrar_por_empresa`), «solo lo propio» de Ventas en cotizaciones (`vistas_cotizaciones.visibles`)
y en CRM (`crm.base`, con el alcance de `permisos.visibles`). Nunca filtra menos que la lista. La página /buscar/
también sale de aquí (`grupos`). Los modelos se importan dentro de cada función: nucleo es la raíz de las dependencias.
"""

from django.urls import reverse
from djangom import paleta
from djangom.texto import buscar

from .empresa import filtrar_por_empresa

# Lista de cada fuente, para «Ver todos» en /buscar/ (con ?q=).
LISTAS = {
    "clientes": "catalogos:clientes", "proveedores": "catalogos:proveedores", "productos": "catalogos:productos",
    "cotizaciones": "comercial:cotizaciones", "oportunidades": "comercial:crm",
    "ordenes_trabajo": "operacion:ordenes_trabajo", "remisiones": "operacion:remisiones",
    "equipos": "operacion:equipos", "ordenes_compra": "compras:ordenes",
}  # fmt: skip


def _url(nombre: str, pk) -> str:
    return reverse(nombre, args=[pk])


def _corte(qs):
    return qs[: paleta.limite()]


def clientes(request, q):
    from djangom.contactos.models import Contacto

    qs = buscar(Contacto.objects.filter(es_cliente=True), q, ["nombre", "nombre_comercial", "razon_social", "rfc"])
    for c in _corte(qs.order_by("-activo", "nombre")):
        yield paleta.Resultado(c.nombre, _url("catalogos:cliente_detalle", c.pk),
                               detalle=" · ".join(filter(None, [c.rfc, "" if c.activo else "Inactivo"])))  # fmt: skip


def proveedores(request, q):
    from djangom.contactos.models import Contacto

    qs = buscar(Contacto.objects.filter(es_proveedor=True), q, ["nombre", "nombre_comercial", "razon_social", "rfc"])
    for c in _corte(qs.order_by("-activo", "nombre")):
        yield paleta.Resultado(c.nombre, _url("catalogos:proveedor_detalle", c.pk),
                               detalle=" · ".join(filter(None, [c.rfc, "" if c.activo else "Inactivo"])))  # fmt: skip


def productos(request, q):
    from djangom.catalogo.models import Producto

    for p in _corte(buscar(Producto.objects.all(), q, ["codigo", "nombre"]).order_by("codigo")):
        yield paleta.Resultado(p.codigo, _url("catalogos:producto_detalle", p.pk), detalle=p.nombre)


def cotizaciones(request, q):
    from comercial.vistas_cotizaciones import visibles

    qs = buscar(filtrar_por_empresa(visibles(request.user), request), q,
                ["folio", "venta__cliente__nombre", "venta__cliente__nombre_comercial"])  # fmt: skip
    for c in _corte(qs.order_by("-pk")):
        yield paleta.Resultado(c.folio, _url("comercial:cotizacion_detalle", c.pk),
                               detalle=f"{c.venta.cliente.nombre} · {c.get_estado_display()}")  # fmt: skip


def oportunidades(request, q):
    from comercial import crm

    qs = buscar(crm.base(request), q, ["titulo", "contacto__nombre", "contacto__nombre_comercial"])
    for o in _corte(qs.order_by("-pk")):
        yield paleta.Resultado(o.titulo, _url("comercial:oportunidad_detalle", o.pk),
                               detalle=f"{o.contacto.nombre} · {o.etapa.nombre}")  # fmt: skip


def ordenes_trabajo(request, q):
    from nucleo.alcance import ots_visibles
    from operacion.models import OrdenTrabajo

    qs = buscar(ots_visibles(request.user, filtrar_por_empresa(OrdenTrabajo.objects.select_related("cliente"), request)), q,
                ["folio", "cliente__nombre", "oc_cliente"])  # fmt: skip
    for o in _corte(qs.order_by("-pk")):
        yield paleta.Resultado(o.folio, _url("operacion:ot_detalle", o.pk),
                               detalle=f"{o.cliente.nombre} · {o.get_estado_display()}")  # fmt: skip


def remisiones(request, q):
    from nucleo.alcance import remisiones_visibles
    from operacion.models import Remision

    qs = buscar(filtrar_por_empresa(remisiones_visibles(request.user, Remision.objects.select_related("cliente")), request), q,
                ["folio", "cliente__nombre", "oc_cliente"])  # fmt: skip
    for r in _corte(qs.order_by("-pk")):
        yield paleta.Resultado(r.folio, _url("operacion:remision_detalle", r.pk),
                               detalle=f"{r.cliente.nombre} · {r.get_tipo_display()}")  # fmt: skip


def equipos(request, q):
    from operacion.models import Equipo

    qs = buscar(filtrar_por_empresa(Equipo.objects.select_related("cliente"), request), q,
                ["folio", "series__bomba", "series__motor", "marca", "modelo", "cliente__nombre"])  # fmt: skip
    for e in _corte(qs.order_by("-pk")):
        equipo = " ".join(filter(None, [e.marca, e.modelo]))
        yield paleta.Resultado(e.folio, _url("operacion:equipo_detalle", e.pk),
                               detalle=" · ".join(filter(None, [e.cliente.nombre if e.cliente else "", equipo])))  # fmt: skip


def ordenes_compra(request, q):
    from djangom.compras.models import OrdenCompra

    from nucleo.alcance import ordenes_visibles

    # El mismo universo que la lista de Compras (abasto.vistas_ordenes._base): solo las órdenes de COEBSA.
    qs = ordenes_visibles(request.user, OrdenCompra.objects.filter(coebsa__isnull=False)).select_related("proveedor")
    qs = buscar(filtrar_por_empresa(qs, request, "coebsa__razon_social"), q, ["folio", "proveedor__nombre"])
    for o in _corte(qs.order_by("-pk")):
        yield paleta.Resultado(o.folio, _url("compras:orden_detalle", o.pk), detalle=o.proveedor.nombre)


def _historicos(request, q, pestana, visibles, campos, detalle):
    from urllib.parse import urlencode

    qs = visibles(request)
    if qs is None:
        return
    for h in _corte(buscar(qs, q, campos).order_by("-fecha", "-pk")):
        url = reverse("catalogos:historicos") + "?" + urlencode({"pestana": pestana, "q": h.folio})
        yield paleta.Resultado(h.folio, url, detalle=detalle(h))


def cotizaciones_historicas(request, q):
    from catalogos.vistas_historicos import cotizaciones_visibles

    yield from _historicos(request, q, "cotizaciones", cotizaciones_visibles, ["folio", "cliente_texto", "cliente__nombre"],
                           lambda c: f"{c.cliente.nombre if c.cliente else c.cliente_texto} · Histórica")  # fmt: skip


def ot_historicas(request, q):
    from catalogos.vistas_historicos import ordenes_visibles

    yield from _historicos(request, q, "ot", ordenes_visibles, ["folio", "cliente_texto", "cliente__nombre", "bomba"],
                           lambda o: f"{o.cliente.nombre if o.cliente else o.cliente_texto or 'Sin cliente'} · Histórica")  # fmt: skip


# (clave, título, función, ícono, módulo): el ícono es el de su entrada en el menú.
FUENTES = (
    ("clientes", "Clientes", clientes, "building", "clientes"),
    ("cotizaciones", "Cotizaciones", cotizaciones, "documento", "cotizaciones"),
    ("oportunidades", "Oportunidades", oportunidades, "embudo", "crm"),
    ("ordenes_trabajo", "Órdenes de trabajo", ordenes_trabajo, "list", "ordenes_trabajo"),
    ("remisiones", "Remisiones", remisiones, "file", "remisiones"),
    ("equipos", "Equipos", equipos, "target", "equipos"),
    ("productos", "Productos", productos, "gift", "productos"),
    ("ordenes_compra", "Órdenes de compra", ordenes_compra, "table", "ordenes_compra"),
    ("proveedores", "Proveedores", proveedores, "usuarios", "proveedores"),
    ("cotizaciones_historicas", "Cotizaciones históricas", cotizaciones_historicas, "documento", "cotizaciones"),
    ("ot_historicas", "OT históricas", ot_historicas, "list", "ordenes_trabajo"),
)


def registrar() -> None:
    for orden, (clave, titulo, funcion, icono, modulo) in enumerate(FUENTES):
        paleta.registrar_fuente(clave, titulo, funcion, icono=icono, orden=10 * (orden + 1), permiso=f"{modulo}.ver")
