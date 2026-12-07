"""Lo que comparte todo el sistema: las razones sociales que emiten, los parámetros y los términos y condiciones.

Nada se borra si ya tiene historia: una razón social o unos términos se desactivan (`activo`), no se eliminan.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils.text import slugify
from djangom.sat import RegimenFiscal, validar_cp, validar_rfc

prefijo_valido = RegexValidator(r"^[A-Z]{2,6}$", "El prefijo lleva de 2 a 6 letras mayúsculas, p. ej. COE.")
color_valido = RegexValidator(r"^#[0-9a-fA-F]{6}$", "El color va en hexadecimal, p. ej. #1D4ED8.")


class RazonSocialQuerySet(models.QuerySet):
    def activas(self):
        return self.filter(activo=True)


class RazonSocial(models.Model):
    """Una empresa del grupo que emite documentos (COEBSA, CDM Pumps, IFB): sus datos fiscales y su logo van en el
    PDF de cada documento que lleve su nombre, y su prefijo distingue sus folios."""

    nombre = models.CharField("razón social", max_length=200, help_text="Como aparece en la constancia fiscal.")
    nombre_corto = models.CharField("nombre corto", max_length=40, unique=True, help_text="El que se ve en pantalla.")
    rfc = models.CharField("RFC", max_length=13, blank=True, validators=[validar_rfc])
    regimen_fiscal = models.CharField("régimen fiscal", max_length=3, blank=True, choices=RegimenFiscal.choices)
    direccion = models.TextField("dirección", blank=True)
    codigo_postal = models.CharField("código postal", max_length=5, blank=True, validators=[validar_cp])
    telefono = models.CharField("teléfono", max_length=40, blank=True)
    correo = models.EmailField(blank=True)
    sitio = models.CharField("sitio web", max_length=200, blank=True)
    # Uno por empresa: sale como «Gerente» (con su teléfono y correo) en el PDF de sus cotizaciones.
    gerente = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="gerente", help_text="Sale como «Gerente» en el PDF de las cotizaciones de esta empresa.",
    )  # fmt: skip
    logo = models.ImageField(upload_to="razones/", blank=True)
    prefijo_folios = models.CharField(
        "prefijo de folios", max_length=6, unique=True, validators=[prefijo_valido], help_text="p. ej. COE, CDM, IFB."
    )
    # Los tokens --dm-* del marco (nucleo.color) y los acentos del PDF (nucleo.emisor) salen de aquí; vacío, los neutros.
    color_primario = models.CharField("color primario", max_length=7, blank=True, validators=[color_valido])
    # Cada empresa lleva su inventario: un almacén propio, y lo que descuenta un documento sale del de su razón
    # social (almacen.servicios.almacen_de). Lo pone el sistema, no se edita a mano.
    almacen = models.OneToOneField(
        "djangom_inventario.Almacen", null=True, blank=True, editable=False, on_delete=models.PROTECT,
        related_name="razon_social", verbose_name="almacén",
    )
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    objects = RazonSocialQuerySet.as_manager()

    class Meta:
        verbose_name = "razón social"
        verbose_name_plural = "razones sociales"
        ordering = ["nombre_corto"]

    def __str__(self):
        return self.nombre_corto

    def save(self, *args, **kwargs):
        self.rfc = (self.rfc or "").strip().upper()
        self.prefijo_folios = (self.prefijo_folios or "").strip().upper()
        super().save(*args, **kwargs)


class Parametros(models.Model):
    """Parámetros del sistema: una sola fila (`Parametros.actuales()`)."""

    iva_tasa = models.DecimalField(
        "tasa de IVA (%)", max_digits=5, decimal_places=2, default=Decimal("16"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    tc_usd = models.DecimalField("1 USD en MXN", max_digits=10, decimal_places=4, default=Decimal("18.50"),
                                 validators=[MinValueValidator(Decimal("0.0001"))])
    tc_eur = models.DecimalField("1 EUR en MXN", max_digits=10, decimal_places=4, default=Decimal("20.00"),
                                 validators=[MinValueValidator(Decimal("0.0001"))])
    umbral_forecast = models.DecimalField(
        "umbral del forecast (MXN)", max_digits=14, decimal_places=2, default=Decimal("5000"),
        validators=[MinValueValidator(0)],
        help_text="Las oportunidades desde este monto entran al forecast.",
    )
    vigencia_cotizacion_dias = models.PositiveIntegerField("vigencia de la cotización (días)", default=7)
    dias_credito = models.PositiveIntegerField("días de crédito por defecto", default=0)
    moneda = models.CharField("moneda por defecto", max_length=3, default="MXN",
                              choices=[("MXN", "MXN"), ("USD", "USD"), ("EUR", "EUR")])
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "parámetros"
        verbose_name_plural = "parámetros"

    def __str__(self):
        return "Parámetros del sistema"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Los parámetros no se borran.")

    @classmethod
    def actuales(cls) -> "Parametros":
        return cls.objects.get_or_create(pk=1)[0]


class UmbralMarca(models.Model):
    """Umbral del forecast para una marca o línea: sus partidas entran desde este monto en lugar del general.

    Sustituye a `umbral_forecast_marca` + `marca_forecast_excepcion` del original, que solo admitía una marca. La marca
    se compara sin distinguir mayúsculas contra la de las partidas (`PartidaCotizacion.marca`). Quitarla de la tabla
    no pierde historia: la marca vuelve al umbral general.
    """

    marca = models.CharField("marca o línea", max_length=120)
    umbral = models.DecimalField("umbral (MXN)", max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])

    class Meta:
        verbose_name = "umbral del forecast por marca"
        verbose_name_plural = "umbrales del forecast por marca"
        ordering = ["marca"]
        constraints = [models.UniqueConstraint(Lower("marca"), name="umbral_marca_unica")]

    def __str__(self):
        return f"{self.marca}: {self.umbral}"

    def save(self, *args, **kwargs):
        self.marca = " ".join((self.marca or "").split())
        super().save(*args, **kwargs)

    @classmethod
    def vigentes(cls) -> dict[str, Decimal]:
        """{marca en minúsculas: umbral}, la forma que espera comercial.forecast."""
        return {clave_marca(m): u for m, u in cls.objects.values_list("marca", "umbral")}


def clave_marca(marca: str) -> str:
    return " ".join((marca or "").split()).casefold()


class TerminosCondiciones(models.Model):
    """Machote de términos y condiciones que se copia a cada cotización. Sin razón social, sirve para todas."""

    nombre = models.CharField(max_length=120)
    texto = models.TextField()
    razon_social = models.ForeignKey(
        RazonSocial, on_delete=models.PROTECT, null=True, blank=True, related_name="terminos",
        verbose_name="razón social", help_text="Vacío: aplica a todas.",
    )
    por_defecto = models.BooleanField("por defecto", default=False)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "términos y condiciones"
        verbose_name_plural = "términos y condiciones"
        ordering = ["-por_defecto", "nombre"]
        constraints = [
            # Uno por defecto por razón social (y uno general, sin razón social).
            models.UniqueConstraint(
                fields=["razon_social"], condition=models.Q(por_defecto=True, razon_social__isnull=False),
                name="nucleo_terminos_un_defecto_por_razon",
            ),
            models.UniqueConstraint(
                fields=["por_defecto"], condition=models.Q(por_defecto=True, razon_social__isnull=True),
                name="nucleo_terminos_un_defecto_general",
            ),
        ]

    def __str__(self):
        return self.nombre

    def save(self, *args, **kwargs):
        # Solo unos por defecto en su ámbito: marcar estos desmarca los anteriores en la misma transacción.
        with transaction.atomic():
            if self.por_defecto:
                otros = TerminosCondiciones.objects.filter(por_defecto=True, razon_social=self.razon_social)
                otros.exclude(pk=self.pk).update(por_defecto=False)
            super().save(*args, **kwargs)

    @classmethod
    def de(cls, razon_social=None):
        """Los términos por defecto para un documento de `razon_social`: los suyos o, si no tiene, los generales."""
        activos = cls.objects.filter(activo=True, por_defecto=True)
        if razon_social is not None:
            propios = activos.filter(razon_social=razon_social).first()
            if propios:
                return propios
        return activos.filter(razon_social__isnull=True).first()


class AjustePermisos(models.Model):
    """Lo que se le cambió a una cuenta encima de su rol (Configuración › Usuarios): solo lo que difiere del rol.

    `modulos` es {módulo: letras de la matriz, «V», «VC», «VCE» o «» para quitarlo}; `banderas`, {bandera: bool}.
    djangom.permisos solo sabe sumar permisos a una cuenta; quitar uno del rol lo resuelve `nucleo.ajustes`, que
    aplica esto sobre el rol de quien hace la petición. Se borra al cambiarle el rol: la base cambió.
    """

    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ajuste_permisos")
    modulos = models.JSONField(default=dict, blank=True)
    banderas = models.JSONField(default=dict, blank=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "ajuste de permisos"
        verbose_name_plural = "ajustes de permisos"

    def __str__(self):
        return f"Permisos de {self.usuario.get_full_name() or self.usuario.username}"


class FichaUsuario(models.Model):
    """Lo de COEBSA sobre una cuenta (Configuración › Usuarios): su teléfono y las empresas con las que trabaja.

    Sin `razones` la cuenta trabaja con todas, como antes de existir esta ficha. Con alguna, el selector de empresa
    solo le ofrece esas y deja de ofrecer «Todas» (nucleo.empresa): cada pantalla ya filtra por la empresa activa.
    """

    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ficha_coebsa")
    telefono = models.CharField("teléfono", max_length=40, blank=True)
    razones = models.ManyToManyField(
        RazonSocial, blank=True, related_name="fichas_usuario", verbose_name="empresas asignadas",
        help_text="Sin elegir ninguna, trabaja con todas.",
    )  # fmt: skip
    # Preferencia de la propia cuenta (menú de cuenta › Color de fondo): el color base; el fondo es un tono muy claro de él.
    color_fondo = models.CharField("color de fondo", max_length=7, blank=True, validators=[color_valido])
    # Preferencia de la propia cuenta (botón junto a las migas, desde 1200 px): suelta, el riel vuelve a abrirse al pasar.
    barra_fija = models.BooleanField("barra lateral fija", default=True)
    # Preferencia de la propia cuenta (menú de cuenta › Modo oscuro). El fondo que eligió se contempla; el predeterminado no.
    tema_oscuro = models.BooleanField("modo oscuro", default=False)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "ficha de usuario"
        verbose_name_plural = "fichas de usuario"

    def __str__(self):
        return f"Ficha de {self.usuario.get_full_name() or self.usuario.username}"


class Familia(models.Model):
    """Familia de productos (Sello, Impulsor, Motor…): catálogo de Configuración › Familias de productos.

    El producto (`almacen.FichaProducto.familia`) y la partida de una cotización (`comercial.PartidaCotizacion.familia`)
    guardan la `clave`, que no cambia aunque se corrija el nombre. No se borra: se desactiva y deja de ofrecerse.
    """

    clave = models.SlugField(max_length=80, unique=True, editable=False)
    nombre = models.CharField(max_length=80, unique=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "familia de productos"
        verbose_name_plural = "familias de productos"

    def __str__(self):
        return self.nombre

    def save(self, *args, **kwargs):
        if not self.clave:
            # Como las del original («o_ring»): minúsculas y guion bajo. Se fija al alta y ya no cambia.
            base = slugify(self.nombre).replace("-", "_")[:70] or "familia"
            clave, n = base, 2
            while Familia.objects.filter(clave=clave).exists():
                clave, n = f"{base}_{n}", n + 1
            self.clave = clave
        super().save(*args, **kwargs)

    def usos(self) -> tuple[int, int]:
        """(productos, partidas de cotización) que guardan esta familia."""
        from almacen.models import FichaProducto
        from comercial.models import PartidaCotizacion

        return (FichaProducto.objects.filter(familia=self.clave).count(),
                PartidaCotizacion.objects.filter(familia=self.clave).count())

    @classmethod
    def nombres(cls) -> dict[str, str]:
        """{clave: nombre} de todas, para pintar la de un registro aunque ya esté inactiva."""
        return dict(cls.objects.values_list("clave", "nombre"))

    @classmethod
    def opciones(cls, conservar: str = "") -> list[tuple[str, str]]:
        """Las activas como opciones de un <select>, más `conservar` (la que ya tiene el registro) aunque esté
        inactiva o ya no exista, para que volver a guardarlo no la pierda."""
        opciones = list(cls.objects.filter(activa=True).values_list("clave", "nombre"))
        if conservar and conservar not in dict(opciones):
            nombre = cls.objects.filter(clave=conservar).values_list("nombre", flat=True).first()
            opciones.append((conservar, f"{nombre or conservar} (inactiva)"))
        return opciones


class EquivalenciaSupabase(models.Model):
    """Qué fila de la base anterior (Supabase, ids UUID) es cada objeto de ahora. Sirve para que la importación
    (`manage.py importar_supabase`) se pueda repetir sin duplicar y para ligar los documentos entre sí."""

    tabla = models.CharField(max_length=60)
    uuid = models.UUIDField()
    destino = models.CharField(max_length=80, help_text="app.Modelo del objeto de ahora.")
    objeto_id = models.CharField(max_length=64)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "equivalencia con Supabase"
        verbose_name_plural = "equivalencias con Supabase"
        constraints = [models.UniqueConstraint(fields=["tabla", "uuid"], name="nucleo_equiv_supabase_unica")]
        indexes = [models.Index(fields=["destino", "objeto_id"], name="nucleo_equiv_supabase_destino")]

    def __str__(self):
        return f"{self.tabla} {self.uuid} → {self.destino} {self.objeto_id}"
