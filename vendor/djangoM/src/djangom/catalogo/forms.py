"""Formularios del catálogo. Validan lo que ve el usuario; la escritura la hace `servicios`."""

from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import ModelChoiceIterator

from djangom.formato import CampoNumero
from djangom.sat import ClaveUnidad

from . import servicios
from .models import Categoria, ListaPrecios, PrecioEnLista, Producto, Tipo, descendientes

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
SEIS = Decimal("0.000001")


def rutas() -> dict[int, str]:
    """{pk: «Padre › Hija»} de todas las categorías en una consulta (el label de cada opción subía por los padres)."""
    filas = {pk: (nombre, padre) for pk, nombre, padre in Categoria.objects.values_list("pk", "nombre", "padre_id")}
    resultado = {}
    for pk in filas:
        partes, actual, vistos = [], pk, set()
        while actual is not None and actual in filas and actual not in vistos:
            vistos.add(actual)
            nombre, actual = filas[actual]
            partes.append(nombre)
        resultado[pk] = " › ".join(reversed(partes))
    return resultado


class _IteradorPorRuta(ModelChoiceIterator):
    """Las opciones ordenadas como se lee el árbol («A», «A › B», «C»), con las rutas leídas en una sola consulta."""

    def __iter__(self):
        self.field.rutas = rutas()
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        for objeto in sorted(self.queryset, key=lambda o: self.field.rutas.get(o.pk, o.nombre).casefold()):
            yield self.choice(objeto)


class CategoriaChoice(forms.ModelChoiceField):
    """Cada categoría con su ruta: «Papelería › Tarjetas»."""

    iterator = _IteradorPorRuta

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("queryset", Categoria.objects.all())
        super().__init__(*args, **kwargs)
        self.rutas: dict[int, str] = {}

    def label_from_instance(self, obj):
        return self.rutas.get(obj.pk) or obj.ruta


class Porcentaje(forms.DecimalField):
    """Una tasa que el modelo guarda como fracción (0.08) y la persona escribe en por ciento (8).

    `prepare_value` solo convierte el Decimal que viene del modelo: lo que llega tecleado (texto) ya está en por
    ciento y se vuelve a pintar tal cual si el formulario tiene errores.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("min_value", Decimal("0"))
        kwargs.setdefault("max_value", Decimal("99.9999"))
        kwargs.setdefault("widget", CampoNumero)
        super().__init__(max_digits=8, decimal_places=4, **kwargs)

    def prepare_value(self, value):
        if isinstance(value, Decimal):
            return f"{(value * 100).normalize():f}"
        return value

    def clean(self, value):
        porcentaje = super().clean(value)
        return None if porcentaje is None else (porcentaje / 100).quantize(SEIS)


class ProductoForm(forms.ModelForm):
    categoria = CategoriaChoice(required=False, label="Categoría", empty_label="Sin categoría")
    ieps_tasa = Porcentaje(label="IEPS %", help_text="8 es 8 %. Vacío si no causa IEPS.")
    retiene_iva = Porcentaje(label="Retención de IVA %", help_text="10.6667 son dos terceras partes del 16 %.")
    retiene_isr = Porcentaje(label="Retención de ISR %", help_text="1.25 en RESICO; 10 en honorarios.")

    class Meta:
        model = Producto
        fields = [
            "tipo", "codigo", "nombre", "categoria", "unidad", "unidad_texto", "clave_prod_serv", "precio", "moneda",
            "costo", "objeto_impuesto", "iva", "ieps_tasa", "retiene_iva", "retiene_isr", "inventariable",
            "descripcion",
        ]  # fmt: skip
        widgets = {
            "unidad": forms.TextInput(attrs={"list": "dm-cat-unidades", "autocomplete": "off", "maxlength": 3}),
            "clave_prod_serv": forms.TextInput(attrs={"inputmode": "numeric", "pattern": "[0-9]{8}", "maxlength": 8}),
            "precio": CampoNumero(attrs={"min": "0"}, minimo=2),
            "costo": CampoNumero(attrs={"min": "0"}, minimo=2),
            "descripcion": forms.Textarea(attrs={"rows": 3}),
        }

    unidades = ClaveUnidad.choices

    def clean(self):
        datos = super().clean()
        # Un servicio nunca lleva existencias: se apaga solo en vez de devolver el formulario con un error.
        if datos.get("tipo") == Tipo.SERVICIO:
            datos["inventariable"] = False
            self.instance.inventariable = False
        return datos

    def datos(self) -> dict:
        return {campo: self.cleaned_data[campo] for campo in self.Meta.fields}


class CambiarPrecioForm(forms.Form):
    precio = forms.DecimalField(
        label="Precio base nuevo", min_value=0, max_digits=14, decimal_places=4,
        widget=CampoNumero(attrs={"min": "0"}, minimo=2),
    )  # fmt: skip
    nota = forms.CharField(label="Motivo", required=False, max_length=200, help_text="Queda en el historial.")


class CategoriaForm(forms.ModelForm):
    padre = CategoriaChoice(required=False, label="Dentro de", empty_label="Ninguna (primer nivel)")

    class Meta:
        model = Categoria
        fields = ["nombre", "padre", "orden", "activo"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            fuera = {self.instance.pk} | descendientes(self.instance.pk)  # no puede quedar dentro de sí misma
            self.fields["padre"].queryset = Categoria.objects.exclude(pk__in=fuera)

    def datos(self) -> dict:
        return {campo: self.cleaned_data[campo] for campo in self.Meta.fields}


class ListaForm(forms.ModelForm):
    class Meta:
        model = ListaPrecios
        fields = ["nombre", "moneda", "desde", "hasta", "activa", "por_defecto", "notas"]
        widgets = {"desde": FECHA, "hasta": FECHA, "notas": forms.Textarea(attrs={"rows": 2})}

    def validate_constraints(self):
        """La restricción de una sola lista por defecto la resuelve el servicio (le quita la marca a la otra)."""

    def datos(self) -> dict:
        return {campo: self.cleaned_data[campo] for campo in self.Meta.fields}


class _PrecioBase(forms.Form):
    precio = forms.DecimalField(
        label="Precio fijo", required=False, min_value=0, max_digits=14, decimal_places=4,
        widget=CampoNumero(attrs={"min": "0"}, minimo=2),
    )  # fmt: skip
    descuento = forms.DecimalField(
        label="Descuento %", required=False, min_value=Decimal("0.01"), max_value=100, max_digits=5, decimal_places=2,
        widget=CampoNumero(attrs={"min": "0", "max": "100"}),
    )  # fmt: skip
    cantidad_minima = forms.DecimalField(
        label="Desde (cantidad)", required=False, min_value=0, max_digits=14, decimal_places=4, initial=1,
        widget=CampoNumero(attrs={"min": "0"}),
    )  # fmt: skip

    def clean(self):
        datos = super().clean()
        if self.errors:
            return datos
        if datos.get("quitar"):
            return datos
        if (datos.get("precio") is None) == (datos.get("descuento") is None):
            raise ValidationError("Escribe un precio fijo o un descuento, uno de los dos.")
        if datos.get("cantidad_minima") is None:
            datos["cantidad_minima"] = Decimal("1")
        return datos


class PrecioNuevoForm(_PrecioBase):
    """Agregar un producto a la lista por su código (el renglón de abajo de la tabla)."""

    codigo = forms.CharField(label="Código del producto", max_length=40)
    field_order = ["codigo", "precio", "descuento", "cantidad_minima"]

    def clean_codigo(self):
        codigo = " ".join(self.cleaned_data["codigo"].split())
        producto = Producto.objects.filter(codigo__iexact=codigo).first()
        if producto is None:
            raise ValidationError(f"No hay un producto con el código «{codigo}».")
        self.producto = producto
        return codigo


class RenglonForm(_PrecioBase):
    """Una fila de la tabla editable (prefijo = pk del renglón)."""

    quitar = forms.BooleanField(required=False, label="Quitar")

    @classmethod
    def de(cls, renglon: PrecioEnLista, data=None):
        inicial = {"precio": renglon.precio, "descuento": renglon.descuento, "cantidad_minima": renglon.cantidad_minima}
        return cls(data, prefix=str(renglon.pk), initial=inicial)


class CopiarListaForm(forms.Form):
    nombre = forms.CharField(label="Nombre de la copia", max_length=120)

    def clean_nombre(self):
        nombre = " ".join(self.cleaned_data["nombre"].split())
        if ListaPrecios.objects.filter(nombre__iexact=nombre).exists():
            raise ValidationError("Ya hay una lista con ese nombre.")
        return nombre


class AjusteForm(forms.Form):
    categoria = CategoriaChoice(required=False, label="Categoría", empty_label="Todo el catálogo")
    subcategorias = forms.BooleanField(label="Incluir subcategorías", required=False, initial=True)
    porcentaje = forms.DecimalField(
        label="Ajuste %", max_digits=6, decimal_places=2,
        min_value=servicios.PORCENTAJE_MINIMO, max_value=servicios.PORCENTAJE_MAXIMO,
        help_text="5 sube 5 %; -3 baja 3 %.",
        widget=CampoNumero(),
    )  # fmt: skip
    redondeo = forms.ChoiceField(
        label="Redondear a", choices=[("centavos", "Centavos"), ("pesos", "Pesos enteros")], initial="centavos"
    )

    def clean_porcentaje(self):
        porcentaje = self.cleaned_data["porcentaje"]
        if porcentaje == 0:
            raise ValidationError("Un ajuste de 0 % no cambia nada.")
        return porcentaje


class FiltroProductos(forms.Form):
    q = forms.CharField(label="Buscar", required=False, max_length=120)
    categoria = CategoriaChoice(required=False, label="Categoría", empty_label="Todas")
    tipo = forms.ChoiceField(label="Tipo", required=False, choices=[("", "Todos"), *Tipo.choices])
    estado = forms.ChoiceField(
        label="Estado", required=False,
        choices=[("activos", "Activos"), ("archivados", "Archivados"), ("todos", "Todos")],
    )  # fmt: skip
