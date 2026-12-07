"""Modelos de djangom.contactos: Contacto (cliente, proveedor o los dos), sus direcciones, sus personas de contacto y
sus etiquetas.

Las reglas fiscales viven en `revisar_fiscales` (función pura, la usan el modelo, el formulario y la importación) y
se aplican en `Contacto.clean`: así cualquier camino que llame a full_clean() (servicios, ModelForm, importar) da los
mismos errores con el mismo texto.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from djangom.sat import (
    PERSONA_FISICA,
    PERSONA_MORAL,
    RFC_GENERICO_EXTRANJERO,
    RFC_GENERICO_NACIONAL,
    RegimenFiscal,
    UsoCFDI,
    es_rfc_generico,
    normalizar_rfc,
    regimenes_para,
    tipo_persona,
    usos_para,
    validar_cp,
    validar_rfc,
)
from djangom.texto import (
    CampoBusqueda,
    llamada_de,
    telefono_con_pais,
    telefono_legible,
    validar_telefono,
    whatsapp_de,
)

# Régimen con que el SAT trata al público en general y al residente en el extranjero (RFC genéricos).
REGIMEN_GENERICO = "616"
TONOS = [("neutro", "Gris"), ("activo", "Azul"), ("bien", "Verde"), ("aviso", "Ámbar"), ("error", "Rojo")]


class Tipo(models.TextChoices):
    """Empresa es persona moral (RFC de 12) y persona es persona física (RFC de 13): un negocio de una persona física
    (un taller a nombre del dueño) se da de alta como persona, con el nombre del negocio en «nombre comercial»."""

    EMPRESA = "empresa", "Empresa (persona moral)"
    PERSONA = "persona", "Persona (persona física)"


class TipoDireccion(models.TextChoices):
    FISCAL = "fiscal", "Fiscal"
    ENTREGA = "entrega", "Entrega"
    OTRA = "otra", "Otra"


class Estado(models.TextChoices):
    """Las 32 entidades federativas con su clave ISO 3166-2:MX, la misma de c_Estado del SAT para México."""

    AGU = "AGU", "Aguascalientes"
    BCN = "BCN", "Baja California"
    BCS = "BCS", "Baja California Sur"
    CAM = "CAM", "Campeche"
    CHP = "CHP", "Chiapas"
    CHH = "CHH", "Chihuahua"
    CMX = "CMX", "Ciudad de México"
    COA = "COA", "Coahuila"
    COL = "COL", "Colima"
    DUR = "DUR", "Durango"
    GUA = "GUA", "Guanajuato"
    GRO = "GRO", "Guerrero"
    HID = "HID", "Hidalgo"
    JAL = "JAL", "Jalisco"
    MEX = "MEX", "Estado de México"
    MIC = "MIC", "Michoacán"
    MOR = "MOR", "Morelos"
    NAY = "NAY", "Nayarit"
    NLE = "NLE", "Nuevo León"
    OAX = "OAX", "Oaxaca"
    PUE = "PUE", "Puebla"
    QUE = "QUE", "Querétaro"
    ROO = "ROO", "Quintana Roo"
    SLP = "SLP", "San Luis Potosí"
    SIN = "SIN", "Sinaloa"
    SON = "SON", "Sonora"
    TAB = "TAB", "Tabasco"
    TAM = "TAM", "Tamaulipas"
    TLA = "TLA", "Tlaxcala"
    VER = "VER", "Veracruz"
    YUC = "YUC", "Yucatán"
    ZAC = "ZAC", "Zacatecas"


def persona_fiscal(tipo: str) -> str:
    """PERSONA_MORAL para una empresa y PERSONA_FISICA para una persona (djangom.sat)."""
    return PERSONA_MORAL if tipo == Tipo.EMPRESA else PERSONA_FISICA


def _etiqueta_regimen(clave: str) -> str:
    return f"{clave} ({RegimenFiscal(clave).label})" if clave in RegimenFiscal.values else clave


def revisar_fiscales(tipo: str, rfc: str, regimen: str = "", cp: str = "", uso: str = "") -> dict[str, list[str]]:
    """Los errores de los datos fiscales, por campo ({} si están bien). Todo vacío está bien: los datos fiscales son
    opcionales, pero si hay régimen, código postal o uso, hace falta el RFC.

    - RFC con la forma del SAT (djangom.sat.validar_rfc) y del largo de su tipo: empresa 12, persona 13 (cimejal
      `error_rfc_tipo`, la misma regla en la ficha y en el importador).
    - Con un RFC que no es genérico, régimen y código postal son obligatorios (los pide el CFDI 4.0) y el régimen debe
      ser de su tipo de persona.
    - Los RFC genéricos (XAXX010101000 público en general, XEXX010101000 extranjero) se aceptan sin régimen; si lo
      llevan, es el 616.
    - El uso del CFDI debe estar permitido para el régimen (y el tipo de persona), según el catálogo del SAT.
    """
    errores: dict[str, list[str]] = {}
    rfc = normalizar_rfc(rfc)
    if not rfc:
        if regimen or cp or uso:
            errores["rfc"] = ["Escribe el RFC: el régimen, el código postal fiscal y el uso del CFDI son de un RFC."]
        return errores
    try:
        validar_rfc(rfc)
    except ValidationError as error:
        return {"rfc": list(error.messages)}
    generico = es_rfc_generico(rfc)
    persona = PERSONA_FISICA if generico else persona_fiscal(tipo)
    if not generico and tipo_persona(rfc) != persona:
        largo = 12 if persona == PERSONA_MORAL else 13
        errores["rfc"] = [f"{Tipo(tipo).label} lleva RFC de {largo} caracteres; este tiene {len(rfc)}."]
        return errores
    if generico:
        if regimen and regimen != REGIMEN_GENERICO:
            errores["regimen_fiscal"] = [f"Con el RFC genérico el régimen es {_etiqueta_regimen(REGIMEN_GENERICO)}."]
    elif not regimen:
        errores["regimen_fiscal"] = ["Elige el régimen fiscal: lo pide la factura (CFDI 4.0)."]
    elif regimen not in {r.value for r in regimenes_para(persona)}:
        cual = "persona moral" if persona == PERSONA_MORAL else "persona física"
        errores["regimen_fiscal"] = [f"El régimen {_etiqueta_regimen(regimen)} no es de {cual}."]
    if cp:
        try:
            validar_cp(cp)
        except ValidationError as error:
            errores["cp_fiscal"] = list(error.messages)
    elif not generico:
        errores["cp_fiscal"] = ["Escribe el código postal del domicilio fiscal: lo pide la factura (CFDI 4.0)."]
    efectivo = regimen or (REGIMEN_GENERICO if generico else "")
    if uso and efectivo and "regimen_fiscal" not in errores:
        if uso not in {u.value for u in usos_para(efectivo, persona)}:
            etiqueta = UsoCFDI(uso).label.rstrip(".") if uso in UsoCFDI.values else uso
            errores["uso_cfdi"] = [f"El uso {uso} ({etiqueta}) no aplica al régimen {efectivo}."]
    return errores


class Etiqueta(models.Model):
    """Una etiqueta libre para agrupar contactos («Mayoreo», «Norte»). El tono es el de los chips de djangom.ui."""

    nombre = models.CharField(max_length=60)
    tono = models.CharField(max_length=10, choices=TONOS, default="neutro")

    class Meta:
        ordering = ["nombre"]
        verbose_name = "etiqueta"
        verbose_name_plural = "etiquetas"
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"), name="dm_contactos_etiqueta_unica", violation_error_message="Esa etiqueta ya existe."
            )
        ]

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        self.nombre = " ".join((self.nombre or "").split())


class Contacto(models.Model):
    """Un cliente, un proveedor o los dos: empresa (persona moral) o persona (persona física).

    `telefono` es el principal, guardado normalizado con código de país (djangom.texto.telefono_con_pais: 52 y 10
    dígitos), para comparar y buscar duplicados sin depender de cómo se escribió (gardenia); se muestra con
    `telefono_legible`. Lo que un proyecto necesite de más va en `extra` o en un modelo OneToOne suyo.
    """

    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.EMPRESA)
    nombre = models.CharField(max_length=200)
    nombre_comercial = models.CharField("nombre comercial", max_length=200, blank=True)
    es_cliente = models.BooleanField("cliente", default=True)
    es_proveedor = models.BooleanField("proveedor", default=False)
    rfc = models.CharField("RFC", max_length=13, blank=True)
    razon_social = models.CharField(
        "razón social",
        max_length=300,
        blank=True,
        help_text="Como en la constancia de situación fiscal, sin S.A. de C.V.",
    )
    regimen_fiscal = models.CharField("régimen fiscal", max_length=3, choices=RegimenFiscal.choices, blank=True)
    cp_fiscal = models.CharField("código postal fiscal", max_length=5, blank=True)
    uso_cfdi = models.CharField(
        "uso del CFDI", max_length=4, choices=UsoCFDI.choices, blank=True, help_text="El que se propone al facturarle."
    )
    correo = models.EmailField(blank=True)
    telefono = models.CharField("teléfono", max_length=20, blank=True)
    sitio = models.CharField("sitio web", max_length=200, blank=True)
    notas = models.TextField(blank=True)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    etiquetas = models.ManyToManyField(Etiqueta, blank=True, related_name="contactos")
    activo = models.BooleanField(default=True)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("nombre", "nombre_comercial", "razon_social", "rfc", "correo")
    busqueda_nombres = CampoBusqueda("nombre", "nombre_comercial", "razon_social")  # duplicados.py, por nombre
    # Orden sin acentos ya guardado: la hoja calculaba SinAcentos(nombre) en las 20 mil filas en cada carga.
    nombre_orden = CampoBusqueda("nombre")
    # Lo que buscan las listas de otros módulos en el contacto, sin correo ni razón social: con `busqueda` entera, un
    # usuario que ve el documento pero no el contacto podía adivinar su correo con ?q= (consejo 2026-10-31).
    busqueda_nombre = CampoBusqueda("nombre", "nombre_comercial")  # embudo
    busqueda_fiscal = CampoBusqueda("nombre", "nombre_comercial", "rfc")  # ventas y compras

    class Meta:
        ordering = ["nombre", "pk"]
        verbose_name = "contacto"
        verbose_name_plural = "contactos"
        indexes = [
            models.Index(fields=["activo", "nombre"], name="dm_contacto_activo_nombre"),
            models.Index(fields=["rfc"], name="dm_contacto_rfc"),
            models.Index(fields=["telefono"], name="dm_contacto_telefono"),
            models.Index(fields=["correo"], name="dm_contacto_correo"),
            models.Index(Lower("correo"), name="dm_contacto_correo_min"),  # duplicados.py compara sin mayúsculas
            models.Index(fields=["es_cliente", "es_proveedor"], name="dm_contacto_rol"),
        ]
        constraints = [
            # Los genéricos los comparten todos los clientes de mostrador y los extranjeros.
            models.UniqueConstraint(
                fields=["rfc"],
                condition=~Q(rfc="") & ~Q(rfc__in=[RFC_GENERICO_NACIONAL, RFC_GENERICO_EXTRANJERO]),
                name="dm_contacto_rfc_unico",
                violation_error_message="Ya hay un contacto con ese RFC.",
            )
        ]

    def __str__(self) -> str:
        return self.nombre

    def clean_fields(self, exclude=None):
        # Antes del largo máximo: «EJE-010101-AB1» trae 14 caracteres y es un RFC de 12; un teléfono escrito con
        # espacios y paréntesis pasa de 20. Un teléfono que no sirve se queda como venía para que clean() lo diga.
        self.rfc = normalizar_rfc(self.rfc)
        self.telefono = telefono_con_pais(self.telefono) or (self.telefono or "").strip()
        super().clean_fields(exclude)

    def clean(self):
        """Normaliza (espacios, RFC en mayúsculas, teléfono con código de país) y aplica `revisar_fiscales`."""
        for campo in ("nombre", "nombre_comercial", "razon_social", "sitio"):
            setattr(self, campo, " ".join((getattr(self, campo) or "").split()))
        self.rfc = normalizar_rfc(self.rfc)
        self.cp_fiscal = (self.cp_fiscal or "").strip()
        self.correo = (self.correo or "").strip()
        errores = revisar_fiscales(self.tipo, self.rfc, self.regimen_fiscal, self.cp_fiscal, self.uso_cfdi)
        if self.telefono:
            try:
                self.telefono = validar_telefono(self.telefono)
            except ValidationError as error:
                errores["telefono"] = list(error.messages)
        if self.rfc and "rfc" not in errores and not es_rfc_generico(self.rfc):
            if Contacto.objects.filter(rfc=self.rfc).exclude(pk=self.pk).exists():
                errores["rfc"] = [ValidationError("Ya hay un contacto con ese RFC.", code="rfc_duplicado")]
        if self.pk and self.tipo == Tipo.PERSONA and self.personas.exists():
            errores["tipo"] = ["Tiene personas de contacto: solo una empresa las lleva. Quítalas antes de cambiarlo."]
        if errores:
            raise ValidationError(errores)

    @property
    def es_empresa(self) -> bool:
        return self.tipo == Tipo.EMPRESA

    @property
    def rfc_generico(self) -> bool:
        return es_rfc_generico(self.rfc)

    @property
    def datos_fiscales_completos(self) -> bool:
        """Si alcanza para facturarle: RFC genérico, o RFC con régimen y código postal (los valida clean)."""
        return bool(self.rfc) and (self.rfc_generico or bool(self.regimen_fiscal and self.cp_fiscal))

    @property
    def roles(self) -> list[str]:
        return [r for r, si in (("Cliente", self.es_cliente), ("Proveedor", self.es_proveedor)) if si]

    @property
    def telefono_legible(self) -> str:
        return telefono_legible(self.telefono) if self.telefono else ""

    @property
    def whatsapp(self) -> str:
        return whatsapp_de(self.telefono) if self.telefono else ""

    @property
    def llamada(self) -> str:
        return llamada_de(self.telefono) if self.telefono else ""


class Direccion(models.Model):
    """Una dirección de un contacto. Una sola principal por tipo (la que se propone en un documento)."""

    contacto = models.ForeignKey(Contacto, on_delete=models.CASCADE, related_name="direcciones")
    tipo = models.CharField(max_length=10, choices=TipoDireccion.choices, default=TipoDireccion.ENTREGA)
    calle = models.CharField(max_length=200)
    numero_exterior = models.CharField("número exterior", max_length=30, blank=True)
    numero_interior = models.CharField("número interior", max_length=30, blank=True)
    colonia = models.CharField(max_length=120, blank=True)
    municipio = models.CharField("municipio o alcaldía", max_length=120, blank=True)
    estado = models.CharField(max_length=3, choices=Estado.choices, blank=True)
    cp = models.CharField("código postal", max_length=10)
    pais = models.CharField("país", max_length=3, default="MEX", help_text="Clave de tres letras: MEX, USA, CAN…")
    principal = models.BooleanField(default=False)

    class Meta:
        ordering = ["-principal", "tipo", "pk"]
        verbose_name = "dirección"
        verbose_name_plural = "direcciones"
        constraints = [
            models.UniqueConstraint(
                fields=["contacto", "tipo"],
                condition=Q(principal=True),
                name="dm_direccion_principal_unica",
                violation_error_message="Ya hay una dirección principal de ese tipo.",
            )
        ]

    def __str__(self) -> str:
        return self.texto

    def clean(self):
        for campo in ("calle", "numero_exterior", "numero_interior", "colonia", "municipio", "cp"):
            setattr(self, campo, " ".join((getattr(self, campo) or "").split()))
        self.pais = (self.pais or "MEX").strip().upper()
        errores = {}
        if self.pais == "MEX":
            if not self.estado:
                errores["estado"] = ["Elige el estado."]
            try:
                validar_cp(self.cp)
            except ValidationError as error:
                errores["cp"] = list(error.messages)
        elif self.estado:
            errores["estado"] = ["El estado es de una dirección en México: déjalo vacío para otro país."]
        if errores:
            raise ValidationError(errores)

    @property
    def texto(self) -> str:
        """«Av. Juárez 123 int. 4, Centro, 44100 Guadalajara, Jalisco», sin las partes vacías."""
        calle = " ".join(p for p in (self.calle, self.numero_exterior) if p)
        if self.numero_interior:
            calle += f" int. {self.numero_interior}"
        lugar = " ".join(p for p in (self.cp, self.municipio) if p)
        partes = [calle, self.colonia, lugar, self.get_estado_display() if self.estado else ""]
        if self.pais != "MEX":
            partes.append(self.pais)
        return ", ".join(p for p in partes if p)


class PersonaDeContacto(models.Model):
    """Alguien con quien se trata dentro de una empresa (compras, cobranza). Una sola principal por empresa."""

    contacto = models.ForeignKey(Contacto, on_delete=models.CASCADE, related_name="personas")
    nombre = models.CharField(max_length=160)
    puesto = models.CharField(max_length=120, blank=True)
    correo = models.EmailField(blank=True)
    telefono = models.CharField("teléfono", max_length=20, blank=True)
    principal = models.BooleanField(default=False)
    busqueda = CampoBusqueda("nombre", "correo")

    class Meta:
        ordering = ["-principal", "nombre", "pk"]
        verbose_name = "persona de contacto"
        verbose_name_plural = "personas de contacto"
        indexes = [
            models.Index(fields=["telefono"], name="dm_persona_telefono"),  # duplicados.py
            models.Index(Lower("correo"), name="dm_persona_correo_min"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["contacto"],
                condition=Q(principal=True),
                name="dm_persona_principal_unica",
                violation_error_message="Ya hay una persona principal.",
            )
        ]

    def __str__(self) -> str:
        return self.nombre

    def clean_fields(self, exclude=None):
        self.telefono = telefono_con_pais(self.telefono) or (self.telefono or "").strip()
        super().clean_fields(exclude)

    def clean(self):
        self.nombre = " ".join((self.nombre or "").split())
        self.puesto = " ".join((self.puesto or "").split())
        self.correo = (self.correo or "").strip()
        errores = {}
        if self.contacto_id and self.contacto.tipo != Tipo.EMPRESA:
            errores["__all__"] = [
                "Las personas de contacto son de una empresa; a una persona escríbele sus datos directo."
            ]
        if self.telefono:
            try:
                self.telefono = validar_telefono(self.telefono)
            except ValidationError as error:
                errores["telefono"] = list(error.messages)
        if errores:
            raise ValidationError(errores)

    @property
    def telefono_legible(self) -> str:
        return telefono_legible(self.telefono) if self.telefono else ""

    @property
    def whatsapp(self) -> str:
        return whatsapp_de(self.telefono) if self.telefono else ""


class TelefonoDeContacto(models.Model):
    """Un número del contacto: celular, oficina, el conmutador de un hospital. Uno es el principal y es el que se copia
    en `Contacto.telefono` (lo mantiene `servicios`, bajo candado del contacto). Normalizado como `Contacto.telefono`
    para comparar y buscar duplicados (Creativo `Telefono`, cimejal `telefonos_norm`)."""

    contacto = models.ForeignKey(Contacto, on_delete=models.CASCADE, related_name="telefonos")
    numero = models.CharField("número", max_length=20)
    etiqueta = models.CharField(max_length=40, blank=True, help_text="Celular, oficina, conmutador…")
    whatsapp = models.BooleanField("tiene WhatsApp", default=True)
    principal = models.BooleanField(default=False)

    class Meta:
        ordering = ["-principal", "pk"]
        verbose_name = "teléfono"
        verbose_name_plural = "teléfonos"
        indexes = [models.Index(fields=["numero"], name="dm_telefono_numero")]  # duplicados.py
        constraints = [
            models.UniqueConstraint(
                fields=["contacto"],
                condition=Q(principal=True),
                name="dm_telefono_principal_unico",
                violation_error_message="Ya hay un teléfono principal.",
            ),
            models.UniqueConstraint(
                fields=["contacto", "numero"],
                name="dm_telefono_numero_unico",
                violation_error_message="El contacto ya tiene ese teléfono.",
            ),
        ]

    def __str__(self) -> str:
        return self.telefono_legible

    def clean_fields(self, exclude=None):
        self.numero = telefono_con_pais(self.numero) or (self.numero or "").strip()
        super().clean_fields(exclude)

    def clean(self):
        self.etiqueta = " ".join((self.etiqueta or "").split())
        if not self.numero:
            raise ValidationError({"numero": "Escribe el número."})
        try:
            self.numero = validar_telefono(self.numero)
        except ValidationError as error:
            raise ValidationError({"numero": list(error.messages)}) from None
        repetido = TelefonoDeContacto.objects.filter(contacto=self.contacto_id, numero=self.numero).exclude(pk=self.pk)
        if self.contacto_id and repetido.exists():
            raise ValidationError({"numero": "El contacto ya tiene ese teléfono."})

    @property
    def telefono_legible(self) -> str:
        return telefono_legible(self.numero) if self.numero else ""

    @property
    def enlace_whatsapp(self) -> str:
        return whatsapp_de(self.numero) if self.numero and self.whatsapp else ""
