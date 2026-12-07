"""Matriz de roles para las rutas de solo POST: cada rol contra cada acción, con un cuerpo que de veras la ejecutaría.

Un cuerpo vacío no prueba nada: una vista que revisa el permiso después de validar devolvería el mismo aviso con o sin
protección. Por eso cada fila manda lo que la acción pide, y `test_cada_cuerpo_ejecuta_la_accion` comprueba que al primer
rol con permiso sí le escribe en la base; una acción sin datos válidos dejaría de contar aquí.

Cada POST corre dentro de un savepoint que se deshace, así que todas parten de la misma siembra. Lo que se escribió se ve
en las sentencias que llegan a la base, no contando filas: atrapa también un UPDATE, que un conteo no ve, y cuesta casi nada.
"""

import base64
import re
import socket
from datetime import date, timedelta
from decimal import Decimal as D
from io import BytesIO
from typing import NamedTuple
from unittest import mock
from uuid import uuid4

from django.contrib.contenttypes.models import ContentType
from django.contrib.messages import constants as niveles
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import TipoDocumento
from djangom.asistente.models import Conversacion
from djangom.catalogo.models import Producto
from djangom.contactos.models import Direccion, PersonaDeContacto
from djangom.embudo import servicios as embudo
from djangom.embudo.models import Etapa, MotivoPerdida, Oportunidad
from djangom.inventario import servicios as inventario
from djangom.vistas.models import VistaGuardada
from PIL import Image

from abasto import servicios as compras
from almacen.models import Origen
from almacen.servicios import LLAVE_MINIMO, apartar
from comercial import servicios as comercial
from comercial.models import (
    AlertaDuplicada,
    CategoriaForecast,
    ClaseSolicitudPortal,
    Cotizacion,
    PiezaPortal,
    SolicitudPortal,
)
from finanzas import servicios as finanzas
from finanzas.forms import CobroForm
from finanzas.models import Comision, CostoVenta, EstadoComision
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from nucleo.tests.test_matriz_roles import (
    FUERA_DE_LA_MATRIZ,
    MODULOS_CON_PDF,
    ROLES,
    SOLO_POST,
    TABLA,
    Siembra,
    _archivo,
    _html_en_vez_de_pdf,
    rutas_del_proyecto,
)
from operacion import servicios as operacion
from operacion import servicios_equipos, servicios_faltantes
from operacion.forms_equipos import ServicioForm
from operacion.models import Equipo as Acta
from operacion.models import EstadoActa, EstadoMaterial, EstadoOT, MaterialOT, Remision, TipoRemision
from operacion.models import OrdenTrabajo as OT

# Lo que no entra, y por qué. El admin va tras is_staff (test_ningun_rol_entra_al_admin de la matriz de GET).
EXCLUIDAS = {
    "admin:": "son 230 rutas tras is_staff, y ningún rol lo es",
    "login": "entra quien no tiene sesión: no depende del rol",
    "logout": "cada quien cierra su propia sesión: no depende del rol",
    "salud": "es de solo GET y no lleva sesión",
}

_lienzo = BytesIO()
Image.new("RGB", (1, 1)).save(_lienzo, "PNG")
_PNG = _lienzo.getvalue()
PNG = "data:image/png;base64," + base64.b64encode(_PNG).decode()
# Una sentencia que escribe, y sobre qué tabla. No son dato del negocio la sesión, que la guarda quien cambia de empresa, ni
# la bitácora del ejecutor de acciones de djangoM, que también deja constancia del intento rechazado.
_ESCRITURA = re.compile(r'\s*(?:INSERT INTO|UPDATE|DELETE FROM)\s+"?(\w+)"?', re.IGNORECASE)
_NO_CUENTAN = {"django_session", "djangom_acciones_ejecucion"}


# Quien tiene permiso no choca con esto; un 422 o un aviso de validación sí valen.
_NO_PASO = {403, 404, 405, 500}


class _Deshacer(Exception):
    pass


class _Escrituras:
    def __init__(self):
        self.tablas = set()

    def __call__(self, ejecutar, sql, params, many, contexto):
        if (hallada := _ESCRITURA.match(sql)) and hallada[1] not in _NO_CUENTAN:
            self.tablas.add(hallada[1])
        return ejecutar(sql, params, many, contexto)


class Accion(NamedTuple):
    """Una fila: `args` y `cuerpo` reciben la siembra; `antes` deja el objeto en el estado que la acción pide."""

    args: object = lambda d: []
    cuerpo: object = lambda d: {}
    antes: object = None
    ruta: str | None = None  # la ruta, si la fila es una variante «ruta[ajena]»


class Visto(NamedTuple):
    codigo: int
    tablas: frozenset
    avisos: tuple


class SiembraPost(Siembra):
    """Lo que la siembra de GET no necesitó: objetos ajenos, y uno por cada acción que los consume."""

    def __init__(self):
        super().__init__()
        self.tipo_servicio = ServicioForm().fields["tipo"].choices[-1][0]
        self.cliente_ajeno.responsable = self.ajeno
        self.cliente_ajeno.save(update_fields=["responsable"])
        self.cliente.responsable = self.vendedor
        self.cliente.save(update_fields=["responsable"])
        self.material = MaterialOT.objects.filter(orden_trabajo=self.ot).first()
        self.material_almacen = operacion.agregar_material(self.ot, self.dir, cantidad=1, producto=self.producto,
                                                           solicitado_almacen=True)  # fmt: skip
        self.equipo_ot = self.ot.equipos.first()
        self.faltante = self.ot.faltantes.first()
        self.etapa_libre = Etapa.objects.create(nombre="Etapa sin uso", orden=99)
        self.partida_conteo = self.conteo.partidas.first()
        self.servicio = servicios_equipos.registrar_servicio(
            self.acta, self.dir, {"fecha": date.today(), "tipo": self.tipo_servicio, "tecnico": "", "descripcion": "Servicio"})
        self.vista_de_ventas = VistaGuardada.objects.create(usuario=self.vendedor, ruta="comercial:cotizaciones", nombre="Mía",
                                                            consulta="q=1", compartida=True)  # fmt: skip
        PiezaPortal.objects.filter(cliente=self.cliente).update(activo=True)
        cuenta_portal = self.usuarios["cliente_portal"]
        self.solicitud_portal = comercial.crear_solicitudes_portal(cuenta_portal, [(self.producto, 1)], "Mensaje")[0]
        self.tipo_doc = TipoDocumento.objects.filter(activo=True).first() or TipoDocumento.objects.create(nombre="Doc")
        self.material_faltante = operacion.agregar_material(self.ot, self.dir, cantidad=5000, producto=self.producto,
                                                            solicitado_almacen=True)  # fmt: skip
        self.apartado_interno = apartar(self.producto, 1, origen=Origen.ORDEN_TRABAJO, razon_social=self.coe, usuario=self.dir,
                                        orden_trabajo=self.ot_ajena)  # fmt: skip
        self.tipo_acta = servicios_equipos.tipos_archivo_equipo()[0]
        self.forma_pago = CobroForm().fields["forma_pago"].choices[-1][0]
        self.cot_ajena_mismo_cliente = self._cotizacion(self.ajeno, self.cliente, aceptar=False)
        self.visita_ajena = SolicitudPortal.objects.create(clase=ClaseSolicitudPortal.VISITA, cliente=self.cliente_ajeno,
                                                           mensaje="Visita ajena", tipo_visita="revision_tecnica",
                                                           prioridad="urgente")  # fmt: skip
        self.solicitud_portal_ajena = SolicitudPortal.objects.create(cliente=self.cliente_ajeno, producto=self.producto, cantidad=1)
        self.producto_minimo = fabrica.producto("MZ-0002-01", precio="1", costo="1")
        self.rem_borrador_ajena = self._remision(self.ajeno, self.cliente_ajeno, salida=False)
        self.adjunto_oportunidad_ajena = adjuntos.subir(self.oportunidad_ajena, _archivo(), self.ajeno)
        self.adjunto_lev_ajeno = adjuntos.subir(self.lev_ajeno, _pdf(), self.ajeno)
        self.direccion_ajena = Direccion.objects.create(contacto=self.cliente_ajeno, calle="Calle ajena", cp="44100")
        self.persona_ajena = PersonaDeContacto.objects.create(contacto=self.cliente_ajeno, nombre="Persona ajena")
        self.ct_cotizacion = ContentType.objects.get_for_model(self.cot).pk
        self.ct_oportunidad = ContentType.objects.get_for_model(self.oportunidad).pk
        self.ct_remision = ContentType.objects.get_for_model(self.rem).pk
        self.conversacion_ajena = Conversacion.objects.create(usuario=self.ajeno, titulo="Ajena")
        self.motivo_perdida = MotivoPerdida.objects.create(nombre="Motivo de la matriz")
        self.motivo_libre = MotivoPerdida.objects.create(nombre="Motivo libre de la matriz")
        self.alerta_dup = AlertaDuplicada.objects.get_or_create(cotizacion=self.borrador, parecida=self.cot)[0]
        self.oportunidad_abierta = self._oportunidad(self.vendedor, self.cliente, "Oportunidad abierta")
        self.solicitud_abierta = compras.crear_solicitud(self.vendedor, razon_social=self.coe,
                                                         partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        self.solicitud_abierta_ajena = compras.crear_solicitud(self.ajeno, razon_social=self.coe,
                                                               partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        self.faltante_ajeno = servicios_faltantes.reportar_faltante(
            self.ot_ajena, self.dir, [{"tipo": "otro", "descripcion": "Base", "cantidad": 1}])


def _lista_para_terminar(d):
    OT.objects.filter(pk=d.ot.pk).update(estado=EstadoOT.EN_PROCESO)
    MaterialOT.objects.filter(orden_trabajo=d.ot).update(estado=EstadoMaterial.SURTIDO)


def _terminada(d):
    OT.objects.filter(pk=d.ot.pk).update(estado=EstadoOT.TERMINADA)


def _perdida(d):
    embudo.perder(Oportunidad.objects.get(pk=d.oportunidad_abierta.pk), d.dir, d.motivo_perdida)


def _ajena_perdida(d):
    embudo.perder(Oportunidad.objects.get(pk=d.oportunidad_ajena.pk), d.dir, d.motivo_perdida)


def _prestamo(remision):
    Remision.objects.filter(pk=remision.pk).update(tipo=TipoRemision.PRESTAMO, fecha_limite_devolucion=date.today() + timedelta(days=30))


def _costo_confirmado(d):
    costo = CostoVenta.objects.get(pk=d.costo.pk)
    finanzas.confirmar_costos(costo, d.dir, {p.pk: (D("10"), "") for p in costo.partidas.all()})


def _firmada(d):
    servicios_equipos.firmar_remision(Remision.objects.get(pk=d.rem.pk), d.dir, nombre="Quien recibe", png=None)


def _acta_firmada(d):
    servicios_equipos.firmar_acta(Acta.objects.get(pk=d.acta.pk), d.dir, _lado(d), nombre="Quien firma", cargo="", png=_PNG)


def _conteo_capturado(d):
    inventario.capturar_conteo(d.conteo, {d.partida_conteo.pk: 5}, d.dir)


def _lado(d):
    return servicios_equipos.LADOS[0]


def _mes_pasado() -> date:
    return (timezone.localdate().replace(day=1) - timedelta(days=1)).replace(day=1)


def _pdf():
    return SimpleUploadedFile("hoja.pdf", b"%PDF-1.4\n%%EOF\n", content_type="application/pdf")


_pk = lambda atributo: (lambda d: [getattr(d, atributo).pk])  # noqa: E731
_OT = _pk("ot")
_OT_AJENA = _pk("ot_ajena")
def _autoguardada(cotizacion, usuario):
    """El borrador que el autoguardado dejó sin «Guardar cotización»: lo único que «Eliminar» borra."""
    Cotizacion.objects.filter(pk=cotizacion.pk).update(autoguardada_por=usuario)


_COT = _pk("cot")
_COT_AJENA = _pk("cot_ajena")
_OP = _pk("oportunidad")
_OP_AJENA = _pk("oportunidad_ajena")
_REM = _pk("rem")
_REM_BORRADOR = _pk("rem_borrador")
_ACTA = _pk("acta")
_MOTIVO = {"motivo": "Motivo de prueba"}
_DATOS_OPORTUNIDAD = {"titulo": "Otro título", "monto": "10", "moneda": "MXN", "categoria_forecast": CategoriaForecast.values[0]}

ACCIONES = {
    # Inventario y apartados
    "almacen:apartado_avanzar": Accion(_pk("apartado")),
    "almacen:no_inventariado_entrada": Accion(_pk("especial"), lambda d: {"entrada-cantidad": "2"}),
    "almacen:no_inventariado_salida": Accion(_pk("especial"), lambda d: {"salida-cantidad": "1", "salida-motivo": "Matriz"}),
    "almacen:no_inventariado_avanzar": Accion(lambda d: [d.especial.pk, d.salida_noinv.pk]),
    "almacen:no_inventariado_cancelar": Accion(lambda d: [d.especial.pk, d.salida_noinv.pk]),
    "almacen:no_inventariado_convertir": Accion(_pk("especial_libre"), lambda d: {"cantidad": "3", "costo": "10"}),
    "almacen:apartado_entregar": Accion(_pk("apartado_interno")),
    "almacen:apartado_entregar[cotizacion]": Accion(_pk("apartado"), ruta="almacen:apartado_entregar"),
    "almacen:conteo_aplicar": Accion(_pk("conteo"), antes=_conteo_capturado),
    "almacen:conteo_cancelar": Accion(_pk("conteo"), lambda d: _MOTIVO),
    "almacen:conteo_capturar": Accion(_pk("conteo"), lambda d: {"clave": d.producto.codigo, "contado": "5"}),
    "almacen:conteo_quitar": Accion(lambda d: [d.conteo.pk, d.partida_conteo.pk], antes=_conteo_capturado),
    # DUDA: Almacén no tiene «solicitar_compra» en roles.py y aquí pide compras. La especificación (2-operacion, «Pedir») lo
    # prevé en esta pantalla, pero la ruta no pregunta la bandera: quitársela a una cuenta no la detiene.
    "almacen:material_compra": Accion(_pk("material_faltante")),
    "almacen:material_surtir": Accion(_pk("material_almacen")),
    # Sesión
    "cambiar_empresa": Accion(cuerpo=lambda d: {"empresa": d.coe.pk}),
    "cambiar_fondo": Accion(cuerpo=lambda d: {"color": "#3b82c4"}),
    "cambiar_barra": Accion(cuerpo=lambda d: {"fija": "0"}),
    "cambiar_tema": Accion(cuerpo=lambda d: {"oscuro": "1"}),
    # Catálogos
    "catalogos:cliente_activo": Accion(_pk("cliente"), lambda d: {"activo": "0", "nota": "Baja"}),
    "catalogos:cliente_activo[ajeno]": Accion(_pk("cliente_ajeno"), lambda d: {"activo": "0", "nota": "Baja"}, ruta="catalogos:cliente_activo"),
    "catalogos:cliente_rapido": Accion(cuerpo=lambda d: {"nombre": "Cliente rápido", "telefono": "3312345678", "correo": "r@matriz.mx"}),
    "catalogos:direccion_editar": Accion(_pk("direccion"), lambda d: {"dir-tipo": "entrega", "dir-calle": "Otra calle", "dir-cp": "44100", "dir-pais": "MX"}),
    "catalogos:direccion_nueva": Accion(_pk("cliente"), lambda d: {"dir-tipo": "entrega", "dir-calle": "Nueva", "dir-cp": "44100", "dir-pais": "MX"}),
    "catalogos:direccion_quitar": Accion(_pk("direccion")),
    "catalogos:direccion_quitar[ajeno]": Accion(_pk("direccion_ajena"), ruta="catalogos:direccion_quitar"),
    "catalogos:direccion_nueva[ajeno]": Accion(_pk("cliente_ajeno"), lambda d: {"dir-tipo": "entrega", "dir-calle": "Nueva", "dir-cp": "44100", "dir-pais": "MX"}, ruta="catalogos:direccion_nueva"),
    "catalogos:equivalencia_nueva": Accion(_pk("producto"), lambda d: {"eq-clave_alterna": "ALT-2"}),
    "catalogos:equivalencia_quitar": Accion(_pk("equivalencia")),
    "catalogos:persona_editar": Accion(_pk("persona"), lambda d: {"per-nombre": "Otro nombre", "per-correo": "o@matriz.mx", "per-telefono": "3312345678"}),
    "catalogos:persona_nueva": Accion(_pk("cliente"), lambda d: {"per-nombre": "Otra", "per-correo": "o@matriz.mx", "per-telefono": "3312345678"}),
    "catalogos:persona_quitar": Accion(_pk("persona")),
    "catalogos:persona_quitar[ajeno]": Accion(_pk("persona_ajena"), ruta="catalogos:persona_quitar"),
    "catalogos:persona_nueva[ajeno]": Accion(_pk("cliente_ajeno"), lambda d: {"per-nombre": "Otra", "per-correo": "o@matriz.mx", "per-telefono": "3312345678"}, ruta="catalogos:persona_nueva"),
    "catalogos:producto_solicitar": Accion(cuerpo=lambda d: {"nombre": "Producto solicitado", "descripcion": "Desde la matriz"}),
    "catalogos:proveedor_activo": Accion(_pk("proveedor"), lambda d: {"activo": "0", "nota": "Baja"}),
    "catalogos:proveedor_rapido": Accion(cuerpo=lambda d: {"nombre": "Proveedor rápido", "rfc": "XAXX010101000"}),
    # Cotizaciones. DECISIÓN ABIERTA: Compras ve cotizaciones. Verlas no le deja cambiarlas (403).
    "comercial:cotizacion_calcular": Accion(),
    "comercial:cotizacion_borrador_eliminar": Accion(_pk("borrador"), antes=lambda d: _autoguardada(d.borrador, d.vendedor)),
    # Solo su autor lo elimina (2026-11-13): aquí el de otro vendedor lo dejó Dirección a medias.
    "comercial:cotizacion_borrador_eliminar[ajena]": Accion(_pk("borrador_ajeno"), antes=lambda d: _autoguardada(d.borrador_ajeno, d.usuarios["direccion"]), ruta="comercial:cotizacion_borrador_eliminar"),
    "comercial:cotizacion_duplicar": Accion(_COT),
    "comercial:cotizacion_duplicar[ajena]": Accion(_COT_AJENA, ruta="comercial:cotizacion_duplicar"),
    "comercial:cotizacion_levantamiento": Accion(_pk("borrador")),
    "comercial:cotizacion_levantamiento[ajena]": Accion(_pk("borrador_ajeno"), ruta="comercial:cotizacion_levantamiento"),
    "comercial:cotizacion_estado": Accion(_pk("borrador"), lambda d: {"destino": "enviada"}),
    "comercial:cotizacion_estado[ajena]": Accion(_pk("borrador_ajeno"), lambda d: {"destino": "enviada"}, ruta="comercial:cotizacion_estado"),
    "comercial:cotizacion_version": Accion(_pk("cot_por_aceptar")),
    "comercial:cotizacion_version[ajena]": Accion(_COT_AJENA, ruta="comercial:cotizacion_version"),
    # CRM
    "comercial:crm_tablero_mover": Accion(cuerpo=lambda d: {"objeto": d.oportunidad.pk, "columna": d.etapas["Primera llamada"].pk, "desde": d.oportunidad.etapa_id}),
    "comercial:crm_tablero_mover[ajena]": Accion(cuerpo=lambda d: {"objeto": d.oportunidad_ajena.pk, "columna": d.etapa_libre.pk}, ruta="comercial:crm_tablero_mover"),
    "comercial:alerta_duplicada_resolver": Accion(_pk("alerta_dup"), lambda d: {"decision": "nueva"}),
    "comercial:etapa_eliminar": Accion(_pk("etapa_libre")),
    "comercial:motivo_perdida_eliminar": Accion(_pk("motivo_libre")),
    "comercial:oportunidad_adjunto_quitar": Accion(lambda d: [d.oportunidad.pk, d.adjunto_oportunidad.pk]),
    "comercial:oportunidad_adjunto_quitar[ajena]": Accion(lambda d: [d.oportunidad_ajena.pk, d.adjunto_oportunidad_ajena.pk], ruta="comercial:oportunidad_adjunto_quitar"),
    "comercial:oportunidad_adjunto_subir": Accion(_OP, lambda d: {"doc-archivo": _archivo()}),
    "comercial:oportunidad_adjunto_subir[ajena]": Accion(_OP_AJENA, lambda d: {"doc-archivo": _archivo()}, ruta="comercial:oportunidad_adjunto_subir"),
    "comercial:oportunidad_desligar": Accion(_OP),
    "comercial:oportunidad_desligar[ajena]": Accion(_OP_AJENA, ruta="comercial:oportunidad_desligar"),
    "comercial:oportunidad_editar": Accion(_OP, lambda d: _DATOS_OPORTUNIDAD),
    "comercial:oportunidad_editar[ajena]": Accion(_OP_AJENA, lambda d: _DATOS_OPORTUNIDAD, ruta="comercial:oportunidad_editar"),
    "comercial:oportunidad_ganar": Accion(_pk("oportunidad_abierta")),
    "comercial:oportunidad_ganar[ajena]": Accion(_OP_AJENA, ruta="comercial:oportunidad_ganar"),
    "comercial:oportunidad_ligar": Accion(_pk("oportunidad_abierta"), lambda d: {"cotizacion": d.borrador.pk}),
    "comercial:oportunidad_ligar[ajena]": Accion(_OP_AJENA, lambda d: {"cotizacion": d.borrador_ajeno.pk}, ruta="comercial:oportunidad_ligar"),
    "comercial:oportunidad_ligar[cotizacion_ajena]": Accion(_pk("oportunidad_abierta"), lambda d: {"cotizacion": d.cot_ajena_mismo_cliente.pk}, ruta="comercial:oportunidad_ligar"),
    "comercial:oportunidad_mover": Accion(_pk("oportunidad_abierta"), lambda d: {"etapa": d.etapa_libre.pk}),
    "comercial:oportunidad_mover[ajena]": Accion(_OP_AJENA, lambda d: {"etapa": d.etapa_libre.pk}, ruta="comercial:oportunidad_mover"),
    "comercial:oportunidad_perder": Accion(_pk("oportunidad_abierta"), lambda d: {"perder-motivo": d.motivo_perdida.pk, "perder-nota": "Perdida"}),
    "comercial:oportunidad_perder[ajena]": Accion(_OP_AJENA, lambda d: {"perder-motivo": d.motivo_perdida.pk, "perder-nota": "Perdida"}, ruta="comercial:oportunidad_perder"),
    "comercial:oportunidad_reabrir": Accion(_pk("oportunidad_abierta"), antes=_perdida),
    "comercial:oportunidad_reabrir[ajena]": Accion(_OP_AJENA, antes=_ajena_perdida, ruta="comercial:oportunidad_reabrir"),
    "comercial:oportunidad_seguimiento": Accion(_OP, lambda d: {"seg-tipo": "llamada", "seg-descripcion": "Llamé"}),
    "comercial:oportunidad_seguimiento[ajena]": Accion(_OP_AJENA, lambda d: {"seg-tipo": "llamada", "seg-descripcion": "Llamé"}, ruta="comercial:oportunidad_seguimiento"),
    "comercial:proxima_accion_eliminar": Accion(_pk("proxima")),
    "comercial:resultado_eliminar": Accion(_pk("resultado")),
    # Levantamientos
    "comercial:levantamiento_archivo_quitar": Accion(lambda d: [d.lev.pk, d.adjunto_lev.pk]),
    "comercial:levantamiento_archivo_quitar[ajeno]": Accion(lambda d: [d.lev_ajeno.pk, d.adjunto_lev_ajeno.pk], ruta="comercial:levantamiento_archivo_quitar"),
    "comercial:levantamiento_archivos": Accion(_pk("lev"), lambda d: {"tipo": d.tipo_doc.pk, "archivos": _pdf()}),
    "comercial:levantamiento_archivos[ajeno]": Accion(_pk("lev_ajeno"), lambda d: {"tipo": d.tipo_doc.pk, "archivos": _pdf()}, ruta="comercial:levantamiento_archivos"),
    "comercial:levantamiento_enlace": Accion(_pk("lev")),
    "comercial:levantamiento_enlace[ajeno]": Accion(_pk("lev_ajeno"), ruta="comercial:levantamiento_enlace"),
    "comercial:levantamiento_estado": Accion(_pk("lev"), lambda d: {"estado": "en_revision_tecnica"}),
    "comercial:levantamiento_estado[ajeno]": Accion(_pk("lev_ajeno"), lambda d: {"estado": "en_revision_tecnica"}, ruta="comercial:levantamiento_estado"),
    # Portal
    "comercial:solicitud_portal_visita": Accion(_pk("visita"), lambda d: {"destino": "oportunidad"}),
    "comercial:solicitud_portal_visita[ajena]": Accion(_pk("visita_ajena"), lambda d: {"destino": "oportunidad"}, ruta="comercial:solicitud_portal_visita"),
    "comercial:solicitudes_portal_accion": Accion(cuerpo=lambda d: {"ids": [d.solicitud_portal.pk]}),
    "comercial:solicitudes_portal_accion[ajena]": Accion(cuerpo=lambda d: {"ids": [d.solicitud_portal_ajena.pk]}, ruta="comercial:solicitudes_portal_accion"),
    "portal:solicitar": Accion(cuerpo=lambda d: {f"cantidad_{d.producto.pk}": "2", "mensaje": "Pieza"}),
    # Compras
    "compras:orden_autorizar": Accion(_pk("oc")),
    "compras:orden_autorizar[ajena]": Accion(_pk("oc_ajena"), ruta="compras:orden_autorizar"),
    "compras:orden_calcular": Accion(cuerpo=lambda d: {"orden": d.oc.pk}),
    "compras:orden_cancelar": Accion(_pk("oc"), lambda d: _MOTIVO),
    "compras:factura_pagar": Accion(_pk("factura_prov"), lambda d: {"monto": "10", "fecha": date.today().isoformat()}),
    "compras:factura_cancelar": Accion(_pk("factura_prov"), lambda d: _MOTIVO),
    "compras:orden_cancelar[ajena]": Accion(_pk("oc_ajena"), lambda d: _MOTIVO, ruta="compras:orden_cancelar"),
    "compras:orden_enviar": Accion(_pk("oc"), antes=lambda d: _oc_autorizada(d, d.oc)),
    "compras:orden_enviar[ajena]": Accion(_pk("oc_ajena"), antes=lambda d: _oc_autorizada(d, d.oc_ajena), ruta="compras:orden_enviar"),
    "compras:solicitar_minimos": Accion(antes=lambda d: _bajo_minimo(d)),
    # Ventas solo ve las solicitudes y OT suyas (2026-11-19): lo ajeno da 404.
    "compras:solicitud_estado": Accion(_pk("solicitud_abierta"), lambda d: {"destino": "autorizada"}),
    "compras:solicitud_estado[ajena]": Accion(_pk("solicitud_abierta_ajena"), lambda d: {"destino": "cancelada", **_MOTIVO}, ruta="compras:solicitud_estado"),
    "compras:solicitud_urgente": Accion(_pk("solicitud_abierta"), lambda d: {"urgente": "1"}),
    "compras:solicitud_urgente[ajena]": Accion(_pk("solicitud_abierta_ajena"), lambda d: {"urgente": "1"}, ruta="compras:solicitud_urgente"),
    # Usuarios. DECISIÓN ABIERTA: Administración entra a Usuarios; no toca cuentas de Dirección (roles.puede_gestionar).
    "configuracion:familia_eliminar": Accion(_pk("familia")),
    "configuracion:solicitud_aprobar": Accion(_pk("solicitud")),
    "configuracion:solicitud_eliminar": Accion(_pk("solicitud"), lambda d: {"motivo": "Matriz"}),
    "configuracion:usuario_activo": Accion(_pk("gestionado"), lambda d: {"activo": "0"}),
    "configuracion:usuario_activo[direccion]": Accion(_pk("dir"), lambda d: {"activo": "0"}, ruta="configuracion:usuario_activo"),
    "configuracion:usuario_eliminar": Accion(_pk("gestionado")),
    "configuracion:usuario_eliminar[direccion]": Accion(_pk("dir"), ruta="configuracion:usuario_eliminar"),
    "configuracion:usuario_permisos": Accion(_pk("gestionado"), lambda d: {"m-inventario": "V"}),
    "configuracion:usuario_permisos[direccion]": Accion(_pk("dir"), lambda d: {"m-inventario": "V"}, ruta="configuracion:usuario_permisos"),
    "configuracion:usuario_restablecer": Accion(_pk("gestionado")),
    "configuracion:usuario_restablecer[direccion]": Accion(_pk("dir"), ruta="configuracion:usuario_restablecer"),
    # Adjuntos: los cierra el arreglo en curso del módulo dueño. Las dudas son si quien solo ve el módulo dueño puede subir.
    "djangom_adjuntos:archivar": Accion(_pk("adjunto_cliente"), lambda d: {"nota": "Fuera"}),
    "djangom_adjuntos:archivar[proveedor]": Accion(_pk("adjunto_proveedor"), lambda d: {"nota": "Fuera"}, ruta="djangom_adjuntos:archivar"),
    "djangom_adjuntos:reemplazar": Accion(_pk("adjunto_cliente"), lambda d: {"archivo": _archivo()}),
    "djangom_adjuntos:reemplazar[proveedor]": Accion(_pk("adjunto_proveedor"), lambda d: {"archivo": _archivo()}, ruta="djangom_adjuntos:reemplazar"),
    "djangom_adjuntos:subir": Accion(lambda d: [d.ct_cliente, d.cliente.pk], lambda d: {"archivos": _pdf()}),
    "djangom_adjuntos:subir[proveedor]": Accion(lambda d: [d.ct_proveedor, d.proveedor.pk], lambda d: {"archivos": _pdf()}, ruta="djangom_adjuntos:subir"),
    "djangom_adjuntos:subir[cotizacion_ajena]": Accion(lambda d: [d.ct_cotizacion, d.cot_ajena.pk], lambda d: {"archivos": _pdf()}, ruta="djangom_adjuntos:subir"),
    "djangom_adjuntos:subir[oportunidad_ajena]": Accion(lambda d: [d.ct_oportunidad, d.oportunidad_ajena.pk], lambda d: {"archivos": _pdf()}, ruta="djangom_adjuntos:subir"),
    "djangom_adjuntos:subir[remision_ajena]": Accion(lambda d: [d.ct_remision, d.rem_ajena.pk], lambda d: {"archivos": _pdf()}, ruta="djangom_adjuntos:subir"),
    "djangom_adjuntos:archivar[oportunidad_ajena]": Accion(_pk("adjunto_oportunidad_ajena"), lambda d: {"nota": "Fuera"}, ruta="djangom_adjuntos:archivar"),
    # Asistente: cada conversación es de su dueño.
    "djangom_asistente:aprobar": Accion(lambda d: [d.conversacion.pk, 1]),
    "djangom_asistente:borrar": Accion(_pk("conversacion")),
    "djangom_asistente:enviar": Accion(cuerpo=lambda d: {"texto": "Hola"}),
    "djangom_asistente:enviar[ajena]": Accion(cuerpo=lambda d: {"texto": "Hola", "conversacion": d.conversacion_ajena.pk}, ruta="djangom_asistente:enviar"),
    # Vistas guardadas: cada vista es de su dueño, aunque sea compartida.
    "djangom_vistas:borrar": Accion(_pk("vista_de_ventas")),
    "djangom_vistas:editar": Accion(_pk("vista_de_ventas"), lambda d: {"nombre": "Otro"}),
    "djangom_vistas:guardar": Accion(cuerpo=lambda d: {"ruta": "comercial:cotizaciones", "nombre": "Nueva", "consulta": "q=1"}),
    # Finanzas
    "finanzas:comision_pagar": Accion(_pk("comision"), antes=lambda d: Comision.objects.filter(pk=d.comision.pk).update(estado=EstadoComision.CONFIRMADA)),
    "finanzas:comisiones_cerrar": Accion(cuerpo=lambda d: {"periodo": _mes_pasado().isoformat()}, antes=lambda d: Comision.objects.filter(pk=d.comision.pk).update(periodo=_mes_pasado())),
    "finanzas:costo_cobro": Accion(_pk("costo"), lambda d: {"monto": "10", "fecha": date.today().isoformat(), "forma_pago": d.forma_pago, "moneda": "MXN", "grupo": str(uuid4())}, antes=_costo_confirmado),
    "finanzas:costo_confirmar": Accion(_pk("costo"), lambda d: {f"costo_{p.pk}": "10" for p in d.costo.partidas.all()}),
    "finanzas:costo_corregir": Accion(_pk("costo"), lambda d: {**{f"costo_{p.pk}": "20" for p in d.costo.partidas.all()}, "motivo": "Corrección"}, antes=_costo_confirmado),
    # Actas de equipo
    "operacion:equipo_archivo": Accion(_ACTA, lambda d: {"tipo": d.tipo_acta.pk, "archivo": _pdf()}),
    "operacion:equipo_archivo_quitar": Accion(lambda d: [d.acta.pk, d.adjunto_acta.pk]),
    "operacion:equipo_estado": Accion(_ACTA, lambda d: {"destino": "validado"}),
    "operacion:equipo_firma": Accion(lambda d: [d.acta.pk, _lado(d)], lambda d: {f"{_lado(d)}-nombre": "Quien firma", f"{_lado(d)}-firma": PNG}),
    "operacion:equipo_firma_borrar": Accion(lambda d: [d.acta.pk, _lado(d)], antes=_acta_firmada),
    "operacion:equipo_revision": Accion(_ACTA, lambda d: _MOTIVO, antes=lambda d: Acta.objects.filter(pk=d.acta.pk).update(estado=EstadoActa.ENTREGADO)),
    "operacion:equipo_servicio": Accion(_ACTA, lambda d: {"fecha": date.today().isoformat(), "tipo": d.tipo_servicio, "descripcion": "Servicio"}),
    "operacion:equipo_servicio_quitar": Accion(lambda d: [d.acta.pk, d.servicio.pk]),
    # OT. DECISIÓN ABIERTA: Ventas ve las OT ajenas (verlas no le deja actuar sobre ellas); Taller pide compras (ot_compra).
    "operacion:ot_acta": Accion(lambda d: [d.ot.pk, d.equipo_ot.pk], antes=_terminada),
    "operacion:ot_cancelar": Accion(_OT, lambda d: _MOTIVO),
    "operacion:ot_compra": Accion(_OT),
    "operacion:ot_equipo_duplicar": Accion(lambda d: [d.ot.pk, d.equipo_ot.pk]),
    "operacion:ot_equipo_guardar": Accion(lambda d: [d.ot.pk, d.equipo_ot.pk], lambda d: {f"eq{d.equipo_ot.pk}-cantidad": "2", f"eq{d.equipo_ot.pk}-bomba": "Otra"}),
    "operacion:ot_equipo_nuevo": Accion(_OT, lambda d: {"eqnuevo-cantidad": "1", "eqnuevo-bomba": "Otra"}),
    "operacion:ot_equipo_quitar": Accion(lambda d: [d.ot.pk, d.equipo_ot.pk]),
    "operacion:ot_estado": Accion(_OT, lambda d: {"destino": EstadoOT.EN_PROCESO}),
    "operacion:ot_faltante": Accion(_OT, lambda d: {"tipo": "otro", "descripcion": "Base", "cantidad": "1"}),
    "operacion:ot_faltante_atender": Accion(lambda d: [d.ot.pk, d.faltante.pk], lambda d: {"resolucion": "Listo"}),
    "operacion:ot_faltante_atender[ajena]": Accion(lambda d: [d.ot_ajena.pk, d.faltante_ajeno.pk], lambda d: {"resolucion": "Listo"}, ruta="operacion:ot_faltante_atender"),
    "operacion:ot_faltante_comprar": Accion(lambda d: [d.ot.pk, d.faltante.pk]),
    "operacion:ot_foto": Accion(_OT, lambda d: {"foto": SimpleUploadedFile("f.png", _PNG, content_type="image/png")}),
    "operacion:ot_material": Accion(_OT, lambda d: {"cantidad": "1", "descripcion": "Otro material"}),
    "operacion:ot_material_apartar": Accion(lambda d: [d.ot.pk, d.material.pk]),
    "operacion:ot_material_cancelar": Accion(lambda d: [d.ot.pk, d.material.pk], lambda d: _MOTIVO),
    "operacion:ot_material_surtir": Accion(lambda d: [d.ot.pk, d.material.pk]),
    "operacion:ot_nota": Accion(_OT, lambda d: {"texto": "Nota"}),
    "operacion:ot_terminar": Accion(_OT, lambda d: {f"series_{e.pk}": f"SN-{e.pk}" for e in d.ot.equipos.all()}, antes=_lista_para_terminar),
    # Remisiones
    "operacion:remision_cancelar": Accion(_REM_BORRADOR, lambda d: _MOTIVO),
    "operacion:remision_cancelar[ajena]": Accion(_pk("rem_borrador_ajena"), lambda d: _MOTIVO, ruta="operacion:remision_cancelar"),
    "operacion:remision_devolver": Accion(_REM, lambda d: {f"devuelve_{d.rem.partidas.first().pk}": "1"}, antes=lambda d: _prestamo(d.rem)),
    "operacion:remision_devolver[ajena]": Accion(_pk("rem_ajena"), lambda d: {f"devuelve_{d.rem_ajena.partidas.first().pk}": "1"}, antes=lambda d: _prestamo(d.rem_ajena), ruta="operacion:remision_devolver"),
    "operacion:remision_facturar": Accion(_REM, lambda d: {"factura": "F-1"}),
    "operacion:remision_facturar[ajena]": Accion(_pk("rem_ajena"), lambda d: {"factura": "F-1"}, ruta="operacion:remision_facturar"),
    "operacion:remision_firma_borrar": Accion(_REM, antes=_firmada),
    "operacion:remision_firma_borrar[ajena]": Accion(_pk("rem_ajena"), ruta="operacion:remision_firma_borrar"),
    "operacion:remision_recibido": Accion(_REM, lambda d: {"recibido_por": "Quien recibe"}),
    "operacion:remision_recibido[ajena]": Accion(_pk("rem_ajena"), lambda d: {"recibido_por": "Quien recibe"}, ruta="operacion:remision_recibido"),
    "operacion:remision_salida": Accion(_REM_BORRADOR),
    "operacion:remision_salida[ajena]": Accion(_pk("rem_borrador_ajena"), ruta="operacion:remision_salida"),
}  # fmt: skip

# Lo esperado de cada fila, una columna por rol:
#   ok   tiene permiso: pasa de la revisión y no da 403 ni 404. El primero de la fila además debe escribir (ver SIN_ESCRITURA).
#   403, 404, 422   ese código exacto, y la base queda igual.
#   av   vuelve con un aviso de error (302), y la base queda igual: la ficha ya estaba abierta y la acción no le toca.
#   no   403 o 404, y la base queda igual (ver test_adjuntos_solo_con_el_modulo_del_dueno).
TABLA_POST = {
    #                                                dir adm ven com alm tal por
    # Inventario y apartados
    "almacen:apartado_avanzar":                        "ok  ok  403 ok  ok  403 403",
    "almacen:no_inventariado_entrada":                 "ok  ok  403 ok  ok  403 403",
    "almacen:no_inventariado_salida":                  "ok  ok  403 ok  ok  403 403",
    "almacen:no_inventariado_avanzar":                 "ok  ok  403 ok  ok  403 403",
    "almacen:no_inventariado_cancelar":                "ok  ok  403 ok  ok  403 403",
    "almacen:no_inventariado_convertir":               "ok  ok  403 ok  ok  403 403",
    "almacen:apartado_entregar":                       "ok  ok  403 ok  ok  403 403",
    "almacen:apartado_entregar[cotizacion]":           "av  av  403 av  av  403 403",
    "almacen:conteo_aplicar":                          "ok  ok  403 ok  ok  403 403",
    "almacen:conteo_cancelar":                         "ok  ok  403 ok  ok  403 403",
    "almacen:conteo_capturar":                         "ok  ok  403 ok  ok  403 403",
    "almacen:conteo_quitar":                           "ok  ok  403 ok  ok  403 403",
    "almacen:material_compra":                         "ok  ok  403 ok  ok  403 403",
    "almacen:material_surtir":                         "ok  ok  403 ok  ok  403 403",
    # Sesión
    "cambiar_empresa":                                 "ok  ok  ok  ok  ok  ok  ok",
    "cambiar_fondo":                                   "ok  ok  ok  ok  ok  ok  ok",
    "cambiar_barra":                                   "ok  ok  ok  ok  ok  ok  ok",
    "cambiar_tema":                                    "ok  ok  ok  ok  ok  ok  ok",
    # Catálogos
    "catalogos:cliente_activo":                        "ok  ok  ok  403 403 403 403",
    "catalogos:cliente_activo[ajeno]":                 "ok  ok  404 403 403 403 403",
    "catalogos:cliente_rapido":                        "ok  ok  ok  403 403 403 403",
    "catalogos:producto_solicitar":                    "ok  ok  ok  403 403 403 403",
    "catalogos:direccion_editar":                      "ok  ok  ok  404 404 404 404",
    "catalogos:direccion_nueva":                       "ok  ok  ok  404 404 404 404",
    "catalogos:direccion_quitar":                      "ok  ok  ok  404 404 404 404",
    "catalogos:direccion_quitar[ajeno]":               "ok  ok  404 404 404 404 404",
    "catalogos:direccion_nueva[ajeno]":                "ok  ok  404 404 404 404 404",
    "catalogos:equivalencia_nueva":                    "ok  ok  403 403 ok  403 403",
    "catalogos:equivalencia_quitar":                   "ok  ok  403 403 ok  403 403",
    "catalogos:persona_editar":                        "ok  ok  ok  404 404 404 404",
    "catalogos:persona_nueva":                         "ok  ok  ok  404 404 404 404",
    "catalogos:persona_quitar":                        "ok  ok  ok  404 404 404 404",
    "catalogos:persona_quitar[ajeno]":                 "ok  ok  404 404 404 404 404",
    "catalogos:persona_nueva[ajeno]":                  "ok  ok  404 404 404 404 404",
    "catalogos:proveedor_activo":                      "ok  ok  403 ok  403 403 403",
    "catalogos:proveedor_rapido":                      "ok  ok  403 ok  403 403 403",
    # Cotizaciones. DECISIÓN ABIERTA: Compras ve cotizaciones. Verlas no le deja cambiarlas (403).
    "comercial:cotizacion_calcular":                   "ok  ok  ok  403 403 403 403",
    "comercial:cotizacion_borrador_eliminar":          "404 404 ok  403 403 403 403",
    "comercial:cotizacion_borrador_eliminar[ajena]":   "ok  404 404 403 403 403 403",
    "comercial:cotizacion_duplicar":                   "ok  ok  ok  403 403 403 403",
    "comercial:cotizacion_duplicar[ajena]":            "ok  ok  404 403 403 403 403",
    "comercial:cotizacion_estado":                     "ok  ok  ok  403 403 403 403",
    "comercial:cotizacion_estado[ajena]":              "ok  ok  404 403 403 403 403",
    "comercial:cotizacion_levantamiento":              "ok  ok  ok  403 403 403 403",
    "comercial:cotizacion_levantamiento[ajena]":       "ok  ok  404 403 403 403 403",
    "comercial:cotizacion_version":                    "ok  ok  ok  403 403 403 403",
    "comercial:cotizacion_version[ajena]":             "ok  ok  404 403 403 403 403",
    # CRM
    "comercial:crm_tablero_mover":                     "ok  ok  ok  403 403 403 403",
    "comercial:crm_tablero_mover[ajena]":              "ok  ok  404 403 403 403 403",
    "comercial:alerta_duplicada_resolver":             "ok  ok  403 403 403 403 403",
    "comercial:etapa_eliminar":                        "ok  ok  403 403 403 403 403",
    "comercial:motivo_perdida_eliminar":               "ok  ok  403 403 403 403 403",
    "comercial:oportunidad_adjunto_quitar":            "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_adjunto_quitar[ajena]":     "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_adjunto_subir":             "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_adjunto_subir[ajena]":      "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_desligar":                  "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_desligar[ajena]":           "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_editar":                    "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_editar[ajena]":             "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_ganar":                     "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_ganar[ajena]":              "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_ligar":                     "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_ligar[ajena]":              "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_ligar[cotizacion_ajena]":   "ok  ok  422 403 403 403 403",
    "comercial:oportunidad_mover":                     "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_mover[ajena]":              "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_perder":                    "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_perder[ajena]":             "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_reabrir":                   "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_reabrir[ajena]":            "ok  ok  404 403 403 403 403",
    "comercial:oportunidad_seguimiento":               "ok  ok  ok  403 403 403 403",
    "comercial:oportunidad_seguimiento[ajena]":        "ok  ok  404 403 403 403 403",
    "comercial:proxima_accion_eliminar":               "ok  ok  403 403 403 403 403",
    "comercial:resultado_eliminar":                    "ok  ok  403 403 403 403 403",
    # Levantamientos
    "comercial:levantamiento_archivo_quitar":          "ok  ok  ok  403 403 403 403",
    "comercial:levantamiento_archivo_quitar[ajeno]":   "ok  ok  404 403 403 403 403",
    "comercial:levantamiento_archivos":                "ok  ok  ok  403 403 403 403",
    "comercial:levantamiento_archivos[ajeno]":         "ok  ok  404 403 403 403 403",
    "comercial:levantamiento_enlace":                  "ok  ok  ok  403 403 403 403",
    "comercial:levantamiento_enlace[ajeno]":           "ok  ok  404 403 403 403 403",
    "comercial:levantamiento_estado":                  "ok  ok  ok  403 403 403 403",
    "comercial:levantamiento_estado[ajeno]":           "ok  ok  404 403 403 403 403",
    # Portal
    "comercial:solicitud_portal_visita":               "ok  ok  ok  403 403 403 403",
    "comercial:solicitud_portal_visita[ajena]":        "ok  ok  404 403 403 403 403",
    "comercial:solicitudes_portal_accion":             "ok  ok  ok  403 403 403 403",
    "comercial:solicitudes_portal_accion[ajena]":      "ok  ok  av  403 403 403 403",
    "portal:solicitar":                                "403 403 403 403 403 403 ok",
    # Compras
    "compras:orden_autorizar":                         "ok  ok  av  ok  403 403 403",
    "compras:orden_autorizar[ajena]":                  "ok  ok  404 ok  403 403 403",
    "compras:orden_calcular":                          "ok  ok  403 ok  403 403 403",
    "compras:orden_cancelar":                          "ok  ok  av  ok  403 403 403",
    "compras:factura_pagar":                           "ok  ok  403 ok  403 403 403",
    "compras:factura_cancelar":                        "ok  ok  403 ok  403 403 403",
    "compras:orden_cancelar[ajena]":                   "ok  ok  404 ok  403 403 403",
    "compras:orden_enviar":                            "ok  ok  av  ok  403 403 403",
    "compras:orden_enviar[ajena]":                     "ok  ok  404 ok  403 403 403",
    "compras:solicitar_minimos":                       "ok  ok  403 ok  403 403 403",
    "compras:solicitud_estado":                        "ok  ok  av  ok  403 403 403",
    "compras:solicitud_estado[ajena]":                 "ok  ok  404 ok  403 403 403",
    "compras:solicitud_urgente":                       "ok  ok  ok  ok  403 403 403",
    "compras:solicitud_urgente[ajena]":                "ok  ok  404 ok  403 403 403",
    # Usuarios. DECISIÓN ABIERTA: Administración entra a Usuarios; no toca cuentas de Dirección (roles.puede_gestionar).
    "configuracion:familia_eliminar":                  "ok  ok  403 403 403 403 403",
    "configuracion:solicitud_aprobar":                 "ok  403 403 403 403 403 403",
    "configuracion:solicitud_eliminar":                "ok  403 403 403 403 403 403",
    "configuracion:usuario_activo":                    "ok  ok  403 403 403 403 403",
    "configuracion:usuario_activo[direccion]":         "av  403 403 403 403 403 403",
    "configuracion:usuario_eliminar":                  "ok  ok  403 403 403 403 403",
    "configuracion:usuario_eliminar[direccion]":       "av  403 403 403 403 403 403",
    "configuracion:usuario_permisos":                  "ok  ok  403 403 403 403 403",
    "configuracion:usuario_permisos[direccion]":       "av  av  403 403 403 403 403",
    "configuracion:usuario_restablecer":               "ok  ok  403 403 403 403 403",
    "configuracion:usuario_restablecer[direccion]":    "ok  403 403 403 403 403 403",
    # Adjuntos: los cierra el arreglo en curso del módulo dueño. Las dudas son si quien solo ve el módulo dueño puede subir.
    "djangom_adjuntos:archivar":                       "ok  ok  ok  no  no  no  403",
    "djangom_adjuntos:archivar[proveedor]":            "ok  ok  no  ok  no  no  403",
    "djangom_adjuntos:reemplazar":                     "ok  ok  ok  no  no  no  403",
    "djangom_adjuntos:reemplazar[proveedor]":          "ok  ok  no  ok  no  no  403",
    "djangom_adjuntos:subir":                          "ok  ok  ok  no  no  no  403",
    "djangom_adjuntos:subir[proveedor]":               "ok  ok  no  ok  no  no  403",
    "djangom_adjuntos:subir[cotizacion_ajena]":        "ok  ok  no  no  no  no  403",
    "djangom_adjuntos:subir[oportunidad_ajena]":       "ok  ok  no  no  no  no  403",
    # Almacén sí: crea y opera remisiones, y ahí se cuelga la guía de envío o el acuse.
    "djangom_adjuntos:subir[remision_ajena]":          "ok  ok  no  no  ok  no  403",
    "djangom_adjuntos:archivar[oportunidad_ajena]":    "ok  ok  no  no  no  no  403",
    # Asistente: cada conversación es de su dueño.
    "djangom_asistente:aprobar":                       "av  av  av  av  av  403 403",
    "djangom_asistente:borrar":                        "ok  av  av  av  av  403 403",
    "djangom_asistente:enviar":                        "ok  ok  ok  ok  ok  403 403",
    "djangom_asistente:enviar[ajena]":                 "av  av  av  av  av  403 403",
    # Vistas guardadas: cada vista es de su dueño, aunque sea compartida.
    "djangom_vistas:borrar":                           "404 404 ok  404 404 404 404",
    "djangom_vistas:editar":                           "404 404 ok  404 404 404 404",
    "djangom_vistas:guardar":                          "ok  ok  ok  ok  404 404 404",
    # Finanzas
    "finanzas:comision_pagar":                         "ok  ok  403 403 403 403 403",
    "finanzas:comisiones_cerrar":                      "ok  ok  403 403 403 403 403",
    "finanzas:costo_cobro":                            "ok  ok  403 403 403 403 403",
    "finanzas:costo_confirmar":                        "ok  ok  403 403 403 403 403",
    "finanzas:costo_corregir":                         "ok  ok  403 403 403 403 403",
    # Actas de equipo
    "operacion:equipo_archivo":                        "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_archivo_quitar":                 "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_estado":                         "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_firma":                          "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_firma_borrar":                   "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_revision":                       "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_servicio":                       "ok  ok  ok  403 403 ok  403",
    "operacion:equipo_servicio_quitar":                "ok  ok  ok  403 403 ok  403",
    # OT. DECISIÓN ABIERTA: Ventas ve las OT ajenas (verlas no le deja actuar sobre ellas); Taller pide compras (ot_compra).
    "operacion:ot_acta":                               "ok  ok  ok  403 403 ok  403",
    "operacion:ot_cancelar":                           "ok  ok  403 403 403 403 403",
    "operacion:ot_compra":                             "ok  ok  403 403 403 ok  403",
    "operacion:ot_equipo_duplicar":                    "ok  ok  403 403 403 ok  403",
    "operacion:ot_equipo_guardar":                     "ok  ok  403 403 403 ok  403",
    "operacion:ot_equipo_nuevo":                       "ok  ok  403 403 403 ok  403",
    "operacion:ot_equipo_quitar":                      "ok  ok  403 403 403 ok  403",
    "operacion:ot_estado":                             "ok  ok  403 403 403 ok  403",
    "operacion:ot_faltante":                           "ok  ok  403 403 403 ok  403",
    "operacion:ot_faltante_atender":                   "ok  ok  ok  ok  403 ok  403",
    "operacion:ot_faltante_atender[ajena]":            "ok  ok  404 ok  403 ok  403",
    "operacion:ot_faltante_comprar":                   "ok  ok  403 ok  403 ok  403",
    "operacion:ot_foto":                               "ok  ok  403 403 403 ok  403",
    "operacion:ot_material":                           "ok  ok  403 403 403 ok  403",
    "operacion:ot_material_apartar":                   "ok  ok  403 403 403 ok  403",
    "operacion:ot_material_cancelar":                  "ok  ok  403 403 403 ok  403",
    "operacion:ot_material_surtir":                    "ok  ok  403 ok  ok  403 403",
    "operacion:ot_nota":                               "ok  ok  403 403 403 ok  403",
    "operacion:ot_terminar":                           "ok  ok  403 403 403 ok  403",
    # Remisiones
    "operacion:remision_cancelar":                     "ok  ok  404 403 404 403 403",
    "operacion:remision_cancelar[ajena]":              "ok  ok  404 403 404 403 403",
    "operacion:remision_devolver":                     "ok  ok  404 403 404 403 403",
    "operacion:remision_devolver[ajena]":              "ok  ok  404 403 404 403 403",
    "operacion:remision_facturar":                     "ok  ok  404 403 404 403 403",
    "operacion:remision_facturar[ajena]":              "ok  ok  404 403 404 403 403",
    "operacion:remision_firma_borrar":                 "ok  ok  ok  403 ok  403 403",
    "operacion:remision_firma_borrar[ajena]":          "ok  ok  404 403 ok  403 403",
    "operacion:remision_recibido":                     "ok  ok  ok  403 ok  403 403",
    "operacion:remision_recibido[ajena]":              "ok  ok  404 403 ok  403 403",
    "operacion:remision_salida":                       "ok  ok  404 403 ok  403 403",
    "operacion:remision_salida[ajena]":                "ok  ok  404 403 ok  403 403",
}  # fmt: skip

# Las que al primer rol con permiso no le escriben nada, y por qué.
SIN_ESCRITURA = {
    "cambiar_empresa": "solo guarda la empresa activa en la sesión de quien la cambia, y por eso no se limita por rol",
    "cambiar_fondo": "solo guarda el color de fondo de la propia cuenta, y por eso no se limita por rol",
    "cambiar_barra": "solo guarda si la barra lateral de la propia cuenta va fija, y por eso no se limita por rol",
    "cambiar_tema": "solo guarda si la propia cuenta usa el modo oscuro, y por eso no se limita por rol",
    "comercial:cotizacion_calcular": "recalcula la captura y no guarda",
    "compras:orden_calcular": "recalcula la captura y no guarda",
}


def _oc_autorizada(d, orden):
    compras.autorizar_oc(type(orden).objects.get(pk=orden.pk), d.dir)


def _bajo_minimo(d):
    Producto.objects.filter(pk=d.producto_minimo.pk).update(extra={LLAVE_MINIMO: "5"})


def _sin_red(*_args, **_kwargs):
    raise AssertionError("Una prueba de la matriz intentó salir a la red.")


def _recorrer(d) -> dict[tuple[str, str], Visto]:
    """Corre cada fila con cada rol y lo deshace. La cookie de mensajes se limpia: un aviso no debe pasar a la siguiente."""
    visto = {}
    parches = [mock.patch(f"{modulo}.html_a_pdf", _html_en_vez_de_pdf) for modulo in MODULOS_CON_PDF]
    parches += [mock.patch("reportes.urls_asistente.configurado", return_value=True),
                mock.patch.object(socket.socket, "connect", _sin_red)]  # fmt: skip
    for parche in parches:
        parche.start()
    try:
        for rol in ROLES:
            cliente = Client(raise_request_exception=False)
            cliente.force_login(d.usuarios[rol])
            for fila, accion in ACCIONES.items():
                visto[rol, fila] = _un_post(cliente, d, fila, accion)
    finally:
        for parche in parches:
            parche.stop()
    return visto


def _un_post(cliente, d, fila, accion) -> Visto:
    escrituras = _Escrituras()
    try:
        with transaction.atomic():
            if accion.antes:
                accion.antes(d)
            url = reverse(accion.ruta or fila, args=accion.args(d))
            with connection.execute_wrapper(escrituras):
                r = cliente.post(url, accion.cuerpo(d))
            pendientes = getattr(getattr(r, "wsgi_request", None), "_messages", None)
            avisos = tuple((m.level, str(m)) for m in getattr(pendientes, "_queued_messages", ()))
            raise _Deshacer
    except _Deshacer:
        pass
    cliente.cookies.pop("messages", None)
    return Visto(r.status_code, frozenset(escrituras.tablas), avisos)


def _sin_declarar_post(rutas, de_get, acciones, tabla) -> list[str]:
    """Rutas que ni la matriz de GET ni esta conocen, y filas sin su renglón de lo esperado."""
    faltan = [f"Ruta POST nueva sin declarar: «{nombre}». Agrégala a ACCIONES y a TABLA_POST con lo esperado por rol, y a "
              f"SOLO_POST en test_matriz_roles." for nombre in rutas if nombre not in de_get and nombre not in acciones]  # fmt: skip
    faltan += [f"Fila sin renglón: «{fila}». Agrégala a TABLA_POST." for fila in acciones if fila not in tabla]
    return faltan


class MatrizPost(Base):
    @classmethod
    def setUpTestData(cls):
        cls.d = SiembraPost()
        cls.visto = _recorrer(cls.d)

    def _esperado(self, rol, fila) -> str:
        return TABLA_POST[fila].split()[ROLES.index(rol)]

    def _casos(self):
        for fila in ACCIONES:
            for rol in ROLES:
                yield rol, fila, self._esperado(rol, fila), self.visto[rol, fila]

    def test_toda_ruta_post_esta_declarada(self):
        de_get = {fila.split("[")[0] for fila in TABLA}
        filas = {*ACCIONES, *(a.ruta for a in ACCIONES.values() if a.ruta)}
        faltan = _sin_declarar_post(rutas_del_proyecto(), de_get, filas, TABLA_POST)
        self.assertEqual(faltan, [], "\n" + "\n".join(faltan))
        self.assertEqual(sorted(SOLO_POST - filas), [])

    def test_una_ruta_sin_declarar_se_reporta_con_su_nombre(self):
        faltan = _sin_declarar_post(["comercial:nueva"], set(), {"comercial:fila"}, {})
        self.assertIn("«comercial:nueva»", faltan[0])
        self.assertIn("«comercial:fila»", faltan[-1])

    def test_las_tablas_no_declaran_de_mas(self):
        self.assertEqual(sorted(set(TABLA_POST) ^ set(ACCIONES)), [])
        rutas = rutas_del_proyecto()
        self.assertEqual([f for f, a in ACCIONES.items() if (a.ruta or f) not in rutas], [])
        self.assertEqual(sorted(set(SIN_ESCRITURA) - set(ACCIONES)), [])

    def test_lo_excluido_lleva_motivo(self):
        self.assertEqual(set(EXCLUIDAS), set(FUERA_DE_LA_MATRIZ))

    def test_cada_rol_recibe_lo_de_la_tabla(self):
        errores = []
        for rol, fila, esperado, visto in self._casos():
            if esperado == "ok" and visto.codigo in _NO_PASO:
                errores.append(f"{rol} en {fila}: tiene permiso y dio {visto.codigo}")
            elif esperado.isdigit() and visto.codigo != int(esperado):
                errores.append(f"{rol} en {fila}: dio {visto.codigo}, la tabla dice {esperado}")
            elif esperado == "av" and (visto.codigo != 302 or not any(n >= niveles.ERROR for n, _ in visto.avisos)):
                errores.append(f"{rol} en {fila}: debía volver con un aviso de error y dio {visto.codigo} {visto.avisos}")
        self.assertEqual(errores, [], "\n" + "\n".join(errores))

    def test_quien_no_tiene_permiso_deja_la_base_igual(self):
        errores = [f"{rol} en {fila} ({visto.codigo}) escribió en {sorted(visto.tablas)}"
                   for rol, fila, esperado, visto in self._casos()
                   if esperado not in ("ok", "no") and visto.tablas]  # fmt: skip
        self.assertEqual(errores, [], "\n" + "\n".join(errores))

    def test_cada_cuerpo_ejecuta_la_accion(self):
        """Si no, la fila no probaría nada: un rol sin permiso «no escribiría» igual por venir mal el cuerpo."""
        errores = []
        for fila in ACCIONES:
            rol = next((r for r in ROLES if self._esperado(r, fila) == "ok"), None)
            if rol and fila not in SIN_ESCRITURA and not self.visto[rol, fila].tablas:
                errores.append(f"{fila}: {rol} no escribió nada ({self.visto[rol, fila].codigo} {self.visto[rol, fila].avisos})")
        self.assertEqual(errores, [], "\n" + "\n".join(errores))

    def test_ventas_no_actua_sobre_lo_de_otro_vendedor(self):
        rutas = rutas_del_proyecto()
        familias = ("comercial:cotizacion_", "comercial:oportunidad_", "comercial:levantamiento_", "operacion:remision_", "compras:orden_")
        sobre_objeto = [n for n in SOLO_POST if n.startswith(familias) and rutas[n].pattern.converters]
        self.assertEqual([n for n in sobre_objeto if f"{n}[ajena]" not in ACCIONES and f"{n}[ajeno]" not in ACCIONES], [])
        for fila, accion in ACCIONES.items():
            if accion.ruta in sobre_objeto and fila.endswith(("[ajena]", "[ajeno]")):
                with self.subTest(fila):
                    self.assertEqual(self.visto["ventas", fila].codigo, 404)
                    self.assertEqual(self.visto["ventas", fila].tablas, frozenset())
                    self.assertTrue(self.visto["direccion", fila].tablas, "Dirección sí debía poder: la fila no prueba nada")

    def test_decisiones_abiertas(self):
        """DECISIÓN ABIERTA, como están hoy: Taller pide compras desde la OT y Administración entra a Usuarios."""
        self.assertEqual(self._esperado("taller", "operacion:ot_compra"), "ok")
        self.assertTrue(self.visto["taller", "operacion:ot_compra"].tablas)
        self.assertTrue(self.visto["administracion", "configuracion:usuario_activo"].tablas)

    def test_adjuntos_solo_con_el_modulo_del_dueno(self):
        errores = [f"{rol} en {fila}: dio {visto.codigo} y escribió en {sorted(visto.tablas)}"
                   for rol, fila, esperado, visto in self._casos()
                   if esperado == "no" and (visto.codigo not in (403, 404) or visto.tablas)]  # fmt: skip
        self.assertEqual(errores, [], "\n" + "\n".join(errores))
