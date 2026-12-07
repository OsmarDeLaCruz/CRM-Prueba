"""Modelos de djangom.catalogo: categorías, productos y servicios con sus datos del SAT, y listas de precios."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from djangom.sat import (
    CLAVE_PROD_SERV_GENERICA,
    ClaveUnidad,
    Moneda,
    ObjetoImp,
    validar_clave_prod_serv,
    validar_clave_unidad,
)
from djangom.texto import CampoBusqueda

# Precios unitarios a 4 decimales y no a 2 como el resto del dinero (docs/dominio.md): el precio por pieza de algo que
# se vende por millar sale en fracciones de centavo ($0.9358). De Creativo, H151 (PartidaPedido.precio_unitario).
DECIMALES_PRECIO = 4
PRECIO = {"max_digits": 14, "decimal_places": DECIMALES_PRECIO}
# Tasas fiscales como fracción (0.08, 0.106667): seis decimales, como las tasas del catálogo c_TasaOCuota del SAT.
TASA = {"max_digits": 7, "decimal_places": 6, "null": True, "blank": True}
_FRACCION = [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("0.999999"))]


class Categoria(models.Model):
    """Árbol simple: una categoría puede colgar de otra. `orden` acomoda a las hermanas (y luego el nombre)."""

    nombre = models.CharField(max_length=120)
    padre = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="hijas", verbose_name="dentro de"
    )
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "nombre"]
        verbose_name = "categoría"
        verbose_name_plural = "categorías"
        constraints = [
            models.UniqueConstraint(fields=["padre", "nombre"], name="dm_catalogo_categoria_unica"),
            # En SQL un NULL no choca con otro NULL: las de primer nivel necesitan su propia regla.
            models.UniqueConstraint(
                fields=["nombre"], condition=Q(padre__isnull=True), name="dm_catalogo_categoria_raiz_unica"
            ),
        ]

    def __str__(self) -> str:
        return self.ruta

    @property
    def ruta(self) -> str:
        """«Papelería › Tarjetas». Sube por los padres: el árbol es corto y una categoría se lee con su contexto."""
        partes, nodo, vistos = [], self, set()
        while nodo is not None and nodo.pk not in vistos:
            vistos.add(nodo.pk)
            partes.append(nodo.nombre)
            nodo = nodo.padre
        return " › ".join(reversed(partes))

    def clean(self):
        if self.padre_id is None:
            return
        if self.pk is not None and self.padre_id == self.pk:
            raise ValidationError({"padre": "Una categoría no puede estar dentro de sí misma."})
        if self.pk is not None and self.padre_id in descendientes(self.pk):
            raise ValidationError({"padre": "Esa categoría está dentro de esta: se haría un círculo."})


def descendientes(pk: int) -> set[int]:
    """Los ids de las categorías que cuelgan de `pk` a cualquier profundidad (sin incluirla). Una consulta."""
    hijas: dict = {}
    for cid, padre in Categoria.objects.values_list("pk", "padre_id"):
        hijas.setdefault(padre, []).append(cid)
    resultado, pendientes = set(), list(hijas.get(pk, []))
    while pendientes:
        cid = pendientes.pop()
        if cid not in resultado:
            resultado.add(cid)
            pendientes.extend(hijas.get(cid, []))
    return resultado


class Tipo(models.TextChoices):
    PRODUCTO = "producto", "Producto"
    SERVICIO = "servicio", "Servicio"


class Iva(models.TextChoices):
    """Cómo traslada IVA el producto. Lo lee djangom.impuestos (config_impuestos); aquí no se calcula nada."""

    TASA_16 = "16", "16 %"
    TASA_8 = "8", "8 % (región fronteriza)"
    TASA_0 = "0", "0 %"
    EXENTO = "exento", "Exento"


class Producto(models.Model):
    """Un producto o servicio que se vende o se compra, con lo que el CFDI pide de cada concepto.

    `precio` es el precio base (sin impuestos) en `moneda`; las listas de precios lo fijan o lo descuentan
    (`djangom.catalogo.precios.precio_de`). Un precio base en cero es «sin precio de catálogo»: el documento lo
    captura a mano (Creativo H18: el sello sin precio no proponía $0). El documento que vende congela el precio y el
    costo en su partida; cambiar el catálogo no toca lo ya vendido (Creativo, PartidaPedido.precio_unitario).
    """

    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.PRODUCTO)
    codigo = models.CharField("código", max_length=40, help_text="SKU o clave interna; no se repite.")
    nombre = models.CharField(max_length=200)
    descripcion = models.TextField("descripción", blank=True)
    categoria = models.ForeignKey(
        Categoria, null=True, blank=True, on_delete=models.PROTECT, related_name="productos", verbose_name="categoría"
    )
    unidad = models.CharField(
        "clave de unidad SAT", max_length=3, default=ClaveUnidad.H87, validators=[validar_clave_unidad],
        help_text="c_ClaveUnidad: H87 pieza, E48 servicio, KGM kilogramo…",
    )  # fmt: skip
    unidad_texto = models.CharField(
        "unidad", max_length=30, blank=True, help_text="Como se lee en los documentos: «pieza», «millar», «hora»."
    )
    clave_prod_serv = models.CharField(
        "clave de producto o servicio SAT", max_length=8, default=CLAVE_PROD_SERV_GENERICA,
        validators=[validar_clave_prod_serv], help_text="c_ClaveProdServ, 8 dígitos; 01010101 si ninguna aplica.",
    )  # fmt: skip
    precio = models.DecimalField("precio base", default=Decimal("0"), validators=[MinValueValidator(0)], **PRECIO)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    costo = models.DecimalField(
        "costo de referencia", null=True, blank=True, validators=[MinValueValidator(0)], **PRECIO
    )
    objeto_impuesto = models.CharField(
        "objeto de impuesto", max_length=2, choices=ObjetoImp.choices, default=ObjetoImp.C02
    )
    iva = models.CharField("IVA", max_length=6, choices=Iva.choices, default=Iva.TASA_16)
    ieps_tasa = models.DecimalField("tasa de IEPS", validators=_FRACCION, help_text="Fracción: 0.08 es 8 %.", **TASA)
    retiene_iva = models.DecimalField(
        "retención de IVA", validators=_FRACCION, help_text="Fracción: 0.106667 son dos terceras partes del 16 %.",
        **TASA,
    )  # fmt: skip
    retiene_isr = models.DecimalField(
        "retención de ISR", validators=_FRACCION, help_text="Fracción: 0.0125 es 1.25 % (RESICO).", **TASA
    )
    inventariable = models.BooleanField(default=True, help_text="Lleva existencias en el inventario.")
    activo = models.BooleanField(default=True)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("codigo", "nombre")  # texto.buscar, sin recalcular por fila

    class Meta:
        ordering = ["codigo"]
        # El orden de toda lista: la restricción única sobre Lower("codigo") no sirve para ORDER BY codigo.
        indexes = [models.Index(fields=["codigo"], name="dm_catalogo_codigo_orden")]
        constraints = [
            # «abc-1» y «ABC-1» son el mismo código, como lo compara la importación (djangom.importar). El mensaje
            # por campo lo da clean(); con ese error, full_clean ya no revisa esta restricción.
            models.UniqueConstraint(Lower("codigo"), name="dm_catalogo_codigo_unico"),
            models.CheckConstraint(condition=Q(precio__gte=0), name="dm_catalogo_precio_no_negativo"),
            models.CheckConstraint(
                condition=~Q(tipo="servicio", inventariable=True), name="dm_catalogo_servicio_no_inventariable"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.codigo} · {self.nombre}"

    def clean(self):
        self.codigo = " ".join((self.codigo or "").split())
        if self.tipo == Tipo.SERVICIO and self.inventariable:
            raise ValidationError({"inventariable": "Un servicio no lleva existencias: desmarca «inventariable»."})
        if self.codigo:
            iguales = Producto.objects.filter(codigo__iexact=self.codigo).exclude(pk=self.pk)
            if iguales.exists():
                raise ValidationError({"codigo": f"Ya hay un producto con el código «{iguales.first().codigo}»."})

    @property
    def sin_precio(self) -> bool:
        return not self.precio

    @property
    def unidad_legible(self) -> str:
        """El texto de la unidad, o el nombre de su clave SAT si no se escribió uno."""
        if self.unidad_texto:
            return self.unidad_texto
        return ClaveUnidad(self.unidad).label if self.unidad in ClaveUnidad.values else self.unidad

    def config_impuestos(self) -> dict:
        """La configuración fiscal que lee djangom.impuestos para calcular una partida (aquí no se calcula nada).

        {"objeto_impuesto": "02", "iva": "16" | "8" | "0" | "exento", "ieps_tasa": Decimal | None,
         "retiene_iva": Decimal | None, "retiene_isr": Decimal | None}; las tasas son fracciones (0.08 = 8 %).
        """
        return {
            "objeto_impuesto": self.objeto_impuesto,
            "iva": self.iva,
            "ieps_tasa": self.ieps_tasa,
            "retiene_iva": self.retiene_iva,
            "retiene_isr": self.retiene_isr,
        }


class ListaPrecios(models.Model):
    """Precios distintos al base para un grupo de clientes, una temporada o una moneda: «Mayoreo», «Distribuidores».

    Vigente entre `desde` y `hasta` (los dos incluidos; vacío es sin límite) y solo si está activa. Una sola es la
    lista por defecto: la que se usa cuando el documento no dice otra.
    """

    nombre = models.CharField(max_length=120, unique=True)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    desde = models.DateField("vigente desde", null=True, blank=True)
    hasta = models.DateField("vigente hasta", null=True, blank=True)
    activa = models.BooleanField(default=True)
    por_defecto = models.BooleanField("lista por defecto", default=False)
    notas = models.TextField(blank=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-por_defecto", "nombre"]
        verbose_name = "lista de precios"
        verbose_name_plural = "listas de precios"
        constraints = [
            models.UniqueConstraint(fields=["por_defecto"], condition=Q(por_defecto=True), name="dm_catalogo_una_lista_por_defecto"),
            models.CheckConstraint(
                condition=Q(desde__isnull=True) | Q(hasta__isnull=True) | Q(desde__lte=models.F("hasta")),
                name="dm_catalogo_vigencia_ordenada",
            ),
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        if self.desde and self.hasta and self.desde > self.hasta:
            raise ValidationError({"hasta": "La vigencia termina antes de empezar."})

    def vigente(self, fecha=None) -> bool:
        """Activa y con `fecha` (hoy si no se da) dentro de su vigencia."""
        fecha = fecha or timezone.localdate()
        return (
            self.activa and (self.desde is None or self.desde <= fecha) and (self.hasta is None or fecha <= self.hasta)
        )

    @property
    def estado(self) -> tuple[str, str]:
        """(texto, tono del chip) para las pantallas."""
        hoy = timezone.localdate()
        if not self.activa:
            return "Inactiva", "neutro"
        if self.hasta is not None and self.hasta < hoy:
            return "Vencida", "error"
        if self.desde is not None and self.desde > hoy:
            return "Por empezar", "aviso"
        return "Vigente", "bien"


class PrecioEnLista(models.Model):
    """El precio de un producto en una lista a partir de una cantidad: fijo, o un descuento en % sobre el base.

    Exactamente uno de los dos. La regla que elige el renglón vive en `djangom.catalogo.precios.precio_de`.
    """

    lista = models.ForeignKey(ListaPrecios, on_delete=models.CASCADE, related_name="precios")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="precios_en_lista")
    precio = models.DecimalField("precio fijo", null=True, blank=True, validators=[MinValueValidator(0)], **PRECIO)
    descuento = models.DecimalField(
        "descuento %", max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(Decimal("100"))],
        help_text="Sobre el precio base: 10 es 10 % menos.",
    )  # fmt: skip
    cantidad_minima = models.DecimalField(
        "desde (cantidad)", max_digits=14, decimal_places=4, default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0"))],
    )  # fmt: skip

    class Meta:
        ordering = ["lista", "producto__codigo", "cantidad_minima"]
        verbose_name = "precio en lista"
        verbose_name_plural = "precios en lista"
        constraints = [
            models.UniqueConstraint(fields=["lista", "producto", "cantidad_minima"], name="dm_catalogo_un_precio_por_escalon"),
            models.CheckConstraint(
                condition=Q(precio__isnull=False, descuento__isnull=True) | Q(precio__isnull=True, descuento__isnull=False),
                name="dm_catalogo_fijo_o_descuento",
            ),
        ]  # fmt: skip

    def __str__(self) -> str:
        return f"{self.lista} · {self.producto.codigo} desde {self.cantidad_minima.normalize():f}"

    @property
    def es_fijo(self) -> bool:
        return self.precio is not None

    def clean(self):
        if (self.precio is None) == (self.descuento is None):
            raise ValidationError("Escribe un precio fijo o un descuento, uno de los dos.")
        # El descuento es sobre el precio base, que está en la moneda del producto: en una lista de otra moneda el
        # resultado no sería un precio de esa lista.
        if self.descuento is not None and self.lista_id and self.producto_id:
            if self.lista.moneda != self.producto.moneda:
                raise ValidationError(
                    {"descuento": f"La lista es en {self.lista.moneda} y el producto en {self.producto.moneda}: "
                     "en otra moneda solo cabe un precio fijo."}
                )  # fmt: skip
