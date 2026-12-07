"""Bloque 9: usuarios. Liga lo que quedó sin cuenta (vendedor, quien creó, quien firmó…) con las cuentas que ya existen.

Las cuentas de ahora son las del VPS (`importar_cuentas`), no las de Supabase: cada perfil de entonces se busca por su
correo. Mientras una cuenta no exista, el nombre del vendedor sigue en `extra` del registro; este bloque se puede repetir
cada vez que se agreguen cuentas y liga lo que todavía esté vacío (nunca pisa una cuenta ya puesta).

Con `--cuentas-de-supabase`, los perfiles que no tienen cuenta se crean como cuentas inactivas y sin contraseña usable
(solo para que la historia lleve su nombre y su empresa; no pueden entrar hasta que alguien las active y les dé clave).
"""

from collections import defaultdict

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Q
from djangom.actividades.models import Actividad
from djangom.adjuntos.models import Adjunto
from djangom.auditoria.models import Registro
from djangom.compras.models import OrdenCompra, Recepcion
from djangom.embudo.models import Oportunidad
from djangom.inventario.models import Conteo

from abasto.models import FichaOrdenCompra, SolicitudCompra
from almacen.models import Apartado
from catalogos.models import OrdenTrabajoHistorica
from comercial.models import Cotizacion, Levantamiento, PaqueteComponentes
from finanzas.models import CostoVenta, EsquemaComision
from nucleo import roles
from nucleo.models import FichaUsuario, RazonSocial
from operacion.models import Equipo, MaterialOT, OrdenTrabajo, Remision, ServicioEquipo

from . import bloque2
from .base import Contexto, texto

# (tabla de origen, modelo con el que se ligó, atributo para llegar al objeto que lleva el campo, {campo: columna})
ESPECIFICACIONES = (
    ("componente_sets", PaqueteComponentes, None, {"creado_por": "created_by"}),
    ("levantamientos", Levantamiento, None, {"vendedor": "vendedor_id", "creado_por": "created_by", "seleccionado_por": "seleccionado_por"}),
    ("cotizaciones", Cotizacion, "venta", {"vendedor": "vendedor_id", "creado_por": "created_by"}),
    ("oportunidades", Oportunidad, None, {"responsable": "vendedor_id"}),
    ("seguimientos", Actividad, None, {"responsable": "usuario_id", "cerrada_por": "usuario_id", "creada_por": "usuario_id"}),
    ("ordenes_trabajo", OrdenTrabajo, None, {"vendedor": "vendedor_id", "asignado_a": "asignado_a", "cerrada_por": "cerrada_por",
                                           "cancelada_por": "cancelada_por", "creado_por": "created_by"}),
    ("ot_materiales", MaterialOT, None, {"solicitado_almacen_por": "solicitado_almacen_por", "creado_por": "created_by"}),
    ("remisiones", Remision, None, {"vendedor": "vendedor_id", "salida_confirmada_por": "salida_confirmada_por", "creado_por": "created_by"}),
    ("equipos", Equipo, None, {"creado_por": "created_by"}),
    ("equipo_servicios", ServicioEquipo, None, {"creado_por": "created_by"}),
    ("ordenes_trabajo_historicas", OrdenTrabajoHistorica, None, {"vendedor": "vendedor_id"}),
    ("solicitudes_compra", SolicitudCompra, None, {"solicitante": "solicitante_id", "atendida_por": "atendida_por"}),
    ("ordenes_compra", OrdenCompra, None, {"creado_por": "created_by"}),
    ("ordenes_compra", OrdenCompra, "coebsa", {"primera_firma": "autorizada_por"}),
    ("recepciones", Recepcion, None, {"creado_por": "usuario_id"}),
    ("costos_venta", CostoVenta, None, {"vendedor": "vendedor_id", "revisado_por": "revisado_por"}),
    ("esquemas_comision", EsquemaComision, None, {"vendedor": "aplica_a_vendedor_id"}),
    ("apartados", Apartado, None, {"creado_por": "created_by"}),
    ("tomas_inventario", Conteo, None, {"creado_por": "created_by", "cerrado_por": "cerrada_por"}),
    ("historial_costos", Registro, None, {"usuario": "usuario_id"}),
    ("ot_bitacora", Registro, None, {"usuario": "usuario_id"}),
    ("producto_historial_claves", Registro, None, {"usuario": "usuario_id"}),
    ("bitacora", Registro, None, {"usuario": "usuario_id"}),
    ("cliente_documentos", Adjunto, None, {"subido_por": "created_by"}),
)  # fmt: skip


def importar(ctx: Contexto) -> None:
    if ctx.opciones.get("cuentas_de_supabase"):
        perfiles(ctx)
    bloque2.responsables(ctx)
    enlazar(ctx)
    sin_cuenta(ctx)


def perfiles(ctx: Contexto) -> None:
    User = get_user_model()
    for perfil in ctx.origen.filas("profiles"):
        correo = texto(perfil.get("email")).lower()
        if not correo or User.objects.filter(Q(email__iexact=correo) | Q(username__iexact=correo[:150])).exists():
            continue
        with transaction.atomic():
            usuario = User(username=correo[:150], email=correo, first_name=texto(perfil.get("nombre_completo"), 150), is_active=False)
            usuario.set_unusable_password()
            usuario.save()
            grupo = Group.objects.filter(name=roles.NOMBRES.get(perfil.get("rol"), "")).first()
            if grupo is not None:
                usuario.groups.add(grupo)
            ficha = FichaUsuario.objects.create(usuario=usuario, telefono=texto(perfil.get("telefono"), 40))
            for ue in ctx.origen.filas("usuario_empresa"):
                razon = ctx.objeto("razones_sociales", ue["razon_social_id"], RazonSocial) if ue["usuario_id"] == perfil["id"] else None
                if razon is not None:
                    ficha.razones.add(razon)
        ctx.informe.creados["cuentas inactivas de Supabase"] += 1
        ctx.informe.aviso(f"Cuenta inactiva sin contraseña: {correo} ({perfil.get('rol')}); actívala y dale clave si debe entrar.")
    ctx._usuarios.clear()  # las que no se encontraron antes ahora sí existen


def enlazar(ctx: Contexto) -> None:
    """Liga cada campo de usuario que sigue vacío; agrupa por cuenta para hacer una actualización por grupo."""
    for tabla, modelo, via, campos in ESPECIFICACIONES:
        grupos = defaultdict(list)
        for fila in ctx.origen.filas(tabla):
            objeto = ctx.objeto(tabla, fila["id"], modelo)
            if objeto is None:
                continue
            destino = getattr(objeto, via) if via else objeto
            for campo, columna in campos.items():
                usuario = ctx.usuario_de(fila.get(columna))
                if usuario is not None:
                    grupos[(type(destino), campo, usuario.pk)].append(destino.pk)
        for (clase, campo, usuario_pk), pks in grupos.items():
            for i in range(0, len(pks), 500):
                lote = pks[i : i + 500]
                ligados = clase.objects.filter(pk__in=lote, **{f"{campo}__isnull": True}).update(**{campo: usuario_pk})
                if ligados:
                    ctx.informe.creados["campos de usuario ligados"] += ligados
    _ficha_de_oc(ctx)


def _ficha_de_oc(ctx: Contexto) -> None:
    """La segunda firma de la orden de compra (la que la autoriza) va en la ficha COEBSA."""
    for fila in ctx.origen.filas("ordenes_compra"):
        orden = ctx.objeto("ordenes_compra", fila["id"], OrdenCompra)
        usuario = ctx.usuario_de(fila.get("autorizada_por_2")) if fila.get("autorizada_por_2") else None
        if orden is not None and usuario is not None:
            FichaOrdenCompra.objects.filter(orden=orden, autorizada_por__isnull=True).update(autorizada_por=usuario)


def sin_cuenta(ctx: Contexto) -> None:
    """Los perfiles de entonces que todavía no tienen cuenta de ahora, para saber a quién falta."""
    for perfil in ctx.origen.filas("profiles"):
        if ctx.usuario_de(perfil["id"]) is None:
            ctx.informe.aviso(f"Sin cuenta de ahora: {perfil.get('email')} ({perfil.get('nombre_completo')}, {perfil.get('rol')}).")
