"""Formularios de los catálogos. Los datos del contacto son el ContactoForm de djangom.contactos (con sus avisos de
duplicados y las reglas fiscales del SAT); aquí, las fichas de COEBSA, las altas rápidas y el producto."""

from django import forms
from django.db.models import Q
from djangom.contactos.forms import ResponsableField
from djangom.contactos.models import Tipo
from djangom.inventario.models import Almacen
from djangom.sat import RegimenFiscal, normalizar_rfc

from abasto.models import FichaProveedor
from almacen.models import CLAVE_ANAQUEL, Equivalencia, FichaProducto, Marca, Ubicacion
from comercial import ficha_tecnica
from comercial.models import FichaCliente
from nucleo.models import Familia
from nucleo.roles import usuarios_que_venden

MONEDAS = [("MXN", "MXN"), ("USD", "USD"), ("EUR", "EUR")]
SIN_FAMILIA = ("", "Sin familia")
# Ubicaciones del producto: valores de la lista de cada renglón que no son el pk de una ubicación.
ANAQUEL, NUEVA, MAX_UBICACIONES = "anaquel", "nueva", 8
FUENTES = [("", "Sin fuente"), ("proveedor", "Proveedor"), ("cliente", "Cliente"), ("fabricante", "Fabricante")]


def _tipo_por_rfc(rfc: str) -> str:
    return Tipo.PERSONA if len(normalizar_rfc(rfc)) == 13 else Tipo.EMPRESA


CAMPOS_DE_CONTACTO = ("correo", "telefono")


def exigir_correo_y_telefono(form) -> None:
    """Alta manual de un cliente o de una persona de contacto: el correo y el teléfono son obligatorios para poder
    mandar la cotización y llamar. Solo en el alta: la edición de los registros viejos sin ellos no se bloquea, y la
    importación desde Excel (importaciones.py) no pasa por estos formularios."""
    for campo in CAMPOS_DE_CONTACTO:
        form.fields[campo].required = True


def faltan_datos_de_contacto(contacto) -> list[str]:
    """Los datos de contacto que le faltan a un registro ya guardado, para el aviso de la edición."""
    nombres = {"correo": "correo", "telefono": "teléfono"}
    return [nombres[c] for c in CAMPOS_DE_CONTACTO if not (getattr(contacto, c, "") or "").strip()]


class RapidoForm(forms.Form):
    """Alta rápida de cliente o proveedor: lo mínimo; el resto se completa en la ficha."""

    nombre = forms.CharField(label="Razón social", max_length=200)
    rfc = forms.CharField(label="RFC", max_length=20, required=False,
                          widget=forms.TextInput(attrs={"autocapitalize": "characters", "spellcheck": "false"}))
    regimen_fiscal = forms.ChoiceField(label="Régimen fiscal", required=False)
    cp_fiscal = forms.CharField(label="Código postal fiscal", max_length=5, required=False,
                                widget=forms.TextInput(attrs={"inputmode": "numeric"}))
    telefono = forms.CharField(label="Teléfono", max_length=40, required=False,
                               widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel"}))
    correo = forms.EmailField(label="Correo", required=False)
    persona = forms.CharField(label="Persona de contacto", max_length=160, required=False)
    etiquetas = forms.CharField(label="Etiquetas", max_length=300, required=False, help_text="Separadas por coma.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["regimen_fiscal"].choices = [("", "Sin régimen")] + [
            (r.value, f"{r.value} · {r.label}") for r in RegimenFiscal
        ]

    def datos_contacto(self) -> dict:
        d = self.cleaned_data
        return {"tipo": _tipo_por_rfc(d["rfc"]), "nombre": d["nombre"].strip(), "rfc": d["rfc"],
                "regimen_fiscal": d["regimen_fiscal"], "cp_fiscal": d["cp_fiscal"], "telefono": d["telefono"],
                "correo": d["correo"]}  # fmt: skip

    def datos_persona(self) -> dict:
        # La persona del alta rápida es quien contesta ese teléfono y ese correo: los hereda.
        d = self.cleaned_data
        return {"nombre": d["persona"].strip(), "telefono": d["telefono"], "correo": d["correo"]}

    def lista_etiquetas(self) -> list[str]:
        return [n for n in (" ".join(p.split()) for p in self.cleaned_data["etiquetas"].split(",")) if n]


class ClienteRapidoForm(RapidoForm):
    vendedor = ResponsableField(queryset=None, required=False, empty_label="Sin asignar", label="Vendedor asignado")

    field_order = ["nombre", "rfc", "regimen_fiscal", "cp_fiscal", "telefono", "correo", "persona", "vendedor"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vendedor"].queryset = usuarios_que_venden()
        exigir_correo_y_telefono(self)


class ProveedorRapidoForm(RapidoForm):
    marcas = forms.CharField(label="Marcas que surte", max_length=300, required=False, help_text="Separadas por coma.")

    def lista_marcas(self) -> list[str]:
        return [n for n in (" ".join(p.split()) for p in self.cleaned_data["marcas"].split(",")) if n]


class FichaClienteForm(forms.ModelForm):
    prefix = "ficha"

    class Meta:
        model = FichaCliente
        fields = ["codigo", "condiciones_pago", "dias_credito", "limite_credito", "moneda", "es_cuenta_clave",
                  "portal_activo", "portal_mostrar_cantidad"]  # fmt: skip
        help_texts = {"codigo": "Vacío: el siguiente consecutivo.",
                      "portal_activo": "Si está apagado, sus usuarios no ven ninguna información.",
                      "portal_mostrar_cantidad": "Por defecto solo ve el semáforo de disponibilidad."}  # fmt: skip

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["codigo"].required = False

    def datos(self) -> dict:
        return {c: self.cleaned_data[c] for c in self.Meta.fields}


class FichaProveedorForm(forms.ModelForm):
    prefix = "ficha"
    marcas = forms.ModelMultipleChoiceField(queryset=Marca.objects.filter(activa=True), required=False,
                                            widget=forms.CheckboxSelectMultiple, label="Marcas que surte")
    marcas_nuevas = forms.CharField(label="Marcas nuevas", max_length=300, required=False,
                                    help_text="Separadas por coma.")

    class Meta:
        model = FichaProveedor
        fields = ["moneda", "dias_credito", "tiempo_entrega_dias", "descuento_fijo", "marcas"]

    def datos(self) -> dict:
        return {c: self.cleaned_data[c] for c in ("moneda", "dias_credito", "tiempo_entrega_dias", "descuento_fijo")}

    def lista_marcas(self) -> list:
        from .servicios import marca_por_nombre

        nuevas = [marca_por_nombre(n) for n in self.cleaned_data["marcas_nuevas"].split(",") if n.strip()]
        return [*self.cleaned_data["marcas"], *nuevas]


class ProductoForm(forms.Form):
    """Datos generales del producto (djangom.catalogo.Producto). La clave se escribe en el alta; en la edición solo
    la ve como campo quien tiene la bandera «clave_producto» (nucleo.roles)."""

    especial = forms.BooleanField(label="Pieza especial / no inventariada", required=False,
                                  help_text="Va directo a compra al aceptar la cotización; no lleva existencias.")
    codigo = forms.CharField(label="Clave", max_length=40, required=False,
                             help_text="Obligatoria salvo pieza especial (vacía: ESP-NNNN).")
    nombre = forms.CharField(label="Descripción", max_length=200)
    descripcion = forms.CharField(label="Notas", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    unidad_texto = forms.CharField(label="Unidad", max_length=30, initial="PZA", required=False,
                                   help_text="Vacía: se guarda como PZA.")
    precio = forms.DecimalField(label="Precio de lista", max_digits=14, decimal_places=4, min_value=0, required=False)
    moneda = forms.ChoiceField(label="Moneda del precio", choices=MONEDAS, initial="MXN")
    activo = forms.BooleanField(label="Activo", required=False, initial=True)

    def __init__(self, *args, alta: bool = True, cambiar_clave: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        if not alta and not cambiar_clave:
            del self.fields["codigo"]
        elif not alta:
            # Las partidas de los documentos guardan la clave como texto: lo ya emitido no cambia.
            self.fields["codigo"].required = True
            self.fields["codigo"].help_text = ("Cambia en los documentos nuevos; los ya emitidos conservan la clave "
                                               "impresa.")  # fmt: skip

    def clean_unidad_texto(self):
        return self.cleaned_data["unidad_texto"].strip() or "PZA"

    def clean(self):
        datos = super().clean()
        if "codigo" in self.fields and not datos.get("especial") and not (datos.get("codigo") or "").strip():
            self.add_error("codigo", "Escribe la clave o marca la pieza como especial.")
        return datos

    def datos(self) -> dict:
        d = self.cleaned_data
        datos = {"nombre": d["nombre"], "descripcion": d["descripcion"], "unidad_texto": d["unidad_texto"],
                 "precio": d["precio"] or 0, "moneda": d["moneda"], "activo": d["activo"],
                 "inventariable": not d["especial"]}  # fmt: skip
        if "codigo" in self.fields:
            datos["codigo"] = d["codigo"]
        return datos


MARCA_NUEVA = "+nueva"


class FichaProductoForm(forms.ModelForm):
    prefix = "ficha"
    # Las opciones salen de Configuración › Familias de productos (nucleo.Familia); se ponen en __init__.
    familia = forms.ChoiceField(required=False)
    # El desplegable de marcas del catálogo, con «+ Agregar marca» al final: esa opción pide el nombre de la nueva
    # (`marca_nueva`), que se crea al guardar. Escribir una marca nueva con otra opción elegida también la usa.
    marca = forms.ChoiceField(label="Marca", required=False)
    marca_nueva = forms.CharField(label="Nombre de la marca nueva", max_length=80, required=False,
                                  help_text="Escríbela y se agrega al catálogo de marcas al guardar.")
    minimo = forms.DecimalField(label="Existencia mínima", max_digits=14, decimal_places=3, min_value=0,
                                required=False, help_text="Cero o vacío: sin alarma de mínimo.")

    class Meta:
        model = FichaProducto
        fields = ["linea", "familia", "descripcion_corta", "es_equipo", "margen_sugerido",
                  "costo_ultimo", "moneda_costo", "imagen", "nota_ubicacion"]  # fmt: skip

    field_order = ["marca", "marca_nueva", "linea", "familia", "descripcion_corta", "es_equipo", "margen_sugerido",
                   "costo_ultimo", "moneda_costo", "imagen", "nota_ubicacion"]

    def __init__(self, *args, ver_costos: bool = True, almacen=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Especificaciones técnicas: las de cada familia (comercial.ficha_tecnica.POR_FAMILIA), con prefijo «tec_». Se
        # crean todas; la pantalla muestra las de la familia elegida y al guardar solo cuentan esas.
        guardados = self.instance.datos_tecnicos or {}
        etiquetas = {c: e for grupos in ficha_tecnica.POR_FAMILIA.values() for _, campos in grupos for c, e in campos}
        for clave in ficha_tecnica.CAMPOS_TECNICOS:
            self.fields[f"tec_{clave}"] = forms.CharField(
                label=etiquetas[clave], required=False, max_length=60, initial=guardados.get(clave, ""))
        self.extras = []
        actual = self.instance.marca_id
        marcas = Marca.objects.filter(Q(activa=True) | Q(pk=actual)).order_by("nombre")
        self.fields["marca"].choices = [("", "Sin marca"), *((str(m.pk), m.nombre) for m in marcas),
                                        (MARCA_NUEVA, "+ Agregar marca")]  # fmt: skip
        self.initial.setdefault("marca", str(actual) if actual else "")
        self.fields["familia"].choices = [SIN_FAMILIA, *Familia.opciones(conservar=self.instance.familia or "")]
        if not ver_costos:
            del self.fields["costo_ultimo"], self.fields["moneda_costo"]
        # Ubicaciones del producto: cada una es «Anaquel» (por defecto) u otra del almacén, o una nueva que se añade ahí
        # mismo, más un nivel de texto libre. Las que tiene más un renglón vacío; «Añadir ubicación» muestra otro.
        self.actuales = list(self.instance.ubicaciones.select_related("ubicacion__almacen")) if self.instance.pk else []
        self.almacen = almacen
        self.n_visibles = max(2, len(self.actuales) + 1)
        opciones = self._opciones_de_ubicacion()
        for i in range(MAX_UBICACIONES):
            actual = self.actuales[i] if i < len(self.actuales) else None
            inicial = ""
            if actual is not None:
                inicial = ANAQUEL if actual.ubicacion.clave == CLAVE_ANAQUEL else str(actual.ubicacion_id)
            self.fields[f"ubicacion_{i}"] = forms.ChoiceField(
                choices=opciones, required=False, label="Ubicación" if i == 0 else f"Ubicación {i + 1}",
                initial=inicial or ANAQUEL)  # fmt: skip
            self.fields[f"ubicacion_nueva_{i}"] = forms.CharField(
                label="Nombre de la ubicación nueva", max_length=30, required=False,
                widget=forms.TextInput(attrs={"placeholder": "Pasillo 2, Bodega…"}))  # fmt: skip
            self.fields[f"nivel_{i}"] = forms.CharField(
                label="Nivel", max_length=20, required=False, initial=actual.nivel if actual else "",
                widget=forms.TextInput(attrs={"placeholder": "Nivel, p. ej. 2 o A-3"}))  # fmt: skip

    def _opciones_de_ubicacion(self) -> list[tuple[str, str]]:
        """«Anaquel» primero (es la de siempre), las demás ubicaciones del almacén, «Añadir ubicación…» y, para quitar un
        renglón, «Sin ubicación». Lo ya guardado se ofrece aunque esté inactivo."""
        propias = {u.ubicacion_id for u in self.actuales}
        qs = Ubicacion.objects.filter(Q(activa=True) | Q(pk__in=propias)).exclude(clave=CLAVE_ANAQUEL)
        qs = qs.select_related("almacen")
        return [(ANAQUEL, "Anaquel"), *((str(u.pk), str(u)) for u in qs), (NUEVA, "Añadir ubicación…"),
                ("", "Sin ubicación")]  # fmt: skip

    def campos_generales(self):
        return [c for c in self.visible_fields() if not c.name.startswith(("tec_", "ubicacion_", "nivel_"))]

    def filas_de_ubicacion(self):
        """[{n, ubicacion, nueva, nivel, visible}] de los renglones de ubicación para pintarlos."""
        con_datos = {i for i in range(MAX_UBICACIONES)
                     if self.is_bound and (self.data.get(self.add_prefix(f"nivel_{i}"))
                                           or self.data.get(self.add_prefix(f"ubicacion_nueva_{i}")))}  # fmt: skip
        visibles = max(self.n_visibles, *(i + 1 for i in con_datos)) if con_datos else self.n_visibles
        return [{"n": i, "ubicacion": self[f"ubicacion_{i}"], "nueva": self[f"ubicacion_nueva_{i}"],
                 "nivel": self[f"nivel_{i}"], "visible": i < visibles} for i in range(MAX_UBICACIONES)]  # fmt: skip

    def familia_actual(self) -> str:
        """La familia que se está viendo: la enviada si el formulario viene de un envío; si no, la del producto."""
        if self.is_bound:
            return self.data.get(self.add_prefix("familia"), "") or ""
        return self.instance.familia or ""

    def especificaciones_por_familia(self):
        """[{familia, nombre, grupos: [(título, [campos])], visible}] de lo que pide cada familia, para que la pantalla
        muestre solo lo de la familia elegida (el resto queda oculto y sin enviarse). Son datos del producto mismo: el
        fluido y la operación son de la aplicación del cliente y se capturan en la cotización, no aquí."""
        from nucleo.models import Familia

        nombres = Familia.nombres()
        actual = self.familia_actual()
        bloques = []
        for clave, grupos in ficha_tecnica.POR_FAMILIA.items():
            if not grupos:
                continue
            bloques.append({
                "familia": clave, "nombre": nombres.get(clave, clave),
                "grupos": [(titulo, [self[f"tec_{c}"] for c, _ in campos]) for titulo, campos in grupos],
                "visible": clave == actual,
            })  # fmt: skip
        return bloques

    def extras_filas(self) -> list[tuple[str, str]]:
        """Los datos añadidos a mano para pintarlos: los enviados (aunque estén incompletos) o los guardados, y dos
        renglones vacíos para añadir más sin JavaScript."""
        if self.is_bound:
            filas = self._extras_enviados()
        else:
            filas = ficha_tecnica.extras_de(self.instance.datos_tecnicos)
        return [*filas, ("", ""), ("", "")]

    def _extras_enviados(self) -> list[tuple[str, str]]:
        def lista(nombre):
            clave = self.add_prefix(nombre)
            return self.data.getlist(clave) if hasattr(self.data, "getlist") else list(self.data.get(clave) or [])

        pares = zip(lista("extra_etiqueta"), lista("extra_valor"), strict=False)
        return [(" ".join(e.split()), " ".join(v.split())) for e, v in pares if (e or v).strip()]

    def clean(self):
        datos = super().clean()
        if datos.get("marca") == MARCA_NUEVA and not (datos.get("marca_nueva") or "").strip():
            self.add_error("marca_nueva", "Escribe el nombre de la marca nueva.")
        self.extras = []
        for etiqueta, valor in self._extras_enviados():
            if not etiqueta or not valor:
                self.add_error(None, "Cada dato añadido necesita su nombre y su valor.")
                break
            if len(etiqueta) > 40 or len(valor) > 100:
                self.add_error(None, "Un dato añadido es muy largo: el nombre admite 40 letras y el valor 100.")
                break
            self.extras.append([etiqueta, valor])
        if len(self.extras) > ficha_tecnica.MAX_EXTRAS:
            self.add_error(None, f"Se pueden añadir hasta {ficha_tecnica.MAX_EXTRAS} datos.")
        vistas = set()
        for i in range(MAX_UBICACIONES):
            if not (datos.get(f"ubicacion_{i}") or "") and " ".join((datos.get(f"nivel_{i}") or "").split()):
                self.add_error(f"ubicacion_{i}", "Elige la ubicación de ese nivel.")
                continue
            fila = self._fila(i, datos)
            if fila is None:
                continue
            tipo, valor, nivel = fila
            if tipo == NUEVA and not valor:
                self.add_error(f"ubicacion_nueva_{i}", "Escribe cómo se llama la ubicación nueva.")
            clave = (tipo, valor.upper() if tipo == NUEVA else valor, nivel.upper())
            if clave in vistas:
                self.add_error(f"ubicacion_{i}", "Esa ubicación y nivel ya están arriba.")
            vistas.add(clave)
        return datos

    def _fila(self, i: int, datos=None):
        """(tipo, valor, nivel) del renglón `i` o None si está vacío. Un renglón que solo trae «Anaquel» sin nivel no
        cuenta (es el valor por defecto), salvo que ya estuviera guardado."""
        datos = self.cleaned_data if datos is None else datos
        tipo = datos.get(f"ubicacion_{i}") or ""
        nivel = " ".join((datos.get(f"nivel_{i}") or "").split())
        nueva = " ".join((datos.get(f"ubicacion_nueva_{i}") or "").split())
        if not tipo:
            return None
        if tipo == ANAQUEL and not nivel and i >= len(self.actuales):
            return None
        if tipo == NUEVA and not nueva and not nivel:
            return None
        return tipo, (nueva if tipo == NUEVA else tipo), nivel

    def ubicaciones(self) -> list[tuple]:
        """[(ubicación, nivel)] en el orden de la pantalla, sin renglones vacíos. «Anaquel» y las ubicaciones nuevas se
        crean en el almacén si aún no existen."""
        from almacen.servicios import ubicacion_anaquel

        almacen = self.almacen or Almacen.objects.filter(activo=True).order_by("-por_defecto", "pk").first()
        filas = []
        for i in range(MAX_UBICACIONES):
            fila = self._fila(i)
            if fila is None:
                continue
            tipo, valor, nivel = fila
            if tipo == ANAQUEL:
                ubicacion = ubicacion_anaquel(almacen)
            elif tipo == NUEVA:
                ubicacion, _ = Ubicacion.objects.get_or_create(
                    almacen=almacen, clave="".join(valor.split()).upper(), defaults={"descripcion": valor})  # fmt: skip
            else:
                ubicacion = Ubicacion.objects.get(pk=int(tipo))
            filas.append((ubicacion, nivel))
        return filas

    def datos(self) -> dict:
        from .servicios import marca_por_nombre

        d = {c: self.cleaned_data[c] for c in self.Meta.fields if c in self.fields}
        d["ubicaciones"] = self.ubicaciones()
        permitidas = set(ficha_tecnica.campos_de(self.cleaned_data.get("familia") or ""))
        d["datos_tecnicos"] = {c: v for c in ficha_tecnica.CAMPOS_TECNICOS if c in permitidas
                               and (v := (self.cleaned_data.get(f"tec_{c}") or "").strip())}  # fmt: skip
        if self.extras:
            d["datos_tecnicos"]["extras"] = self.extras
        elegida = self.cleaned_data.get("marca") or ""
        d["marca"] = Marca.objects.filter(pk=int(elegida)).first() if elegida.isdigit() else None
        if self.cleaned_data.get("marca_nueva"):
            d["marca"] = marca_por_nombre(self.cleaned_data["marca_nueva"])
        if not self.cleaned_data.get("imagen"):
            d.pop("imagen", None)
        return d


class EquivalenciaForm(forms.ModelForm):
    prefix = "eq"
    fuente = forms.ChoiceField(choices=FUENTES, required=False)

    class Meta:
        model = Equivalencia
        fields = ["clave_alterna", "fuente", "notas"]
        widgets = {"notas": forms.Textarea(attrs={"rows": 2})}
