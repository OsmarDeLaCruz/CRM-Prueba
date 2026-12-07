"""Comercial: extensiones de embudo, ventas y contactos de djangoM, levantamientos y portal de clientes.

Lo que djangoM ya trae no se repite aquí (ver docs/arquitectura-datos.md): la oportunidad es
`djangom_embudo.Oportunidad`, la cotización es `djangom_ventas.Venta` y el cliente `djangom_contactos.Contacto`.
Estos modelos solo agregan lo que COEBSA necesita encima, por OneToOne.
"""

import re
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

DINERO = {"max_digits": 14, "decimal_places": 2}
CUATRO = {"max_digits": 14, "decimal_places": 4}
MONEDAS = [("MXN", "MXN"), ("USD", "USD"), ("EUR", "EUR")]
CERO = Decimal("0")


# Oportunidades


class CategoriaForecast(models.TextChoices):
    COMPROMETIDO = "comprometido", "Comprometido"
    COMPROMETIDO_RIESGO = "comprometido_riesgo", "Comprometido con riesgo"
    POTENCIAL = "potencial", "Potencial"
    OMITIDO = "omitido", "Omitido"


DESCRIPCION_FORECAST = {
    CategoriaForecast.COMPROMETIDO: "El vendedor responde por ella en el mes: hay orden de compra a la vista.",
    CategoriaForecast.COMPROMETIDO_RIESGO: "Se espera cerrar, pero depende de un tercero: presupuesto, entrega o "
    "autorización del cliente.",
    CategoriaForecast.POTENCIAL: "Hay interés real pero todavía no hay compromiso de compra.",
    CategoriaForecast.OMITIDO: "Se sigue trabajando, pero no cuenta para el pronóstico.",
}


class Disponibilidad(models.TextChoices):
    EN_ALMACEN = "en_almacen", "En almacén"
    REQUIERE_COMPRA = "requiere_compra", "Requiere compra"
    PARCIAL = "parcial", "Parcial"


class FichaOportunidad(models.Model):
    """Lo de COEBSA sobre una oportunidad del embudo. La probabilidad propia, el monto y la moneda viven en la
    oportunidad de djangoM."""

    oportunidad = models.OneToOneField(
        "djangom_embudo.Oportunidad", on_delete=models.CASCADE, related_name="ficha", primary_key=True
    )
    razon_social = models.ForeignKey("nucleo.RazonSocial", on_delete=models.PROTECT, related_name="+")
    categoria_forecast = models.CharField(
        "categoría de forecast", max_length=20, choices=CategoriaForecast.choices, default=CategoriaForecast.POTENCIAL
    )
    disponibilidad = models.CharField(max_length=16, choices=Disponibilidad.choices, blank=True)
    proxima_accion = models.CharField("próxima acción", max_length=200, blank=True)
    fecha_proxima_accion = models.DateField("fecha de la próxima acción", null=True, blank=True)

    class Meta:
        verbose_name = "ficha de oportunidad"
        verbose_name_plural = "fichas de oportunidad"

    def __str__(self):
        return f"Ficha de {self.oportunidad}"

    @property
    def accion_vencida(self) -> bool:
        return (
            self.oportunidad.etapa.abierta
            and self.fecha_proxima_accion is not None
            and self.fecha_proxima_accion < timezone.localdate()
        )


class ResultadoSeguimiento(models.Model):
    """Catálogo de resultados de un seguimiento (la actividad de djangoM guarda la clave en `extra["resultado"]`)."""

    nombre = models.CharField(max_length=80, unique=True)
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "nombre"]
        verbose_name = "resultado de seguimiento"
        verbose_name_plural = "resultados de seguimiento"

    def __str__(self):
        return self.nombre


class ProximaAccion(models.Model):
    """Catálogo de próximas acciones de una oportunidad. La ficha guarda el texto elegido, no la opción: lo capturado
    antes del catálogo y lo que después se renombre o desactive se sigue leyendo igual."""

    nombre = models.CharField(max_length=120, unique=True)
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "nombre"]
        verbose_name = "próxima acción"
        verbose_name_plural = "próximas acciones"

    def __str__(self):
        return self.nombre


# Cotizaciones


MAS_IVA = re.compile(r"\bm[aá]s\s+IVA\b", re.IGNORECASE)


class EstadoCotizacion(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    ENVIADA = "enviada", "Enviada"
    EN_SEGUIMIENTO = "en_seguimiento", "En seguimiento"
    ACEPTADA = "aceptada", "Aceptada"
    PERDIDA = "perdida", "Perdida"
    RECHAZADA = "rechazada", "Rechazada"
    VENCIDA = "vencida", "Vencida"
    CANCELADA = "cancelada", "Cancelada"
    REEMPLAZADA = "reemplazada", "Reemplazada por otra versión"


E = EstadoCotizacion

# A dónde puede ir cada estado (el original dejaba saltar a cualquiera, defecto 18). «reemplazada» solo la pone
# servicios.nueva_version; «aceptada» solo servicios.convertir.
TRANSICIONES = {
    E.BORRADOR: {E.ENVIADA, E.CANCELADA},
    E.ENVIADA: {E.BORRADOR, E.EN_SEGUIMIENTO, E.ACEPTADA, E.PERDIDA, E.RECHAZADA, E.VENCIDA, E.CANCELADA,
                E.REEMPLAZADA},
    E.EN_SEGUIMIENTO: {E.BORRADOR, E.ACEPTADA, E.PERDIDA, E.RECHAZADA, E.VENCIDA, E.CANCELADA, E.REEMPLAZADA},
    E.VENCIDA: {E.EN_SEGUIMIENTO, E.ACEPTADA, E.PERDIDA, E.CANCELADA, E.REEMPLAZADA},
    E.ACEPTADA: {E.CANCELADA, E.REEMPLAZADA},
    E.PERDIDA: {E.REEMPLAZADA},
    E.RECHAZADA: {E.REEMPLAZADA},
    E.CANCELADA: set(),
    E.REEMPLAZADA: set(),
}  # fmt: skip
ESTADOS_VIVOS = [E.BORRADOR, E.ENVIADA, E.EN_SEGUIMIENTO, E.VENCIDA, E.ACEPTADA]
POR_CONVERTIR = [E.ENVIADA, E.EN_SEGUIMIENTO, E.VENCIDA]


def sin_autoguardadas_ajenas(qs, usuario):
    """Quita de `qs` (de Cotizacion) las que el autoguardado de otro dejó sin «Guardar cotización»: hasta que su autor
    las guarda solo él las ve. Toda consulta que enseña cotizaciones a un usuario pasa por aquí."""
    return qs.exclude(Q(autoguardada_por__isnull=False) & ~Q(autoguardada_por=usuario))


class Cotizacion(models.Model):
    """La cotización de COEBSA: una `djangom_ventas.Venta` más razón social, folio COEBSA, versión y estado fino.

    `folio` es el que ve el cliente (38551, 38551-V2); `venta.folio` es un número interno de djangoM.
    """

    venta = models.OneToOneField("djangom_ventas.Venta", on_delete=models.CASCADE, related_name="coebsa")
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="cotizaciones", verbose_name="razón social"
    )
    folio = models.CharField(max_length=30, unique=True, editable=False)
    version = models.PositiveSmallIntegerField("versión", default=1, editable=False)
    padre = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="siguiente_version", editable=False,
        verbose_name="versión anterior",
    )  # fmt: skip
    estado = models.CharField(max_length=16, choices=EstadoCotizacion.choices, default=E.BORRADOR, db_index=True)
    # Quien dejó este borrador sin oprimir «Guardar cotización» (el autoguardado o la salida de la pantalla lo crearon):
    # al abrir «Nueva cotización» se le ofrece continuarlo o eliminarlo. «Guardar cotización» lo vacía.
    autoguardada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False,
    )  # fmt: skip
    # Sus versiones y copias comparten la misma; `Oportunidad.documento` dice cuál de ellas muestra el CRM.
    oportunidad = models.ForeignKey(
        "djangom_embudo.Oportunidad", null=True, blank=True, on_delete=models.SET_NULL, related_name="cotizaciones",
        editable=False,
    )  # fmt: skip
    persona = models.ForeignKey(
        "djangom_contactos.PersonaDeContacto", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="contacto",
    )  # fmt: skip
    atencion_a = models.CharField("atención a", max_length=160, blank=True)
    vigencia_dias = models.PositiveSmallIntegerField("vigencia (días)", default=7)
    descuento_porcentaje = models.DecimalField(
        "descuento global %", max_digits=5, decimal_places=2, default=CERO,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )  # fmt: skip
    # IVA parejo de todo el documento, como la remisión: sustituye la configuración fiscal de cada producto al guardar.
    aplica_iva = models.BooleanField("aplica IVA", default=True)
    tasa_iva = models.DecimalField("tasa de IVA (%)", max_digits=5, decimal_places=2, default=Decimal("16"))
    tiempo_entrega = models.CharField("tiempo de entrega", max_length=200, blank=True)
    condiciones_pago = models.CharField("condiciones de pago", max_length=200, blank=True)
    lugar_entrega = models.CharField("lugar de entrega", max_length=200, default="LAB, Guadalajara")
    terminos = models.ForeignKey(
        "nucleo.TerminosCondiciones", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="machote de términos",
    )  # fmt: skip
    terminos_texto = models.TextField("términos y condiciones", blank=True)
    levantamiento = models.ForeignKey(
        "comercial.Levantamiento", null=True, blank=True, on_delete=models.SET_NULL, related_name="cotizaciones"
    )
    oc_cliente = models.CharField("OC del cliente", max_length=60, blank=True)
    etiquetas = models.JSONField(default=list, blank=True, help_text="Textos cortos para agrupar y filtrar.")
    motivo_perdida = models.CharField("motivo de pérdida", max_length=200, blank=True)
    competidor = models.CharField(max_length=120, blank=True)
    seguimiento_desde = models.DateTimeField(null=True, blank=True, editable=False)
    convertida_en = models.DateTimeField(null=True, blank=True, editable=False)
    reemplazada_en = models.DateTimeField(null=True, blank=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-venta__fecha", "-pk"]
        verbose_name = "cotización"
        verbose_name_plural = "cotizaciones"
        constraints = [
            models.CheckConstraint(condition=Q(version__gte=1), name="comercial_cotizacion_version_positiva"),
            models.CheckConstraint(
                condition=Q(version=1, padre__isnull=True) | Q(version__gt=1, padre__isnull=False),
                name="comercial_cotizacion_version_con_padre",
            ),
        ]

    def __str__(self):
        return self.folio

    @property
    def editable(self) -> bool:
        return self.estado == E.BORRADOR

    @property
    def raiz(self) -> "Cotizacion":
        """La versión 1 de la cadena: la llave de la venta para el costo de venta."""
        actual = self
        while actual.padre_id:
            actual = actual.padre
        return actual

    @property
    def folio_base(self) -> str:
        return self.folio.split("-V")[0]

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES.get(self.estado, set())

    @property
    def terminos_impresos(self) -> str:
        """Los términos como salen al cliente. El machote se copia tal cual a la cotización y puede decir «más IVA»; sin
        IVA eso contradice los totales. Se resuelve al imprimir para que cubra también lo ya copiado."""
        return self.terminos_texto if self.aplica_iva else MAS_IVA.sub("sin IVA", self.terminos_texto)


class EstadoAlertaDuplicada(models.TextChoices):
    PENDIENTE = "pendiente", "Por revisar"
    NUEVA = "nueva", "Es una cotización nueva"
    DUPLICADA = "duplicada", "Es una duplicada"


class AlertaDuplicada(models.Model):
    """Aviso de que una cotización guardada se parece a otra (mismo cliente, mismas partidas y cantidades).

    Solo lo ven Dirección y Administración (comercial.duplicadas): el vendedor no sabe que se avisó ni de quién es la
    otra. Quien revisa decide si es una cotización nueva (sigue su curso) o una duplicada (se cancela).
    """

    cotizacion = models.ForeignKey(Cotizacion, on_delete=models.CASCADE, related_name="alertas_duplicada")
    parecida = models.ForeignKey(Cotizacion, on_delete=models.CASCADE, related_name="+", verbose_name="se parece a")
    estado = models.CharField(
        max_length=10, choices=EstadoAlertaDuplicada.choices, default=EstadoAlertaDuplicada.PENDIENTE, db_index=True
    )
    creada = models.DateTimeField(auto_now_add=True)
    resuelta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    resuelta_en = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "alerta de cotización duplicada"
        verbose_name_plural = "alertas de cotización duplicada"
        constraints = [
            models.UniqueConstraint(fields=["cotizacion", "parecida"], name="comercial_alerta_duplicada_unica"),
            models.CheckConstraint(condition=~Q(cotizacion=models.F("parecida")), name="comercial_alerta_duplicada_otra"),
        ]

    def __str__(self):
        return f"{self.cotizacion.folio} se parece a {self.parecida.folio}"


class TipoPartida(models.TextChoices):
    CATALOGO = "catalogo", "Catálogo"
    LIBRE = "libre", "Descripción libre"
    EQUIPO = "equipo", "Acoplamiento"


class UnidadMedida(models.TextChoices):
    """Unidad de medida que se elige en una partida. Cada una lleva su clave SAT (UNIDADES_SAT); vacía, la del producto."""

    PIEZA = "pieza", "Pieza"
    EQUIPO = "equipo", "Equipo"
    JUEGO = "juego", "Juego"
    KIT = "kit", "Kit"
    PAR = "par", "Par"
    SERVICIO = "servicio", "Servicio"
    METRO = "metro", "Metro"
    LITRO = "litro", "Litro"
    KILOGRAMO = "kilogramo", "Kilogramo"
    CAJA = "caja", "Caja"
    PAQUETE = "paquete", "Paquete"
    HORA = "hora", "Hora"
    VIAJE = "viaje", "Viaje"
    LOTE = "lote", "Lote"


# clave del catálogo SAT de cada unidad (c_ClaveUnidad; «equipo» y «lote» no tienen una propia: pieza y conjunto).
UNIDADES_SAT = {
    "pieza": "H87", "equipo": "H87", "juego": "SET", "kit": "XKI", "par": "PR", "servicio": "E48", "metro": "MTR",
    "litro": "LTR", "kilogramo": "KGM", "caja": "XBX", "paquete": "XPK", "hora": "HUR", "viaje": "E54", "lote": "SET",
}  # fmt: skip


class PartidaCotizacion(models.Model):
    """Lo de COEBSA sobre una partida de djangoM. `marca` y `familia` son copia del producto al capturar, como el
    código."""

    partida = models.OneToOneField(
        "djangom_ventas.PartidaVenta", on_delete=models.CASCADE, related_name="coebsa", primary_key=True
    )
    tipo = models.CharField(max_length=10, choices=TipoPartida.choices, default=TipoPartida.CATALOGO)
    marca = models.CharField(max_length=60, blank=True)
    # La que se eligió en el renglón; vacía, la unidad del producto (o la de una partida libre).
    unidad = models.CharField("unidad de medida", max_length=12, choices=UnidadMedida.choices, blank=True)
    # Clave de `nucleo.Familia`: la del producto al capturar (como la marca) o la que se elija en el renglón.
    familia = models.CharField(max_length=80, blank=True)
    tiempo_entrega = models.CharField("tiempo de entrega", max_length=120, blank=True)
    # Sale de la existencia (comercial.entregas) y se recalcula al editar; lo escrito a mano queda en False y no se toca.
    entrega_automatica = models.BooleanField("tiempo de entrega automático", default=False)
    # El precio de la partida es la suma de su acoplamiento (se vuelve a calcular al cambiarlo); escribirlo a mano lo
    # deja en False y ya no se toca.
    precio_automatico = models.BooleanField("precio automático", default=False)
    # Margen (%) sobre el costo con el que se sugiere el precio de la partida; vacío, el del producto (o el del primer
    # producto de su acoplamiento que lo tenga) y, si ninguno lo trae, sin margen.
    margen_porcentaje = models.DecimalField("margen (%)", max_digits=6, decimal_places=2, null=True, blank=True)
    imagen = models.ImageField(upload_to="partidas/", blank=True)
    notas_internas = models.TextField("notas internas", blank=True)
    # De cara al cliente (segunda hoja del PDF, comercial/ficha_tecnica.py): observaciones y datos del fluido y de operación.
    observaciones = models.TextField(blank=True)
    datos_tecnicos = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "partida de cotización (COEBSA)"
        verbose_name_plural = "partidas de cotización (COEBSA)"

    def __str__(self):
        return str(self.partida)

    @property
    def etiqueta_codigo(self) -> str:
        """Lo que el PDF pone en la columna «Código» cuando la partida no tiene código de catálogo: la etiqueta de su
        tipo («Acoplamiento»). Una descripción libre no lleva etiqueta."""
        return self.get_tipo_display() if self.tipo == TipoPartida.EQUIPO else ""


class TipoComponente(models.TextChoices):
    PIEZA = "pza", "PZA"
    EQUIPO = "equipo", "Equipo"
    PARTE = "parte", "Parte"
    ACOPLAMIENTO = "acoplamiento", "Acoplamiento"
    REFACCION = "refaccion", "Refacción"
    SERVICIO = "servicio", "Servicio"
    OTRO = "otro", "Otro"


class Componente(models.Model):
    """Una pieza del acoplamiento de una partida: costo interno, no se imprime."""

    partida = models.ForeignKey("djangom_ventas.PartidaVenta", on_delete=models.CASCADE, related_name="componentes")
    orden = models.PositiveSmallIntegerField(default=0)
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    descripcion = models.CharField("descripción", max_length=300)
    cantidad = models.DecimalField(default=Decimal("1"), validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    costo_unitario = models.DecimalField("costo unitario", default=CERO, validators=[MinValueValidator(0)], **CUATRO)
    moneda = models.CharField(max_length=3, choices=MONEDAS, default="MXN")
    requiere_compra = models.BooleanField("requiere compra", default=False)
    marca = models.CharField(max_length=60, blank=True)
    tipo = models.CharField(max_length=12, choices=TipoComponente.choices, default=TipoComponente.PIEZA)
    tiempo_entrega = models.CharField("tiempo de entrega", max_length=120, blank=True)
    # Foto propia de la pieza: sin ella se ve la del producto, que subir una aquí nunca toca.
    imagen = models.ImageField(upload_to="componentes/", blank=True)
    notas = models.TextField(blank=True)

    class Meta:
        ordering = ["partida", "orden", "pk"]
        verbose_name = "componente"
        verbose_name_plural = "componentes"
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="comercial_componente_cantidad")]

    def __str__(self):
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"


class PaqueteComponentes(models.Model):
    """Acoplamiento frecuente que se carga en una partida."""

    nombre = models.CharField(max_length=120, unique=True)
    descripcion = models.TextField("descripción", blank=True)
    imagen = models.ImageField(upload_to="paquetes/", blank=True)
    activo = models.BooleanField(default=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "paquete de componentes"
        verbose_name_plural = "paquetes de componentes"

    def __str__(self):
        return self.nombre


class ComponentePaquete(models.Model):
    paquete = models.ForeignKey(PaqueteComponentes, on_delete=models.CASCADE, related_name="componentes")
    orden = models.PositiveSmallIntegerField(default=0)
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    descripcion = models.CharField("descripción", max_length=300)
    cantidad = models.DecimalField(default=Decimal("1"), validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    costo_unitario = models.DecimalField("costo unitario", default=CERO, validators=[MinValueValidator(0)], **CUATRO)
    moneda = models.CharField(max_length=3, choices=MONEDAS, default="MXN")
    requiere_compra = models.BooleanField("requiere compra", default=False)
    tipo = models.CharField(max_length=12, choices=TipoComponente.choices, default=TipoComponente.PIEZA)
    tiempo_entrega = models.CharField("tiempo de entrega", max_length=120, blank=True)
    notas = models.TextField(blank=True)

    class Meta:
        ordering = ["paquete", "orden", "pk"]
        verbose_name = "componente de paquete"
        verbose_name_plural = "componentes de paquete"

    def __str__(self):
        return self.descripcion[:60]


# Levantamientos


class EstadoLevantamiento(models.TextChoices):
    PENDIENTE = "pendiente_informacion", "Pendiente de información"
    EN_REVISION = "en_revision_tecnica", "En revisión técnica"
    LISTO = "listo_para_cotizar", "Listo para cotizar"
    COTIZADO = "cotizado", "Cotizado"
    NO_VIABLE = "no_viable", "No viable"


L = EstadoLevantamiento
TRANSICIONES_LEVANTAMIENTO = {
    L.PENDIENTE: {L.EN_REVISION, L.NO_VIABLE},
    L.EN_REVISION: {L.PENDIENTE, L.LISTO, L.NO_VIABLE},
    L.LISTO: {L.EN_REVISION, L.COTIZADO, L.NO_VIABLE},
    L.COTIZADO: set(),
    L.NO_VIABLE: {L.PENDIENTE},
}

# Lo que exige «listo para cotizar» (campo, etiqueta).
MINIMOS_LEVANTAMIENTO = (
    ("cliente", "Cliente"), ("aplicacion", "Aplicación"), ("flujo_valor", "Capacidad o flujo"),
    ("flujo_unidad", "Unidad de flujo"), ("presion_descarga_valor", "Presión de descarga"),
    ("presion_unidad", "Unidad de presión"), ("fluido", "Fluido"), ("temperatura_normal", "Temperatura de operación"),
    ("viscosidad", "Viscosidad"), ("tipo_succion", "Tipo de succión"), ("material_requerido", "Material requerido"),
    ("voltaje", "Voltaje"),
)  # fmt: skip


def _choices(*pares):
    return [(v, e) for v, e in pares]


class Levantamiento(models.Model):
    """Solicitud técnica de equipo de bombeo. El cliente la llena por un enlace público de 30 días (`token`); la
    sección «uso interno» nunca se le muestra."""

    folio = models.CharField(max_length=30, unique=True, editable=False)
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="levantamientos", verbose_name="razón social"
    )
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="levantamientos"
    )
    persona = models.ForeignKey(
        "djangom_contactos.PersonaDeContacto", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="contacto",
    )  # fmt: skip
    vendedor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    estado = models.CharField(max_length=24, choices=EstadoLevantamiento.choices, default=L.PENDIENTE, db_index=True)
    fecha = models.DateField(default=timezone.localdate)
    rev = models.PositiveSmallIntegerField("revisión", default=1)
    token = models.CharField(max_length=64, null=True, blank=True, unique=True, editable=False)
    token_expira = models.DateField("el enlace vence", null=True, blank=True, editable=False)
    enviado_por_cliente_en = models.DateTimeField(null=True, blank=True, editable=False)
    seleccionado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    seleccionado_fecha = models.DateField(null=True, blank=True, editable=False)
    # 0 Datos generales
    planta = models.CharField("planta o ubicación", max_length=200, blank=True)
    tipo_solicitud = models.CharField(
        "tipo de solicitud", max_length=20, blank=True,
        choices=_choices(("nueva_aplicacion", "Nueva aplicación"), ("reemplazo", "Reemplazo de equipo"),
                         ("mejora", "Mejora de equipo existente"), ("otro", "Otro")),
    )  # fmt: skip
    informacion_pendiente = models.TextField("información pendiente", blank=True)
    # 1 Proceso y operación
    aplicacion = models.CharField("aplicación", max_length=200, blank=True)
    flujo_valor = models.DecimalField("capacidad o flujo", null=True, blank=True, **CUATRO)
    flujo_unidad = models.CharField(
        "unidad de flujo", max_length=6, blank=True,
        choices=_choices(("m3/h", "m³/h"), ("L/min", "L/min"), ("L/h", "L/h"), ("GPM", "GPM")),
    )  # fmt: skip
    flujo_min = models.DecimalField("flujo mínimo", null=True, blank=True, **CUATRO)
    flujo_max = models.DecimalField("flujo máximo", null=True, blank=True, **CUATRO)
    presion_descarga_valor = models.DecimalField("presión de descarga", null=True, blank=True, **CUATRO)
    presion_unidad = models.CharField(
        "unidad de presión", max_length=6, blank=True,
        choices=_choices(("bar", "bar"), ("psi", "psi"), ("kg/cm2", "kg/cm²")),
    )  # fmt: skip
    recorrido_horizontal = models.DecimalField("recorrido horizontal (m)", null=True, blank=True, **CUATRO)
    altura_vertical = models.DecimalField("altura vertical (m)", null=True, blank=True, **CUATRO)
    distancia_tanque = models.DecimalField("distancia al tanque (m)", null=True, blank=True, **CUATRO)
    tuberia_succion = models.CharField("tubería de succión", max_length=120, blank=True)
    tuberia_descarga = models.CharField("tubería de descarga", max_length=120, blank=True)
    accesorios_succion = models.CharField("accesorios de succión", max_length=200, blank=True)
    accesorios_descarga = models.CharField("accesorios de descarga", max_length=200, blank=True)
    tipo_operacion = models.CharField(
        "tipo de operación", max_length=12, blank=True,
        choices=_choices(("continua", "Continua"), ("intermitente", "Intermitente")),
    )  # fmt: skip
    horas_dia = models.DecimalField("horas al día", max_digits=4, decimal_places=1, null=True, blank=True)
    # 2 Fluido
    fluido = models.CharField(max_length=160, blank=True)
    temperatura_normal = models.DecimalField("temperatura de operación (°C)", null=True, blank=True, **CUATRO)
    temperatura_min = models.DecimalField("temperatura mínima (°C)", null=True, blank=True, **CUATRO)
    temperatura_max = models.DecimalField("temperatura máxima (°C)", null=True, blank=True, **CUATRO)
    densidad = models.CharField(max_length=60, blank=True)
    viscosidad = models.CharField(max_length=60, blank=True)
    consistencia = models.CharField(
        max_length=10, blank=True,
        choices=_choices(("agua", "Como agua"), ("jarabe", "Jarabe"), ("miel", "Miel"), ("pasta", "Pasta"),
                         ("otro", "Otro")),
    )  # fmt: skip
    contiene_solidos = models.BooleanField("contiene sólidos", default=False)
    solidos_detalle = models.CharField("detalle de sólidos", max_length=200, blank=True)
    caracteristicas = models.JSONField(
        "características", default=list, blank=True,
        help_text="sanitario, corrosivo, abrasivo, inflamable, toxico, sensible_cizalla",
    )  # fmt: skip
    # 3 Instalación y materiales
    tipo_succion = models.CharField(
        "tipo de succión", max_length=16, blank=True,
        choices=_choices(("inundada", "Inundada"), ("negativa", "Negativa"), ("tanque_elevado", "Tanque elevado"),
                         ("no_definido", "No definido")),
    )  # fmt: skip
    ambiente = models.CharField(
        max_length=10, blank=True, choices=_choices(("interior", "Interior"), ("exterior", "Exterior"))
    )
    ciudad_altitud = models.CharField("ciudad o altitud", max_length=120, blank=True)
    material_requerido = models.CharField(
        "material requerido", max_length=10, blank=True,
        choices=_choices(("inox_304", "Inox 304"), ("inox_316", "Inox 316"), ("hierro", "Hierro"), ("pvc", "PVC"),
                         ("otro", "Otro")),
    )  # fmt: skip
    aplicacion_sanitaria = models.BooleanField("aplicación sanitaria", default=False)
    normas_sanitarias = models.JSONField("normas sanitarias", default=list, blank=True, help_text="FDA, 3-A, CIP, SIP")
    voltaje = models.CharField(max_length=60, blank=True)
    fases = models.CharField(max_length=1, blank=True, choices=_choices(("1", "1"), ("2", "2"), ("3", "3")))
    hz = models.CharField("Hz", max_length=2, blank=True, choices=_choices(("60", "60"), ("50", "50")))
    requiere_vfd = models.BooleanField("requiere variador", default=False)
    # 4 Evaluación integral
    control_temperatura = models.BooleanField("control de temperatura", default=False)
    tipo_intercambiador = models.CharField(
        "tipo de intercambiador", max_length=14, blank=True,
        choices=_choices(("placas", "Placas"), ("tubular", "Tubular"), ("pared_raspada", "Pared raspada")),
    )  # fmt: skip
    requiere_homogenizacion = models.BooleanField("requiere homogenización", default=False)
    equipo_actual_presion = models.CharField("presión del equipo actual", max_length=120, blank=True)
    problemas_actuales = models.JSONField(
        "problemas actuales", default=list, blank=True,
        help_text="bajo_flujo, baja_presion, fugas, cavitacion, taponamiento, textura, alto_consumo",
    )  # fmt: skip
    # 5 Equipo a reemplazar
    reemplazo_marca = models.CharField("marca a reemplazar", max_length=80, blank=True)
    reemplazo_modelo = models.CharField("modelo a reemplazar", max_length=80, blank=True)
    reemplazo_numero_serie = models.CharField("número de serie a reemplazar", max_length=80, blank=True)
    reemplazo_hp_kw = models.CharField("HP/kW a reemplazar", max_length=40, blank=True)
    reemplazo_rpm = models.CharField("RPM a reemplazar", max_length=20, blank=True)
    reemplazo_voltaje = models.CharField("voltaje a reemplazar", max_length=40, blank=True)
    reemplazo_problema_actual = models.TextField("problema del equipo actual", blank=True)
    tiene_fotos_placa = models.BooleanField("tiene fotos de placa", default=False)
    # 6 Uso interno COEBSA (nunca en el formulario público)
    tipo_bomba_sugerida = models.CharField("tipo de bomba sugerida", max_length=120, blank=True)
    marca_modelo_propuesto = models.CharField("marca y modelo propuesto", max_length=160, blank=True)
    materiales_sello_propuesto = models.CharField("materiales de sello propuestos", max_length=160, blank=True)
    observaciones_tecnicas = models.TextField("observaciones técnicas", blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    CAMPOS_INTERNOS = ("tipo_bomba_sugerida", "marca_modelo_propuesto", "materiales_sello_propuesto",
                       "observaciones_tecnicas")  # fmt: skip

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "levantamiento"
        verbose_name_plural = "levantamientos"

    def __str__(self):
        return self.folio

    def faltantes(self) -> list[str]:
        """Los datos mínimos que faltan para «listo para cotizar»."""
        faltan = []
        for campo, etiqueta in MINIMOS_LEVANTAMIENTO:
            valor = getattr(self, f"{campo}_id" if campo == "cliente" else campo)
            if valor in (None, ""):
                faltan.append(etiqueta)
        return faltan

    @property
    def enlace_vigente(self) -> bool:
        return bool(self.token) and self.token_expira is not None and self.token_expira >= timezone.localdate()

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES_LEVANTAMIENTO.get(self.estado, set())


# Clientes y portal


class FichaCliente(models.Model):
    """Lo de COEBSA sobre un cliente de djangom.contactos (el vendedor es `Contacto.responsable`)."""

    contacto = models.OneToOneField(
        "djangom_contactos.Contacto", on_delete=models.CASCADE, related_name="ficha_cliente", primary_key=True
    )
    codigo = models.CharField("código", max_length=20, blank=True)
    condiciones_pago = models.CharField("condiciones de pago", max_length=200, blank=True)
    dias_credito = models.PositiveSmallIntegerField("días de crédito", default=0)
    limite_credito = models.DecimalField("límite de crédito", null=True, blank=True, **DINERO)
    moneda = models.CharField("moneda por defecto", max_length=3, choices=MONEDAS, default="MXN")
    es_cuenta_clave = models.BooleanField("cuenta clave", default=False)
    portal_activo = models.BooleanField("portal activo", default=False)
    portal_mostrar_cantidad = models.BooleanField("mostrar cantidad disponible en el portal", default=False)

    class Meta:
        verbose_name = "ficha de cliente"
        verbose_name_plural = "fichas de cliente"

    def __str__(self):
        return f"Ficha de {self.contacto}"


class PiezaPortal(models.Model):
    """Una pieza que el cliente ve en su portal, con su propio nombre para ella."""

    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.CASCADE, related_name="piezas_portal")
    producto = models.ForeignKey("djangom_catalogo.Producto", on_delete=models.PROTECT, related_name="+")
    alias_cliente = models.CharField("alias del cliente", max_length=160, blank=True)
    equipo_relacionado = models.CharField("equipo relacionado", max_length=160, blank=True)
    consumo_estimado_mensual = models.DecimalField("consumo mensual estimado", null=True, blank=True, **CUATRO)
    notas = models.TextField(blank=True)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["cliente", "producto__codigo"]
        verbose_name = "pieza del portal"
        verbose_name_plural = "piezas del portal"
        constraints = [models.UniqueConstraint(fields=["cliente", "producto"], name="comercial_pieza_portal_unica")]

    def __str__(self):
        return self.alias_cliente or str(self.producto)


class CuentaPortal(models.Model):
    """Liga una cuenta con rol `cliente_portal` a su cliente."""

    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cuenta_portal")
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="cuentas_portal"
    )
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "cuenta del portal"
        verbose_name_plural = "cuentas del portal"

    def __str__(self):
        return f"{self.usuario} · {self.cliente}"


class EstadoSolicitudPortal(models.TextChoices):
    NUEVA = "nueva", "Recibida"
    ATENDIDA = "atendida", "Atendida"
    COTIZADA = "cotizada", "Cotizada"


class ClaseSolicitudPortal(models.TextChoices):
    PIEZA = "pieza", "Pieza"
    VISITA = "visita", "Visita"


class TipoVisita(models.TextChoices):
    REVISION = "revision_tecnica", "Revisión técnica"
    CAPACITACION = "capacitacion", "Capacitación"
    PROYECTO = "proyecto_nuevo", "Levantamiento de proyecto nuevo"


class PrioridadVisita(models.TextChoices):
    URGENTE = "urgente", "Urgente"
    PROGRAMADA = "programada", "Programada"


class SolicitudPortal(models.Model):
    """Lo que el cliente pide desde su portal: cotizar una pieza o una visita.

    Las visitas viven en la misma tabla (y la misma bandeja interna) en vez de un modelo aparte: el vendedor atiende
    todo lo del portal en un solo lugar y con el mismo alcance. Una visita no lleva producto ni cantidad y nunca se
    cotiza; al atenderla se liga a la oportunidad o al levantamiento que generó. La restricción de la tabla obliga
    a que cada clase traiga lo suyo, así ninguna pieza vieja queda sin producto.
    """

    clase = models.CharField(
        max_length=6, choices=ClaseSolicitudPortal.choices, default=ClaseSolicitudPortal.PIEZA, db_index=True
    )
    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="solicitudes_portal")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cantidad = models.DecimalField(null=True, blank=True, validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    mensaje = models.TextField(max_length=2000, blank=True)
    tipo_visita = models.CharField("tipo de visita", max_length=20, choices=TipoVisita.choices, blank=True)
    prioridad = models.CharField(max_length=10, choices=PrioridadVisita.choices, blank=True)
    fecha_preferida = models.DateField("fecha preferida", null=True, blank=True)
    contacto_nombre = models.CharField("contacto", max_length=120, blank=True)
    contacto_telefono = models.CharField("teléfono", max_length=40, blank=True)
    contacto_correo = models.EmailField("correo", blank=True)
    estado = models.CharField(
        max_length=10, choices=EstadoSolicitudPortal.choices, default=EstadoSolicitudPortal.NUEVA, db_index=True
    )
    fecha = models.DateTimeField(default=timezone.now)
    cotizacion = models.ForeignKey(
        Cotizacion, null=True, blank=True, on_delete=models.SET_NULL, related_name="solicitudes_portal"
    )
    oportunidad = models.ForeignKey(
        "djangom_embudo.Oportunidad", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    levantamiento = models.ForeignKey(
        Levantamiento, null=True, blank=True, on_delete=models.SET_NULL, related_name="solicitudes_portal"
    )
    atendida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "solicitud del portal"
        verbose_name_plural = "solicitudes del portal"
        constraints = [
            models.CheckConstraint(
                condition=Q(clase="pieza", producto__isnull=False, cantidad__gt=0)
                | (
                    Q(clase="visita", producto__isnull=True, cantidad__isnull=True, tipo_visita__in=TipoVisita.values)
                    & (Q(prioridad="urgente") | Q(prioridad="programada", fecha_preferida__isnull=False))
                ),
                name="comercial_solicitud_portal_clase",
            )
        ]

    def __str__(self):
        if self.clase == ClaseSolicitudPortal.VISITA:
            return f"{self.cliente} · {self.get_tipo_visita_display()}"
        return f"{self.cliente} · {self.producto.codigo}"

    @property
    def es_visita(self) -> bool:
        return self.clase == ClaseSolicitudPortal.VISITA
