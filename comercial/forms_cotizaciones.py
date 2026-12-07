"""Formularios de las pantallas de cotizaciones: encabezado del editor, renglón de partida, cambio de estado,
conversión y acoplamiento. Validan lo que llega; la escritura es de comercial.servicios."""

from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto, PersonaDeContacto
from djangom.documentos.forms import FECHA, PartidaForm, UsuarioField, producto_de, renglones
from djangom.embudo.models import MotivoPerdida
from djangom.formato import CampoNumero

from nucleo.fotos import ACEPTA_HEIF, HEIF, a_jpeg
from nucleo.models import Familia, RazonSocial, TerminosCondiciones
from nucleo.roles import usuarios_que_venden

from .models import MONEDAS, EstadoCotizacion, TipoComponente, TipoPartida, UnidadMedida

E = EstadoCotizacion
MAX_PARTIDAS = 200
NO_ES_ACOPLAMIENTO = "Una pieza no puede ser otro acoplamiento: agrega sus piezas como filas de este."
# Las tasas que admite djangom.impuestos (nucleo.montos.etiqueta_iva).
FOTO_MAX_MB = 5
# Los que WeasyPrint pinta en el PDF con fotos, más HEIC (iPhone), que se guarda convertido a JPEG.
FOTO_FORMATOS = {"JPEG", "PNG", "WEBP", *HEIF}
TASAS_IVA = [("16", "16 %"), ("8", "8 % (región fronteriza)"), ("0", "0 %")]


def tasa_inicial(tasa) -> str:
    """La tasa como opción del select: 16.00 -> "16"; una que no está en la lista cae en 16."""
    etiqueta = format(Decimal(tasa).normalize(), "f")
    return etiqueta if etiqueta in dict(TASAS_IVA) else "16"


class ClienteField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return f"{obj.nombre} · {obj.rfc}" if obj.rfc else obj.nombre


class CotizacionForm(forms.Form):
    """Encabezado de la cotización. Los campos de djangom.ventas y los de comercial.Cotizacion van juntos; `datos()`
    los entrega como los recibe servicios.guardar_cotizacion."""

    cliente = ClienteField(queryset=Contacto.objects.none(), empty_label="Elige el cliente")
    persona = forms.ModelChoiceField(
        label="Contacto", queryset=PersonaDeContacto.objects.none(), required=False, empty_label="Sin contacto"
    )
    atencion_a = forms.CharField(label="Atención a", max_length=160, required=False,
                                 help_text="Si lo dejas vacío, el nombre del contacto.")  # fmt: skip
    vendedor = UsuarioField(queryset=get_user_model().objects.none(), required=False, empty_label="Sin vendedor")
    razon_social = forms.ModelChoiceField(label="Razón social emisora", queryset=RazonSocial.objects.none(),
                                          empty_label=None)  # fmt: skip
    fecha = forms.DateField(widget=FECHA)
    vigencia_dias = forms.IntegerField(label="Vigencia (días)", min_value=0, max_value=365)
    moneda = forms.ChoiceField(choices=MONEDAS)
    tipo_cambio = forms.DecimalField(label="Tipo de cambio", max_digits=10, decimal_places=4, required=False,
                                     min_value=Decimal("0"), widget=CampoNumero(attrs={"min": "0"}, minimo=4),
                                     help_text="Pesos por unidad de la moneda.")  # fmt: skip
    descuento_porcentaje = forms.DecimalField(label="Descuento global %", max_digits=5, decimal_places=2,
                                              min_value=0, max_value=100, required=False,
                                              widget=CampoNumero(attrs={"min": "0", "max": "100"}))  # fmt: skip
    aplica_iva = forms.BooleanField(label="Aplicar IVA", required=False,
                                    help_text="Sin IVA, el total es el subtotal con descuento.")  # fmt: skip
    tasa_iva = forms.TypedChoiceField(label="IVA %", choices=TASAS_IVA, coerce=Decimal, initial="16")
    condiciones_pago = forms.CharField(label="Condiciones de pago", max_length=200, required=False)
    tiempo_entrega = forms.CharField(label="Tiempo de entrega", max_length=200, required=False)
    lugar_entrega = forms.CharField(label="Lugar de entrega", max_length=200)
    etiquetas = forms.CharField(label="Etiquetas", max_length=300, required=False,
                                help_text="Separadas por coma, por ejemplo: proyecto, licitación.")  # fmt: skip
    terminos = forms.ModelChoiceField(label="Machote de términos", queryset=TerminosCondiciones.objects.none(),
                                      required=False, empty_label="Sin machote")  # fmt: skip
    terminos_texto = forms.CharField(label="Términos y condiciones", required=False,
                                     widget=forms.Textarea(attrs={"rows": 8}),
                                     help_text="En una cotización sin IVA, «más IVA» se imprime «sin IVA».")  # fmt: skip
    notas = forms.CharField(label="Notas y observaciones", required=False, widget=forms.Textarea(attrs={"rows": 3}),
                            help_text="Salen en el PDF.")  # fmt: skip
    notas_internas = forms.CharField(label="Notas internas", required=False, widget=forms.Textarea(attrs={"rows": 3}),
                                     help_text="No se imprimen.")  # fmt: skip
    levantamiento = forms.IntegerField(required=False, widget=forms.HiddenInput)
    oportunidad = forms.IntegerField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, clientes, levantamientos=None, vendedor_actual=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.levantamientos = levantamientos
        self.fields["cliente"].queryset = clientes
        self.fields["persona"].queryset = PersonaDeContacto.objects.filter(contacto__in=clientes)
        self.fields["vendedor"].queryset = usuarios_que_venden(conservar=[vendedor_actual])
        self.fields["razon_social"].queryset = RazonSocial.objects.activas()
        self.fields["terminos"].queryset = TerminosCondiciones.objects.filter(activo=True).select_related(
            "razon_social")  # fmt: skip

    def opciones_levantamiento(self):
        """Los levantamientos que se pueden ligar a la cotización, con su cliente, para que el select muestre solo los del
        cliente elegido. El ya ligado se ofrece siempre."""
        if self.levantamientos is None:
            return []
        actual = self.initial.get("levantamiento") or (self.data.get(self.add_prefix("levantamiento")) if self.is_bound else None)
        qs = self.levantamientos.filter(cliente__isnull=False).exclude(estado="no_viable")
        ligado = self.levantamientos.filter(pk=actual) if str(actual or "").isdigit() else self.levantamientos.none()
        return (qs | ligado).distinct().select_related("cliente", "persona").order_by("-fecha", "-pk")[:300]

    def personas(self):
        """Los contactos con su cliente, para que el select muestre solo los del cliente elegido."""
        return self.fields["persona"].queryset.select_related("contacto").order_by("contacto__nombre", "nombre")

    def clean(self):
        datos = super().clean()
        persona, cliente = datos.get("persona"), datos.get("cliente")
        if persona is not None and cliente is not None and persona.contacto_id != cliente.pk:
            self.add_error("persona", "Ese contacto es de otro cliente.")
        moneda, tc = datos.get("moneda"), datos.get("tipo_cambio")
        if moneda and moneda != "MXN" and not (tc and tc > 0):
            self.add_error("tipo_cambio", f"Escribe el tipo de cambio del {moneda}.")
        machote, razon = datos.get("terminos"), datos.get("razon_social")
        if machote is not None and machote.razon_social_id and razon and machote.razon_social_id != razon.pk:
            self.add_error("terminos", "Ese machote es de otra razón social.")
        if datos.get("levantamiento") and self.levantamientos is not None:
            datos["levantamiento"] = self.levantamientos.filter(pk=datos["levantamiento"]).first()
        else:
            datos["levantamiento"] = None
        lev = datos["levantamiento"]
        if lev is not None and cliente is not None and lev.cliente_id and lev.cliente_id != cliente.pk:
            self.add_error("levantamiento", "Ese levantamiento es de otro cliente.")
        return datos

    def datos(self) -> dict:
        d = self.cleaned_data
        persona = d.get("persona")
        etiquetas = [e.strip()[:40] for e in (d.get("etiquetas") or "").split(",") if e.strip()]
        datos = {
            "cliente": d["cliente"], "persona": persona,
            "atencion_a": d.get("atencion_a") or (persona.nombre if persona else ""),
            "vendedor": d.get("vendedor"), "fecha": d["fecha"], "vigencia_dias": d["vigencia_dias"],
            "moneda": d["moneda"], "tipo_cambio": d.get("tipo_cambio") if d["moneda"] != "MXN" else Decimal("1"),
            "descuento_porcentaje": d.get("descuento_porcentaje") or Decimal("0"),
            "aplica_iva": d.get("aplica_iva", False), "tasa_iva": d.get("tasa_iva") or Decimal("16"),
            "condiciones_pago": d.get("condiciones_pago", ""), "tiempo_entrega": d.get("tiempo_entrega", ""),
            "lugar_entrega": d["lugar_entrega"],
            "etiquetas": list(dict.fromkeys(etiquetas))[:10], "terminos": d.get("terminos"),
            "terminos_texto": d.get("terminos_texto", ""), "notas": d.get("notas", ""),
            "notas_internas": d.get("notas_internas", ""),
        }  # fmt: skip
        if d.get("levantamiento"):
            datos["levantamiento"] = d["levantamiento"]
        return datos


class PartidaCotizacionForm(PartidaForm):
    """El renglón de djangom.documentos (lo que espera captura.js) más lo de COEBSA. El descuento es global (hueco 2
    de djangoM): no va por renglón. `id` es la partida guardada: de ahí se conserva su acoplamiento."""

    descuento_porcentaje = None
    tipo = forms.ChoiceField(choices=TipoPartida.choices, required=False)
    marca = forms.CharField(max_length=60, required=False,
                            widget=forms.TextInput(attrs={"list": "co-marcas", "autocomplete": "off"}))  # fmt: skip
    unidad = forms.ChoiceField(label="Unidad de medida", required=False,
                               choices=[("", "La del producto"), *UnidadMedida.choices])  # fmt: skip
    # Opciones de Configuración › Familias de productos; vacía, la del producto (comercial.servicios).
    familia = forms.ChoiceField(required=False)
    tiempo_entrega = forms.CharField(label="Entrega", max_length=120, required=False,
                                     widget=forms.TextInput(attrs={"placeholder": "Inmediato, 4 semanas…"}))  # fmt: skip
    # El último precio que puso la suma del acoplamiento: si `precio_unitario` sigue igual (o vacío), nadie lo escribió.
    precio_auto = forms.CharField(max_length=30, required=False, widget=forms.HiddenInput)
    # Margen (%) sobre el costo para sugerir el precio; solo lo ve y lo manda quien ve costos (vistas_cotizaciones_editor._con_margen_guardado).
    margen_porcentaje = forms.DecimalField(label="Margen (%)", max_digits=6, decimal_places=2, min_value=0,
                                           max_value=Decimal("9999.99"), required=False,
                                           widget=CampoNumero(attrs={"min": "0"}))  # fmt: skip
    # El último texto que puso el cálculo: si `tiempo_entrega` sigue igual, nadie lo escribió a mano.
    entrega_auto = forms.CharField(max_length=120, required=False, widget=forms.HiddenInput)
    notas_internas = forms.CharField(label="Nota interna", required=False, max_length=1000,
                                     widget=forms.Textarea(attrs={"rows": 1}))  # fmt: skip
    imagen = forms.ImageField(label="Foto", required=False,
                              widget=forms.FileInput(attrs={"accept": f"image/jpeg,image/png,image/webp,{ACEPTA_HEIF}",
                                                            "data-co-foto": "", "class": "co-acop-archivo"}),
                              help_text=f"JPG, PNG, WEBP o HEIC de hasta {FOTO_MAX_MB} MB. Sale en el PDF con fotos.")  # fmt: skip
    quitar_imagen = forms.BooleanField(label="Quitar foto", required=False,
                                       widget=forms.CheckboxInput(attrs={"data-co-foto-quitar": ""}))  # fmt: skip

    def __init__(self, *args, familias=None, **kwargs):
        """`familias`: (opciones activas, {clave: nombre} de todas), leídas una vez para todos los renglones."""
        super().__init__(*args, **kwargs)
        activas, todas = familias if familias is not None else familias_del_editor()
        opciones = [("", "La del producto"), *activas]
        # La que ya tiene el renglón se conserva aunque la hayan desactivado después.
        actual = (self.data.get(self.add_prefix("familia")) if self.is_bound else self.initial.get("familia")) or ""
        if actual in todas and actual not in dict(activas):
            opciones.append((actual, f"{todas[actual]} (inactiva)"))
        self.fields["familia"].choices = opciones

    def clean_imagen(self):
        foto = self.cleaned_data.get("imagen")
        if not foto:
            return foto
        if foto.size > FOTO_MAX_MB * 1024 * 1024:
            raise ValidationError(f"La foto pesa más de {FOTO_MAX_MB} MB.")
        formato = getattr(getattr(foto, "image", None), "format", None)
        if formato not in FOTO_FORMATOS:
            raise ValidationError("La foto debe ser JPG, PNG, WEBP o HEIC.")
        return a_jpeg(foto)


class PartidasBase(forms.BaseFormSet):
    def clean(self):
        if self.total_form_count() > MAX_PARTIDAS:
            raise ValidationError(f"Una cotización lleva hasta {MAX_PARTIDAS} partidas.")


def familias_del_editor() -> tuple[list, dict]:
    todas = Familia.nombres()
    return Familia.opciones(), todas


def partidas_formset(*args, **kwargs):
    kwargs.setdefault("form_kwargs", {"familias": familias_del_editor()})
    clase = forms.formset_factory(PartidaCotizacionForm, formset=PartidasBase, extra=0, can_delete=True,
                                  can_order=True, max_num=MAX_PARTIDAS, absolute_max=MAX_PARTIDAS + 1)  # fmt: skip
    kwargs.setdefault("prefix", "partidas")
    return clase(*args, **kwargs)


def _precio_sin_tocar(datos) -> bool:
    """Si el precio del renglón es el que puso el sistema (la suma del acoplamiento) y nadie lo cambió a mano."""
    precio, auto = datos.get("precio_unitario"), (datos.get("precio_auto") or "").strip()
    if precio is None:
        return True
    try:
        return bool(auto) and Decimal(auto) == precio
    except ArithmeticError:
        return False


def filas_de(formset, componentes_de=None, imagenes_de=None, fichas_de=None) -> list[tuple]:
    """[(form, dict de partida para servicios)] en orden, sin quitados, vacíos ni renglones con error de forma.
    `componentes_de(id)` e `imagenes_de(id)` devuelven el acoplamiento y la foto guardados de la partida `id` de esta
    cotización (se conservan al editar; un id ajeno no encuentra nada)."""
    filas = []
    for form in renglones(formset):
        datos = getattr(form, "cleaned_data", {})
        if form.errors or not datos or form.vacia():
            continue
        producto = producto_de(datos)
        if producto is False:
            form.add_error("buscar", f"No hay un producto con el código «{datos['buscar'].strip()}».")
        if datos.get("cantidad") is None:
            form.add_error("cantidad", "Escribe la cantidad.")
        if form.errors:
            continue
        partida = {
            "producto": producto, "descripcion": datos.get("descripcion") or "", "cantidad": datos["cantidad"],
            "precio_unitario": datos.get("precio_unitario"),
            "precio_automatico": _precio_sin_tocar(datos),
            "margen_porcentaje": datos.get("margen_porcentaje"),
            "tipo": datos.get("tipo") or (TipoPartida.CATALOGO if producto else TipoPartida.LIBRE),
            "marca": datos.get("marca") or "", "unidad": datos.get("unidad") or "",
            "familia": datos.get("familia") or "", "tiempo_entrega": datos.get("tiempo_entrega") or "",
            "entrega_automatica": datos.get("tiempo_entrega") == datos.get("entrega_auto"),
            "notas_internas": datos.get("notas_internas") or "",
        }  # fmt: skip
        if componentes_de and datos.get("id"):
            partida["componentes"] = componentes_de(datos["id"])
        if datos.get("imagen"):
            partida["imagen"] = datos["imagen"]
        elif not datos.get("quitar_imagen") and imagenes_de and datos.get("id"):
            partida["imagen"] = imagenes_de(datos["id"])
        if fichas_de and datos.get("id"):
            partida["observaciones"], partida["datos_tecnicos"] = fichas_de(datos["id"])
        filas.append((form, partida))
    return filas


class EstadoForm(forms.Form):
    destino = forms.ChoiceField(choices=E.choices)
    motivo = forms.CharField(label="Motivo", max_length=200, required=False)
    motivo_lista = forms.ModelChoiceField(label="Motivo", queryset=MotivoPerdida.objects.filter(activo=True),
                                          required=False, empty_label="Elige el motivo")  # fmt: skip
    competidor = forms.CharField(label="Competidor", max_length=120, required=False)

    def clean(self):
        datos = super().clean()
        elegido = datos.get("motivo_lista")
        texto = (datos.get("motivo") or "").strip()
        if elegido is not None:
            datos["motivo"] = f"{elegido.nombre}: {texto}" if texto else elegido.nombre
        if datos.get("destino") in (E.PERDIDA, E.RECHAZADA, E.CANCELADA) and not datos.get("motivo"):
            self.add_error("motivo", "Escribe el motivo.")
        return datos


ACCIONES_CONVERSION = [
    ("remision", "Entregar del almacén (remisión)"),
    ("ot", "Orden de trabajo para taller"),
    ("apartado", "Apartar sin entregar"),
    ("compra", "Solicitar compra"),
    ("ninguna", "Sin acción (servicio, flete)"),
]


class ConvertirForm(forms.Form):
    """OC del cliente y, por partida, `accion_<pk>` y `cantidad_<pk>` (con la sugerida y la cantidad de inicial)."""

    oc_cliente = forms.CharField(label="OC del cliente", max_length=60)

    def __init__(self, *args, partidas, **kwargs):
        super().__init__(*args, **kwargs)
        self.partidas = partidas
        for p in partidas:
            self.fields[f"accion_{p.pk}"] = forms.ChoiceField(label="Acción", choices=ACCIONES_CONVERSION,
                                                              initial=p.sugerida)  # fmt: skip
            self.fields[f"cantidad_{p.pk}"] = forms.DecimalField(
                label="Cantidad", max_digits=14, decimal_places=4, min_value=0, initial=p.cantidad.normalize(),
                widget=CampoNumero(attrs={"min": "0"}),
            )  # fmt: skip

    def renglones(self):
        return [(p, self[f"accion_{p.pk}"], self[f"cantidad_{p.pk}"]) for p in self.partidas]

    def acciones(self) -> list[dict]:
        return [
            {"partida": p, "accion": self.cleaned_data[f"accion_{p.pk}"], "cantidad": self.cleaned_data[f"cantidad_{p.pk}"]}
            for p in self.partidas
        ]  # fmt: skip


class ComponenteForm(forms.Form):
    producto = forms.ModelChoiceField(queryset=Producto.objects.filter(activo=True), required=False,
                                      widget=forms.HiddenInput,
                                      error_messages={"invalid_choice": "Ese producto ya no está activo: elige otro o quita la fila."})  # fmt: skip
    buscar = forms.CharField(label="Producto", max_length=200, required=False,
                             widget=forms.TextInput(attrs={"placeholder": "Código o nombre", "autocomplete": "off"}))  # fmt: skip
    descripcion = forms.CharField(label="Descripción", max_length=300, required=False)
    cantidad = forms.DecimalField(max_digits=14, decimal_places=4, min_value=Decimal("0.0001"), required=False,
                                  widget=CampoNumero(attrs={"min": "0"}))  # fmt: skip
    costo_unitario = forms.DecimalField(label="Costo unitario", max_digits=14, decimal_places=4, min_value=0,
                                        required=False, widget=CampoNumero(attrs={"min": "0"}, minimo=2))  # fmt: skip
    moneda = forms.ChoiceField(choices=MONEDAS, initial="MXN")
    requiere_compra = forms.BooleanField(label="Requiere compra", required=False)
    # Las marcas del catálogo como sugerencia (datalist «co-marcas» de la pantalla de acoplamiento); se puede escribir otra.
    marca = forms.CharField(max_length=60, required=False,
                            widget=forms.TextInput(attrs={"list": "co-marcas", "autocomplete": "off"}))  # fmt: skip
    tipo = forms.ChoiceField(choices=TipoComponente.choices, initial=TipoComponente.PIEZA, required=False)
    # La foto propia de la pieza: la subida ahora, o la ya guardada (su nombre viaja oculto). Sin ninguna se ve la del
    # producto, que esta foto nunca modifica.
    imagen = forms.ImageField(label="Foto", required=False,
                              widget=forms.FileInput(attrs={"accept": f"image/jpeg,image/png,image/webp,{ACEPTA_HEIF}",
                                                            "data-co-acop-foto": "", "class": "co-acop-archivo"}))  # fmt: skip
    imagen_actual = forms.CharField(required=False, widget=forms.HiddenInput)
    quitar_imagen = forms.BooleanField(label="Usar la del producto", required=False,
                                       widget=forms.CheckboxInput(attrs={"data-co-acop-foto-quitar": ""}))  # fmt: skip
    notas = forms.CharField(max_length=500, required=False)

    def __init__(self, *args, conservar=(), imagenes=(), **kwargs):
        """`conservar`: los productos que ya usa la partida; su pieza se puede volver a guardar aunque se hayan desactivado.
        `imagenes`: las fotos propias que ya tienen las piezas de la partida (lo único que `imagen_actual` puede nombrar)."""
        super().__init__(*args, **kwargs)
        self.imagenes = set(imagenes)
        # Un acoplamiento no lleva otro acoplamiento: el tipo solo se ofrece a la pieza que ya lo traía, para corregirla.
        self.fields["tipo"].choices = [(v, e) for v, e in TipoComponente.choices
                                       if v != TipoComponente.ACOPLAMIENTO or self.initial.get("tipo") == v]  # fmt: skip
        self.fields["tipo"].error_messages["invalid_choice"] = NO_ES_ACOPLAMIENTO
        if conservar:
            self.fields["producto"].queryset |= Producto.objects.filter(pk__in=conservar)

    def clean_tipo(self):
        tipo = self.cleaned_data.get("tipo")
        if tipo == TipoComponente.ACOPLAMIENTO:
            raise ValidationError(NO_ES_ACOPLAMIENTO)
        return tipo

    def clean_imagen(self):
        foto = self.cleaned_data.get("imagen")
        if not foto:
            return foto
        if foto.size > FOTO_MAX_MB * 1024 * 1024:
            raise ValidationError(f"La foto pesa más de {FOTO_MAX_MB} MB.")
        formato = getattr(getattr(foto, "image", None), "format", None)
        if formato not in FOTO_FORMATOS:
            raise ValidationError("La foto debe ser JPG, PNG, WEBP o HEIC.")
        return a_jpeg(foto)

    def clean_imagen_actual(self):
        nombre = (self.cleaned_data.get("imagen_actual") or "").strip()
        # Un nombre que no es de una foto de esta partida se ignora: no se puede apuntar a otro archivo del servidor.
        return nombre if nombre in self.imagenes else ""

    def clean(self):
        datos = super().clean()
        buscar = (datos.get("buscar") or "").strip()
        if not buscar:
            # Sin JavaScript nadie vacía el campo oculto: el buscador en blanco es lo que el usuario dejó.
            datos["producto"] = None
        elif not datos.get("producto"):
            codigo = buscar.split(" · ", 1)[0].strip()
            datos["producto"] = self.fields["producto"].queryset.filter(codigo__iexact=codigo).first()
            if datos["producto"] is None:
                self.add_error("buscar", f"No hay un producto con el código «{codigo}». Elígelo de la lista o, si no está "
                                          "inventariado, deja este campo vacío y escribe la descripción.")  # fmt: skip
        return datos

    def vacio(self) -> bool:
        d = getattr(self, "cleaned_data", {})
        return not (d.get("producto") or (d.get("descripcion") or "").strip())

    def componente(self) -> dict:
        """La pieza a guardar. Lo que se dejó vacío lo completa el producto: su marca y su costo ya registrados (con su
        moneda); la foto, la subida o la que ya tenía; si no, ninguna propia y se ve la del producto."""
        from .servicios import _marca_de, costo_de_producto

        d = self.cleaned_data
        producto = d.get("producto")
        costo, moneda = d.get("costo_unitario"), d["moneda"]
        if costo is None and (registrado := costo_de_producto(producto)):
            costo, moneda = registrado
        imagen = d.get("imagen") or ("" if d.get("quitar_imagen") else d.get("imagen_actual", ""))
        return {
            "producto": producto, "descripcion": (d.get("descripcion") or "").strip(),
            "cantidad": d.get("cantidad") or Decimal("1"), "costo_unitario": costo or Decimal("0"),
            "moneda": moneda, "requiere_compra": d.get("requiere_compra", False),
            "marca": (d.get("marca") or "").strip() or _marca_de(producto), "tipo": d.get("tipo") or TipoComponente.PIEZA,
            "imagen": imagen, "notas": d.get("notas", ""),
        }  # fmt: skip


# captura.js solo conoce `partidas-TOTAL_FORMS`: las piezas usan ese prefijo para reutilizarlo sin tocar djangoM.
PREFIJO_COMPONENTES = "partidas"
# Sin tope en la pantalla; este solo protege al servidor. config.settings.DATA_UPLOAD_MAX_NUMBER_FIELDS lo alcanza.
MAX_COMPONENTES = 500
ComponentesFormSet = forms.formset_factory(ComponenteForm, extra=1, can_delete=True, max_num=MAX_COMPONENTES,
                                           absolute_max=MAX_COMPONENTES, validate_max=True)  # fmt: skip


def filas_capturadas(formset) -> list[dict]:
    """Las filas de un POST tal como se escribieron, para volver a pintarlas sin guardar ni validar. Se descartan las
    quitadas y las que no traen pieza."""
    campos = ("producto", "buscar", "descripcion", "cantidad", "costo_unitario", "moneda", "requiere_compra", "marca",
              "tipo", "imagen_actual", "notas")  # fmt: skip
    filas = []
    for forma in formset.forms:
        fila = {campo: forma[campo].value() for campo in campos}
        if not forma["DELETE"].value() and any(fila[c] for c in ("producto", "buscar", "descripcion", "costo_unitario")):
            filas.append(fila)
    return filas


class PaqueteForm(forms.Form):
    guardar_como = forms.CharField(label="Guardar también como acoplamiento frecuente", max_length=120,
                                   required=False, help_text="Nombre del acoplamiento; uno existente se actualiza.")  # fmt: skip
