"""Operación: órdenes de trabajo del taller, actas de entrega de equipos y remisiones.

La bitácora de una OT no es un modelo: las notas y los cambios de estado van a djangom.auditoria y las fotos a
djangom.adjuntos, sobre la OT (docs/arquitectura-datos.md).
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q, Sum
from django.utils import timezone

DINERO = {"max_digits": 14, "decimal_places": 2}
CUATRO = {"max_digits": 14, "decimal_places": 4}
MEDIDA = {"max_digits": 10, "decimal_places": 2, "null": True, "blank": True}
MONEDAS = [("MXN", "MXN"), ("USD", "USD"), ("EUR", "EUR")]
CERO = Decimal("0")


def _usuario(**extra):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", **extra
    )


# Órdenes de trabajo


class TipoOT(models.TextChoices):
    ENSAMBLE = "ensamble", "Ensamble"
    REPARACION = "reparacion", "Reparación"
    FABRICACION = "fabricacion", "Fabricación / maquinado"
    OTRO = "otro", "Otro servicio"


# Las que no son de bombas (flechas, piezas maquinadas, otros servicios): cada renglón describe una pieza con su
# cantidad, material y plano o medidas; no lleva bomba ni motor y al terminar no exige serie por pieza ni acta.
TIPOS_POR_PIEZA = (TipoOT.FABRICACION, TipoOT.OTRO)


class Prioridad(models.TextChoices):
    NORMAL = "normal", "Normal"
    URGENTE = "urgente", "Urgente"


class EstadoOT(models.TextChoices):
    ABIERTA = "abierta", "Abierta"
    EN_PROCESO = "en_proceso", "En proceso"
    ESPERANDO_MATERIAL = "esperando_material", "Esperando material"
    TERMINADA = "terminada", "Terminada"
    ENTREGADA = "entregada", "Entregada"
    CERRADA = "cerrada", "Cerrada"
    CANCELADA = "cancelada", "Cancelada"


EO = EstadoOT
# «terminada» solo la pone servicios.terminar_ot (descarga material); cancelar exige motivo y libera apartados.
TRANSICIONES_OT = {
    EO.ABIERTA: {EO.EN_PROCESO, EO.ESPERANDO_MATERIAL, EO.CANCELADA},
    EO.EN_PROCESO: {EO.ESPERANDO_MATERIAL, EO.TERMINADA, EO.CANCELADA},
    EO.ESPERANDO_MATERIAL: {EO.EN_PROCESO, EO.TERMINADA, EO.CANCELADA},
    EO.TERMINADA: {EO.ENTREGADA, EO.CERRADA},
    EO.ENTREGADA: {EO.CERRADA},
    EO.CERRADA: set(),
    EO.CANCELADA: set(),
}
OT_ABIERTAS = [EO.ABIERTA, EO.EN_PROCESO, EO.ESPERANDO_MATERIAL]
OT_BLOQUEADAS = [EO.TERMINADA, EO.ENTREGADA, EO.CERRADA, EO.CANCELADA]


class OrdenTrabajo(models.Model):
    folio = models.CharField(max_length=30, unique=True, editable=False)
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="ordenes_trabajo", verbose_name="razón social"
    )
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="ordenes_trabajo"
    )
    cotizacion = models.ForeignKey(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="ordenes_trabajo",
        verbose_name="cotización",
    )  # fmt: skip
    oc_cliente = models.CharField("OC del cliente", max_length=60, blank=True)
    # Lo que ve quien no ve clientes (Taller, Almacén) en lugar del nombre del cliente: se captura a mano.
    referencia = models.CharField(
        "referencia", max_length=80, blank=True,
        help_text="La ven Taller y Almacén en lugar del cliente. Vacía, se les muestra el folio de la orden.",
    )  # fmt: skip
    vendedor = _usuario()
    asignado_a = _usuario(verbose_name="asignada a")
    tipo = models.CharField(max_length=12, choices=TipoOT.choices, default=TipoOT.ENSAMBLE)
    prioridad = models.CharField(max_length=8, choices=Prioridad.choices, default=Prioridad.NORMAL)
    estado = models.CharField(max_length=20, choices=EstadoOT.choices, default=EO.ABIERTA, db_index=True)
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    fecha_compromiso = models.DateField("fecha compromiso", null=True, blank=True)
    descripcion = models.TextField("trabajo solicitado")
    observaciones = models.TextField("observaciones generales", blank=True)
    terminada_en = models.DateTimeField(null=True, blank=True, editable=False)
    entregada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cerrada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cerrada_por = _usuario(editable=False)
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_por = _usuario(editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    creado_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fecha", "-folio"]
        verbose_name = "orden de trabajo"
        verbose_name_plural = "órdenes de trabajo"
        indexes = [models.Index(fields=["razon_social", "estado"], name="operacion_ot_razon_estado")]

    def __str__(self):
        return self.folio

    @property
    def bloqueada(self) -> bool:
        return self.estado in OT_BLOQUEADAS

    @property
    def por_pieza(self) -> bool:
        """Fabricación o maquinado y otros servicios: sus renglones son piezas, no bombas (TIPOS_POR_PIEZA)."""
        return self.tipo in TIPOS_POR_PIEZA

    @property
    def nombre_renglon(self) -> str:
        return "Pieza" if self.por_pieza else "Equipo"

    @property
    def cantidad(self) -> int:
        """Equipos de la OT, calculado (el original lo guardaba y se desfasaba)."""
        return self.equipos.aggregate(n=Sum("cantidad"))["n"] or 0

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES_OT.get(self.estado, set())

    def semaforo(self) -> tuple[str, str]:
        """(clave, etiqueta) del material: sin_material, verde, ambar o rojo."""
        materiales = [m for m in self.materiales.all() if m.estado != EstadoMaterial.CANCELADO]
        if not materiales:
            return "sin_material", "Sin material"
        faltan = [m for m in materiales if m.estado not in (EstadoMaterial.APARTADO, EstadoMaterial.SURTIDO)]
        if not faltan:
            return "verde", "Listo para taller"
        if all(m.estado == EstadoMaterial.REQUIERE_COMPRA for m in faltan):
            return "ambar", "Material pedido"
        return "rojo", "Falta material"


class EquipoOT(models.Model):
    """Un renglón del formato del taller: un equipo (o varios iguales) a ensamblar o reparar o, en una OT por pieza
    (OrdenTrabajo.por_pieza), una pieza a fabricar o el trabajo de otro servicio."""

    orden_trabajo = models.ForeignKey(OrdenTrabajo, on_delete=models.CASCADE, related_name="equipos")
    orden = models.PositiveSmallIntegerField(default=1)
    cantidad = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    es_reparacion = models.BooleanField("reparación", default=False)
    pieza = models.CharField(
        "pieza o trabajo", max_length=200, blank=True,
        help_text="Qué se fabrica o qué servicio se hace (p. ej. «Flecha de 1½ in para agitador»).",
    )  # fmt: skip
    material = models.CharField(max_length=120, blank=True)
    plano_medidas = models.TextField(
        "plano o medidas", blank=True,
        help_text="Medidas, tolerancias o número de plano; la imagen del plano va en las fotos de la OT.",
    )  # fmt: skip
    bomba = models.CharField(max_length=160, blank=True)
    recorte = models.CharField("recorte de impulsor", max_length=60, blank=True)
    motor = models.CharField("motor o motorreductor", max_length=160, blank=True)
    sello = models.CharField(max_length=120, blank=True)
    cople = models.CharField("cople (tamaño y tipo)", max_length=120, blank=True)
    base = models.CharField(max_length=120, blank=True)
    guarda = models.CharField(max_length=120, blank=True)
    color_pintura = models.CharField("color de pintura", max_length=60, blank=True)
    adicionales = models.CharField(max_length=200, blank=True)
    solera_calzas = models.CharField("solera o calzas", max_length=200, blank=True)
    trabajos_especiales = models.TextField("trabajos especiales", blank=True)
    observaciones = models.TextField(blank=True)
    numeros_serie = models.JSONField("números de serie", default=list, blank=True)
    dim_bomba_largo = models.DecimalField(**MEDIDA)
    dim_bomba_ancho = models.DecimalField(**MEDIDA)
    dim_bomba_alto = models.DecimalField(**MEDIDA)
    dim_bomba_flecha = models.DecimalField(**MEDIDA)
    dim_motor_largo = models.DecimalField(**MEDIDA)
    dim_motor_ancho = models.DecimalField(**MEDIDA)
    dim_motor_alto = models.DecimalField(**MEDIDA)
    dim_motor_flecha = models.DecimalField(**MEDIDA)
    base_1_largo = models.DecimalField(**MEDIDA)
    base_1_ancho = models.DecimalField(**MEDIDA)
    base_1_alto = models.DecimalField(**MEDIDA)
    base_1_material = models.CharField("base 1: material o calibre", max_length=60, blank=True)
    base_2_largo = models.DecimalField(**MEDIDA)
    base_2_ancho = models.DecimalField(**MEDIDA)
    base_2_alto = models.DecimalField(**MEDIDA)
    base_2_material = models.CharField("base 2: material o calibre", max_length=60, blank=True)

    class Meta:
        ordering = ["orden_trabajo", "orden", "pk"]
        verbose_name = "equipo de la OT"
        verbose_name_plural = "equipos de la OT"

    def __str__(self):
        return f"{self.orden_trabajo} · equipo {self.orden}"


class EstadoMaterial(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    APARTADO = "apartado", "Apartado"
    SURTIDO = "surtido", "Surtido"
    REQUIERE_COMPRA = "requiere_compra", "Por comprar"
    CANCELADO = "cancelado", "Cancelado"


class MaterialOT(models.Model):
    """Material que necesita la OT. Su apartado es `almacen.Apartado.material_ot` y su solicitud de compra
    `abasto.PartidaSolicitud.material_ot`. No se borra: un renglón que sobra se cancela (y libera su apartado)."""

    orden_trabajo = models.ForeignKey(OrdenTrabajo, on_delete=models.CASCADE, related_name="materiales")
    equipo = models.ForeignKey(EquipoOT, null=True, blank=True, on_delete=models.SET_NULL, related_name="materiales")
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    descripcion = models.CharField("descripción", max_length=300)
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    estado = models.CharField(max_length=16, choices=EstadoMaterial.choices, default=EstadoMaterial.PENDIENTE)
    componente = models.ForeignKey(
        "comercial.Componente", null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+",
        help_text="De dónde salió, si vino de un acoplamiento: su costo capturado llega a la orden de compra.",
    )  # fmt: skip
    solicitado_almacen_en = models.DateTimeField("solicitado al almacén el", null=True, blank=True)
    solicitado_almacen_por = _usuario()
    creado_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["orden_trabajo", "pk"]
        verbose_name = "material de OT"
        verbose_name_plural = "materiales de OT"
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="operacion_material_cantidad")]

    def __str__(self):
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"

    @property
    def libre(self) -> bool:
        return self.producto_id is None


class TipoFaltante(models.TextChoices):
    BASE = "base", "Base"
    SELLO = "sello", "Sello"
    COPLE = "cople", "Cople"
    OTRO = "otro", "Otro"


class EstadoFaltante(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    ATENDIDO = "atendido", "Atendido"


class FaltanteOT(models.Model):
    """Lo que el taller reporta que le falta con «Falta material» (texto libre: aún no es material del catálogo).
    Sale en los pendientes del vendedor de la OT y de Compras hasta que se atiende: al volver la OT a proceso, al
    terminarla o cancelarla, o a mano. Compras lo convierte en solicitud de compra con `servicios_faltantes`."""

    orden_trabajo = models.ForeignKey(OrdenTrabajo, on_delete=models.CASCADE, related_name="faltantes")
    estado = models.CharField(max_length=10, choices=EstadoFaltante.choices, default=EstadoFaltante.PENDIENTE,
                              db_index=True)  # fmt: skip
    nota = models.CharField(max_length=500, blank=True)
    solicitud = models.ForeignKey(
        "abasto.SolicitudCompra", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="solicitud de compra",
    )  # fmt: skip
    reportado_por = _usuario(editable=False)
    reportado_en = models.DateTimeField(default=timezone.now, editable=False)
    atendido_por = _usuario(editable=False)
    atendido_en = models.DateTimeField(null=True, blank=True, editable=False)
    resolucion = models.CharField("resolución", max_length=300, blank=True)

    class Meta:
        ordering = ["-reportado_en", "-pk"]
        verbose_name = "faltante de OT"
        verbose_name_plural = "faltantes de OT"

    def __str__(self):
        return "; ".join(str(p) for p in self.partidas.all())

    @property
    def pendiente(self) -> bool:
        return self.estado == EstadoFaltante.PENDIENTE


class PartidaFaltante(models.Model):
    faltante = models.ForeignKey(FaltanteOT, on_delete=models.CASCADE, related_name="partidas")
    tipo = models.CharField(max_length=8, choices=TipoFaltante.choices, default=TipoFaltante.OTRO)
    descripcion = models.CharField("qué falta", max_length=300)
    cantidad = models.DecimalField(null=True, blank=True, validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)

    class Meta:
        ordering = ["faltante", "pk"]
        verbose_name = "partida de faltante"
        verbose_name_plural = "partidas de faltante"

    def __str__(self):
        cantidad = f" ({self.cantidad.normalize():f})" if self.cantidad else ""
        return f"{self.get_tipo_display()}: {self.descripcion}{cantidad}"


# Equipos entregados (acta de nacimiento)


class EstadoActa(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    VALIDADO = "validado", "Validado"
    ENTREGADO = "entregado", "Entregado"


TRANSICIONES_ACTA = {
    EstadoActa.BORRADOR: {EstadoActa.VALIDADO, EstadoActa.ENTREGADO},
    EstadoActa.VALIDADO: {EstadoActa.BORRADOR, EstadoActa.ENTREGADO},
    EstadoActa.ENTREGADO: set(),
}

BANDERAS_VALIDACION = (
    ("equipo_revisado_fisicamente", "Equipo revisado físicamente"),
    ("datos_placa_capturados", "Datos de placa capturados"),
    ("sello_elastomeros_confirmados", "Sello y elastómeros confirmados"),
    ("motor_voltaje_confirmados", "Motor y voltaje confirmados"),
    ("base_cople_guarda_confirmados", "Base, cople y guarda confirmados"),
    ("fotos_cargadas", "Fotos cargadas"),
    ("remision_generada", "Remisión generada"),
    ("configuracion_final_registrada", "Configuración final registrada"),
    ("listo_para_entrega", "Listo para entrega"),
)


class Equipo(models.Model):
    """Acta de nacimiento: con qué configuración exacta salió un equipo y a quién. Una por equipo de la OT (el original
    hacía una sola por OT). Entregada no se edita: una corrección es una revisión nueva (`rev`)."""

    folio = models.CharField("folio del acta", max_length=30, unique=True, editable=False)
    rev = models.PositiveSmallIntegerField("revisión", default=1)
    fecha = models.DateField(default=timezone.localdate)
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="equipos", verbose_name="razón social"
    )
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="equipos"
    )
    vendedor = _usuario()
    orden_trabajo = models.ForeignKey(
        OrdenTrabajo, null=True, blank=True, on_delete=models.PROTECT, related_name="actas"
    )
    equipo_ot = models.ForeignKey(
        EquipoOT, null=True, blank=True, on_delete=models.SET_NULL, related_name="actas", verbose_name="equipo de la OT"
    )
    estado = models.CharField(max_length=10, choices=EstadoActa.choices, default=EstadoActa.BORRADOR, db_index=True)
    planta_area = models.CharField("planta o área", max_length=160, blank=True)
    proyecto_aplicacion = models.CharField("proyecto o aplicación", max_length=200, blank=True)
    oc_cliente = models.CharField("OC del cliente", max_length=60, blank=True)
    remision = models.ForeignKey(
        "operacion.Remision", null=True, blank=True, on_delete=models.SET_NULL, related_name="actas",
        verbose_name="remisión",
    )  # fmt: skip
    factura = models.CharField(max_length=60, blank=True)
    fecha_entrega = models.DateField("fecha de entrega", null=True, blank=True)
    cantidad_equipos = models.PositiveSmallIntegerField("cantidad de equipos", default=1)
    marca = models.CharField(max_length=80, blank=True)
    modelo = models.CharField(max_length=120, blank=True)
    tipo_bomba = models.CharField(
        "tipo de bomba", max_length=24, blank=True,
        choices=[("centrifuga", "Centrífuga"), ("desplazamiento_positivo", "Desplazamiento positivo"),
                 ("lobulos", "Lóbulos"), ("diafragma", "Diafragma"), ("otra", "Otra")],
    )  # fmt: skip
    tipo_bomba_otra = models.CharField("otro tipo de bomba", max_length=80, blank=True)
    conexiones = models.CharField(max_length=120, blank=True)
    material_cuerpo = models.CharField("material del cuerpo", max_length=80, blank=True)
    elastomeros = models.CharField("elastómeros", max_length=80, blank=True)
    tipo_sello = models.CharField("tipo de sello", max_length=80, blank=True)
    material_sello = models.CharField("material del sello", max_length=80, blank=True)
    motor_hp_kw = models.CharField("motor HP/kW", max_length=40, blank=True)
    motor_rpm = models.CharField("RPM", max_length=20, blank=True)
    motor_voltaje = models.CharField("voltaje", max_length=40, blank=True)
    motor_frame = models.CharField("frame", max_length=40, blank=True)
    incluye_vfd = models.BooleanField("incluye variador", default=False)
    vfd_marca_modelo = models.CharField("variador: marca y modelo", max_length=120, blank=True)
    ubicacion_en_cliente = models.CharField("ubicación en planta", max_length=160, blank=True)
    fluido_declarado = models.CharField("fluido", max_length=160, blank=True)
    temperatura_operacion = models.CharField("temperatura", max_length=60, blank=True)
    flujo_considerado = models.CharField("flujo", max_length=60, blank=True)
    presion_considerada = models.CharField("presión", max_length=60, blank=True)
    viscosidad_considerada = models.CharField("viscosidad", max_length=60, blank=True)
    densidad_gravedad = models.CharField("densidad o gravedad", max_length=60, blank=True)
    contenido_solidos = models.CharField(
        "contenido de sólidos", max_length=12, default="no_declarado",
        choices=[("no_declarado", "No declarado"), ("no_contiene", "No contiene"), ("si_contiene", "Sí contiene")],
    )  # fmt: skip
    solidos_detalle = models.CharField("detalle de sólidos", max_length=200, blank=True)
    caracteristicas_especiales = models.JSONField("características especiales", default=list, blank=True)
    alcance_suministro = models.JSONField("alcance del suministro", default=list, blank=True)
    accesorios_comentarios = models.TextField("accesorios y comentarios", blank=True)
    tiene_base = models.BooleanField("lleva base", default=False)
    base_tipo_material = models.CharField("base: tipo y material", max_length=120, blank=True)
    tiene_cople = models.BooleanField("lleva cople", default=False)
    cople_tipo = models.CharField("tipo de cople", max_length=120, blank=True)
    tiene_guarda = models.BooleanField("lleva guarda", default=False)
    guarda_material = models.CharField("material de la guarda", max_length=120, blank=True)
    color_pintura = models.CharField("color de pintura", max_length=60, blank=True)
    recorte_impulsor_aplica = models.BooleanField("aplica recorte de impulsor", default=False)
    recorte_impulsor_detalle = models.CharField("detalle del recorte", max_length=120, blank=True)
    modificaciones_especiales = models.TextField("modificaciones especiales", blank=True)
    alineacion_ensamble_revisado = models.BooleanField("alineación y ensamble revisados", default=False)
    alineacion_observaciones = models.TextField("observaciones de alineación", blank=True)
    prueba_revision_realizada = models.BooleanField("prueba o revisión realizada", default=False)
    prueba_observaciones = models.TextField("observaciones de la prueba", blank=True)
    equipo_revisado_fisicamente = models.BooleanField(default=False)
    datos_placa_capturados = models.BooleanField(default=False)
    sello_elastomeros_confirmados = models.BooleanField(default=False)
    motor_voltaje_confirmados = models.BooleanField(default=False)
    base_cople_guarda_confirmados = models.BooleanField(default=False)
    fotos_cargadas = models.BooleanField(default=False)
    remision_generada = models.BooleanField(default=False)
    configuracion_final_registrada = models.BooleanField(default=False)
    listo_para_entrega = models.BooleanField(default=False)
    observaciones_internas = models.TextField("observaciones internas", blank=True)
    estado_recepcion = models.CharField(
        "estado de recepción", max_length=20, blank=True,
        choices=[("adecuado", "Adecuado"), ("con_observaciones", "Con observaciones")],
    )  # fmt: skip
    observaciones_cliente = models.TextField("observaciones del cliente", blank=True)
    firma_proveedor = models.ImageField("firma de la razón social", upload_to="firmas/equipos/", blank=True)
    firma_proveedor_nombre = models.CharField(max_length=160, blank=True)
    firma_proveedor_cargo = models.CharField(max_length=120, blank=True)
    firma_proveedor_fecha = models.DateTimeField(null=True, blank=True)
    firma_cliente = models.ImageField("firma del cliente", upload_to="firmas/equipos/", blank=True)
    firma_cliente_nombre = models.CharField(max_length=160, blank=True)
    firma_cliente_cargo = models.CharField(max_length=120, blank=True)
    firma_cliente_fecha = models.DateTimeField(null=True, blank=True)
    validado_por = _usuario(editable=False)
    validado_fecha = models.DateField(null=True, blank=True, editable=False)
    entregado_en = models.DateTimeField(null=True, blank=True, editable=False)
    creado_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "acta de equipo"
        verbose_name_plural = "actas de equipo"

    def __str__(self):
        return self.folio

    def series_de(self, componente: str = "bomba") -> list[str]:
        """Las series de un componente, pieza por pieza (SerieEquipo): con prefetch de `series`, sin consultas."""
        return [getattr(s, componente) for s in self.series.all() if getattr(s, componente)]

    @property
    def series_bomba(self) -> str:
        return ", ".join(self.series_de("bomba"))

    def faltantes_para_entregar(self) -> list[str]:
        faltan = [etiqueta for campo, etiqueta in BANDERAS_VALIDACION if not getattr(self, campo)]
        if not (self.firma_proveedor and self.firma_proveedor_nombre):
            faltan.append("Firma de la razón social")
        if not (self.firma_cliente and self.firma_cliente_nombre):
            faltan.append("Firma del cliente")
        if not self.cliente_id:
            faltan.append("Cliente")
        return faltan


class SerieEquipo(models.Model):
    """Una pieza del acta con sus números de serie (antes, cuatro textos del acta: con varias piezas se unían con
    comas y se cortaban a 80 caracteres). La remisión con que salió liga la serie con su factura (Remision.factura)."""

    acta = models.ForeignKey(Equipo, on_delete=models.CASCADE, related_name="series")
    orden = models.PositiveSmallIntegerField("pieza", default=1)
    bomba = models.CharField("serie de la bomba", max_length=80, blank=True, db_index=True)
    motor = models.CharField("serie del motor", max_length=80, blank=True, db_index=True)
    reductor = models.CharField("serie del reductor", max_length=80, blank=True, db_index=True)
    variador = models.CharField("serie del variador", max_length=80, blank=True, db_index=True)
    remision = models.ForeignKey(
        "operacion.Remision", null=True, blank=True, on_delete=models.SET_NULL, related_name="series",
        verbose_name="remisión",
    )  # fmt: skip

    class Meta:
        ordering = ["acta", "orden", "pk"]
        verbose_name = "serie de equipo"
        verbose_name_plural = "series de equipo"

    def __str__(self):
        return " · ".join(f"{t} {v}" for t, v in self.numeros()) or f"Pieza {self.orden}"

    def numeros(self) -> list[tuple[str, str]]:
        """[(componente, serie)] de lo capturado: bomba, motor, reductor y variador."""
        return [(t, v) for t, v in (("Bomba", self.bomba), ("Motor", self.motor), ("Reductor", self.reductor),
                                    ("Variador", self.variador)) if v]  # fmt: skip


COMPONENTES_SERIE = ("bomba", "motor", "reductor", "variador")


class ServicioEquipo(models.Model):
    """Historial de lo que se le hizo a un equipo entregado."""

    equipo = models.ForeignKey(Equipo, on_delete=models.CASCADE, related_name="servicios")
    fecha = models.DateField(default=timezone.localdate)
    tipo = models.CharField(
        max_length=14, default="mantenimiento",
        choices=[("reparacion", "Reparación"), ("mantenimiento", "Mantenimiento"), ("refaccion", "Refacción"),
                 ("revision", "Revisión")],
    )  # fmt: skip
    descripcion = models.TextField("qué se hizo")
    tecnico = models.CharField("técnico", max_length=120, blank=True)
    notas = models.TextField(blank=True)
    orden_trabajo = models.ForeignKey(
        OrdenTrabajo, null=True, blank=True, on_delete=models.SET_NULL, related_name="servicios_equipo"
    )
    creado_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "servicio de equipo"
        verbose_name_plural = "servicios de equipo"

    def __str__(self):
        return f"{self.equipo} · {self.get_tipo_display()} {self.fecha}"


# Remisiones


class TipoRemision(models.TextChoices):
    VENTA = "venta", "Venta"
    PRESTAMO = "prestamo", "Préstamo"
    PRUEBA = "prueba", "Prueba"
    TRASLADO = "traslado", "Traslado"


CON_DEVOLUCION = (TipoRemision.PRESTAMO, TipoRemision.PRUEBA)


class EstadoRemision(models.TextChoices):
    ABIERTA = "abierta", "Abierta"
    FACTURADA = "facturada", "Facturada"
    DEVUELTA = "devuelta", "Devuelta"
    VENCIDA = "vencida", "Vencida"
    CANCELADA = "cancelada", "Cancelada"


R = EstadoRemision
TRANSICIONES_REMISION = {
    R.ABIERTA: {R.FACTURADA, R.DEVUELTA, R.CANCELADA, R.VENCIDA},
    R.VENCIDA: {R.FACTURADA, R.DEVUELTA, R.CANCELADA},
    R.FACTURADA: set(),
    R.DEVUELTA: set(),
    R.CANCELADA: set(),
}
REMISION_ACTIVA = [R.ABIERTA, R.VENCIDA]


def salidas_pendientes(qs):
    """Remisiones que esperan al almacén: activas, sin salida confirmada y con algo que descontar del inventario."""
    return qs.filter(estado__in=REMISION_ACTIVA, salida_confirmada_en__isnull=True,
                     partidas__producto__inventariable=True).distinct()  # fmt: skip


class Remision(models.Model):
    """Entrega de material al cliente: venta, préstamo, prueba o traslado. Al guardarse aparta el material de cada
    partida con producto; la salida de almacén la confirma el almacén (o la factura). Los montos los escribe
    `servicios` con `nucleo.montos.montos`."""

    folio = models.CharField(max_length=30, unique=True, editable=False)
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="remisiones", verbose_name="razón social"
    )
    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="remisiones")
    cotizacion = models.ForeignKey(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="remisiones",
        verbose_name="cotización",
    )  # fmt: skip
    orden_trabajo = models.ForeignKey(
        OrdenTrabajo, null=True, blank=True, on_delete=models.PROTECT, related_name="remisiones"
    )
    vendedor = _usuario()
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    tipo = models.CharField(max_length=10, choices=TipoRemision.choices, default=TipoRemision.VENTA)
    estado = models.CharField(max_length=10, choices=EstadoRemision.choices, default=R.ABIERTA, db_index=True)
    fecha_limite_devolucion = models.DateField("límite de devolución", null=True, blank=True)
    oc_cliente = models.CharField("OC del cliente", max_length=60, blank=True)
    factura = models.CharField("factura", max_length=60, blank=True, editable=False)
    direccion_entrega = models.ForeignKey(
        "djangom_contactos.Direccion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="dirección de entrega",
    )  # fmt: skip
    entregar_en = models.CharField("entregar en", max_length=400, blank=True)
    moneda = models.CharField(max_length=3, choices=MONEDAS, default="MXN")
    tipo_cambio = models.DecimalField("tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"))
    mostrar_precios = models.BooleanField("mostrar precios", default=True)
    aplica_iva = models.BooleanField("aplica IVA", default=True)
    tasa_iva = models.DecimalField("tasa de IVA (%)", max_digits=5, decimal_places=2, default=Decimal("16"))
    subtotal = models.DecimalField(default=CERO, editable=False, **DINERO)
    iva = models.DecimalField("IVA", default=CERO, editable=False, **DINERO)
    total = models.DecimalField(default=CERO, editable=False, **DINERO)
    observaciones = models.TextField(blank=True)
    firma = models.ImageField("firma de quien recibe", upload_to="firmas/remisiones/", blank=True)
    firma_fecha = models.DateTimeField(null=True, blank=True)
    recibido_por = models.CharField("recibió", max_length=160, blank=True)
    salida_confirmada_en = models.DateTimeField(null=True, blank=True, editable=False)
    salida_confirmada_por = _usuario(editable=False)
    facturada_en = models.DateTimeField(null=True, blank=True, editable=False)
    devuelta_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    creado_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fecha", "-folio"]
        verbose_name = "remisión"
        verbose_name_plural = "remisiones"
        indexes = [models.Index(fields=["razon_social", "estado"], name="operacion_rem_razon_estado")]
        constraints = [
            models.CheckConstraint(
                condition=~Q(tipo__in=["prestamo", "prueba"]) | Q(fecha_limite_devolucion__isnull=False),
                name="operacion_remision_limite_devolucion",
            ),
            models.CheckConstraint(condition=Q(tipo_cambio__gt=0), name="operacion_remision_tipo_cambio"),
        ]

    def __str__(self):
        return self.folio

    @property
    def activa(self) -> bool:
        return self.estado in REMISION_ACTIVA

    @property
    def editable(self) -> bool:
        """Se corrige mientras esté abierta y sin salida de almacén (el original no dejaba corregir nada)."""
        return self.estado == R.ABIERTA and self.salida_confirmada_en is None

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES_REMISION.get(self.estado, set())


class PartidaRemision(models.Model):
    remision = models.ForeignKey(Remision, on_delete=models.CASCADE, related_name="partidas")
    orden = models.PositiveSmallIntegerField(default=0)
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    partida_venta = models.ForeignKey(
        "djangom_ventas.PartidaVenta", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="partida de la cotización",
    )  # fmt: skip
    codigo = models.CharField("código", max_length=40, blank=True)
    descripcion = models.TextField("descripción")
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    precio_unitario = models.DecimalField("precio unitario", default=CERO, validators=[MinValueValidator(0)], **CUATRO)
    importe = models.DecimalField(default=CERO, editable=False, **DINERO)
    cantidad_devuelta = models.DecimalField("cantidad devuelta", default=CERO, editable=False, **CUATRO)
    # Los equipos que salen en esta partida: liga su pieza del acta (SerieEquipo) con la remisión y su factura.
    numeros_serie = models.JSONField("números de serie", default=list, blank=True)

    class Meta:
        ordering = ["remision", "orden", "pk"]
        verbose_name = "partida de remisión"
        verbose_name_plural = "partidas de remisión"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="operacion_partida_remision_cantidad"),
            models.CheckConstraint(
                condition=Q(cantidad_devuelta__gte=0) & Q(cantidad_devuelta__lte=models.F("cantidad")),
                name="operacion_partida_remision_devuelta",
            ),
        ]

    def __str__(self):
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"

    @property
    def pendiente_devolver(self) -> Decimal:
        return self.cantidad - self.cantidad_devuelta


# Base instalada del cliente


class EquipoInstalado(models.Model):
    """Un equipo que ya opera en el cliente, lo haya vendido COEBSA o no: la base instalada a la que se le ofrece
    servicio y refacciones. No es un acta (Equipo): sin folio, razón social ni flujo de entrega. Las fotos quedan en
    `base-instalada/`, que nucleo.media no publica al portal (son de la planta del cliente)."""

    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="equipos_instalados"
    )
    marca = models.CharField(max_length=80, blank=True)
    modelo = models.CharField(max_length=120, blank=True)
    numero_serie = models.CharField("número de serie", max_length=80, blank=True, db_index=True)
    area = models.CharField("área o proceso", max_length=160, blank=True)
    foto_placa = models.ImageField("foto de la placa", upload_to="base-instalada/placas/", blank=True)
    foto_equipo = models.ImageField("foto del equipo", upload_to="base-instalada/equipos/", blank=True)
    notas = models.TextField(blank=True)
    levantamiento = models.ForeignKey(
        "comercial.Levantamiento", null=True, blank=True, on_delete=models.SET_NULL, related_name="equipos_instalados",
        editable=False,
    )  # fmt: skip
    creado_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cliente", "marca", "modelo", "pk"]
        verbose_name = "equipo instalado"
        verbose_name_plural = "base instalada"

    def __str__(self):
        nombre = " ".join(x for x in (self.marca, self.modelo) if x) or "Equipo"
        return f"{nombre} · serie {self.numero_serie}" if self.numero_serie else nombre
