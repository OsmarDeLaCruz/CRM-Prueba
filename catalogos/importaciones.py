"""Importar clientes, proveedores y productos desde Excel con djangom.importar, con las columnas y alias del original
(especificación 10.6). Cada alta pasa por los servicios (contacto y ficha, producto y ficha) con su bitácora.

Diferencias deliberadas con el original: el RFC duplicado y el formato del RFC los revisa djangom.contactos (mismo
texto que en la ficha); el domicilio va a notas (la dirección de djangom.contactos exige
estado y código postal, que el Excel del original no trae por separado); el vendedor que no se encuentra deja el cliente sin asignar.
La existencia inicial entra al almacén por defecto como entrada «Inventario inicial» al costo de la fila.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Q
from djangom.catalogo.models import Producto
from djangom.contactos import servicios as contactos
from djangom.contactos.models import Contacto
from djangom.importar import ErrorDeFila, Importacion
from djangom.importar import columnas as col
from djangom.sat import normalizar_rfc, validar_cp, validar_rfc

from almacen.models import FichaProducto
from nucleo.montos import tipo_cambio_de

from . import servicios
from .forms import _tipo_por_rfc

MONEDAS = {"USD": "USD", "DLS": "USD", "DOLARES": "USD", "DOLAR": "USD", "US": "USD", "EUR": "EUR", "EURO": "EUR",
           "EUROS": "EUR", "PESOS": "MXN", "MXN": "MXN", "MN": "MXN", "PESO": "MXN", "MXP": "MXN"}  # fmt: skip


def _correo(valor: str) -> str:
    validate_email(valor)
    return valor


def _cp(valor: str) -> str:
    valor = str(valor).strip()
    return validar_cp(valor.zfill(5) if valor.isdigit() and len(valor) == 4 else valor)


def _moneda(valor: str) -> str:
    clave = "".join(ch for ch in str(valor).upper() if ch.isalpha())
    if not clave:
        return "MXN"
    if clave not in MONEDAS:
        raise ValidationError("Moneda desconocida: usa MXN, USD o EUR.")
    return MONEDAS[clave]


def _marca(valor: str) -> str:
    texto = " ".join(str(valor).split()).upper()
    letras = sum(ch.isalpha() for ch in texto)
    if letras <= 2 or any(not (ch.isalpha() or ch in " &.-") for ch in texto):
        raise ValidationError("No parece una marca (solo letras, espacios, &, punto o guion).")
    return texto


def vendedor_por_texto(texto: str):
    texto = " ".join((texto or "").split())
    if len(texto) < 3:
        return None
    usuarios = get_user_model().objects.filter(is_active=True)
    exacto = usuarios.filter(Q(email__iexact=texto) | Q(username__iexact=texto)).first()
    if exacto:
        return exacto
    for u in usuarios:
        nombre = u.get_full_name().lower()
        if nombre and (nombre == texto.lower() or nombre.startswith(texto.lower()) or texto.lower() in nombre):
            return u
    return None


class _ImportarContactos(Importacion):
    modelo = Contacto
    llave = "nombre"
    rol = "cliente"

    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario

    def buscar_existentes(self, claves: set, *, bloquear: bool = False) -> dict:
        campo = "es_cliente" if self.rol == "cliente" else "es_proveedor"
        original, self.modelo = self.modelo, None
        try:
            gestor = Contacto.objects.filter(**{campo: True})
            encontrados: dict = {}
            for c in (gestor.select_for_update() if bloquear else gestor):
                k = self.clave(c.nombre)
                if k in claves:
                    encontrados.setdefault(k, []).append(c)
            return encontrados
        finally:
            self.modelo = original

    def revisar(self, fila: dict, existente) -> None:
        rfc = normalizar_rfc(fila.get("rfc"))
        if existente is None:
            fila["tipo"] = _tipo_por_rfc(rfc)
        if rfc and Contacto.objects.filter(rfc=rfc).exclude(pk=getattr(existente, "pk", None)).exists():
            raise ValidationError({"rfc": "RFC duplicado: ya existe un contacto con ese RFC."})

    def cambios(self, fila: dict, existente) -> list[str]:
        return [c for c in ("rfc", "telefono", "correo") if fila.get(c) and getattr(existente, c) != fila[c]]

    def _datos(self, fila: dict) -> tuple[dict, dict | None]:
        datos = {c: fila[c] for c in ("tipo", "nombre", "rfc", "telefono", "correo") if fila.get(c)}
        domicilio = ", ".join(filter(None, [fila.get("domicilio"), fila.get("colonia"), fila.get("cp"),
                                            fila.get("ciudad")]))
        if domicilio:
            datos["notas"] = f"Domicilio: {domicilio}"
        persona = None
        if fila.get("contacto"):
            persona = {"nombre": fila["contacto"][:160], "telefono": fila.get("telefono") or "",
                       "correo": fila.get("correo") or ""}  # fmt: skip
        return datos, persona


class ImportarClientes(_ImportarContactos):
    rol = "cliente"
    columnas = [
        col.Texto("nombre", "Razón social", encabezados=["NOMBRE", "RAZONSOCIAL", "CLIENTE"], requerida=True),
        col.Texto("rfc", "RFC", validar=validar_rfc),
        col.Texto("domicilio", "Dirección", encabezados=["DOMICILIO", "CALLE"]),
        col.Texto("colonia", "Colonia"),
        col.Texto("cp", "C.P.", encabezados=["CP", "Código postal"], validar=_cp),
        col.Texto("ciudad", "Ciudad", encabezados=["MUNICIPIO", "POBLACION"]),
        col.Telefono("telefono", "Teléfono", encabezados=["TEL", "TELEFONOS"]),
        col.Texto("correo", "Correo", encabezados=["EMAIL", "MAIL"], validar=_correo),
        col.Texto("contacto", "Contacto", encabezados=["ATENCION"]),
        col.Texto("vendedor", "Vendedor asignado", encabezados=["AGENTE", "VENDEDOR"]),
    ]

    def guardar(self, fila: dict, existente):
        datos, persona = self._datos(fila)
        if existente is not None:
            return contactos.actualizar(existente, self.usuario,
                                        {c: datos[c] for c in ("rfc", "telefono", "correo") if c in datos},
                                        origen="importar")  # fmt: skip
        datos["responsable"] = vendedor_por_texto(fila.get("vendedor"))
        return servicios.crear_cliente(self.usuario, datos, {}, None, persona)


class ImportarProveedores(_ImportarContactos):
    rol = "proveedor"
    columnas = [
        col.Texto("nombre", "Razón social", encabezados=["NOMBRE", "RAZONSOCIAL", "PROVEEDOR"], requerida=True),
        col.Texto("rfc", "RFC", validar=validar_rfc),
        col.Texto("domicilio", "Dirección", encabezados=["DOMICILIO", "CALLE"]),
        col.Texto("colonia", "Colonia"),
        col.Texto("cp", "C.P.", encabezados=["CP", "Código postal"], validar=_cp),
        col.Texto("ciudad", "Ciudad", encabezados=["MUNICIPIO", "POBLACION"]),
        col.Telefono("telefono", "Teléfono", encabezados=["TEL", "TELEFONOS"]),
        col.Texto("correo", "Correo", encabezados=["EMAIL", "MAIL"], validar=_correo),
        col.Texto("contacto", "Contacto", encabezados=["ATENCION"]),
    ]

    def guardar(self, fila: dict, existente):
        datos, persona = self._datos(fila)
        if existente is not None:
            return contactos.actualizar(existente, self.usuario,
                                        {c: datos[c] for c in ("rfc", "telefono", "correo") if c in datos},
                                        origen="importar")  # fmt: skip
        return servicios.crear_proveedor(self.usuario, datos, {}, None, persona)


class ImportarProductos(Importacion):
    modelo = Producto
    llave = "codigo"
    columnas = [
        col.Texto("codigo", "Clave", encabezados=["CODIGO"], requerida=True),
        col.Texto("nombre", "Descripción", encabezados=["DESCRIPCION"], requerida=True),
        col.Decimal("existencia", "Existencia", encabezados=["EXIST"], minimo=0),
        col.Decimal("costo_unitario", "Costo unitario", encabezados=["COSTO U.", "COSTO"], minimo=0),
        col.Texto("moneda_costo", "Moneda", validar=_moneda),
        col.Texto("marca", "Línea / marca", encabezados=["LINEA", "MARCA"], validar=_marca),
    ]

    def __init__(self, usuario=None, razon_social=None):
        super().__init__()
        self.usuario = usuario
        # La existencia inicial entra al almacén de la empresa activa; sin empresa activa, al de COEBSA (el por defecto).
        self.razon_social = razon_social

    def clave(self, valor):
        return " ".join(str(valor).split()).upper() if valor is not None else None

    def revisar(self, fila: dict, existente) -> None:
        fila["codigo"] = " ".join(fila["codigo"].split()).upper()
        fila["nombre"] = servicios.limpiar_descripcion(fila["codigo"], fila["nombre"])[:200]
        if existente is None and fila.get("existencia"):
            self._exigir_costo(fila)

    def _exigir_costo(self, fila: dict) -> None:
        moneda = fila.get("moneda_costo") or "MXN"
        if not fila.get("costo_unitario"):
            raise ErrorDeFila("Trae existencia sin costo unitario: captúralo, la existencia no entra a costo cero.")
        if not tipo_cambio_de(moneda):
            raise ErrorDeFila(f"Su costo está en {moneda} y no hay tipo de cambio en Parámetros para pasarlo a pesos.")

    def cambios(self, fila: dict, existente) -> list[str]:
        cambios = ["nombre"] if fila["nombre"] != existente.nombre else []
        ficha = FichaProducto.objects.filter(producto=existente).first()
        if fila.get("costo_unitario") is not None and (ficha is None or ficha.costo_ultimo != fila["costo_unitario"]):
            cambios.append("costo_unitario")
        return cambios

    def _ficha(self, fila: dict) -> dict:
        ficha = {}
        if fila.get("marca"):
            ficha["marca"] = servicios.marca_por_nombre(fila["marca"])
        if fila.get("costo_unitario") is not None:
            ficha.update(costo_ultimo=fila["costo_unitario"], moneda_costo=fila.get("moneda_costo") or "MXN")
        return ficha

    def guardar(self, fila: dict, existente):
        from djangom.inventario import servicios as inventario

        from almacen.servicios import almacen_de, costo_conocido

        if existente is not None:
            return servicios.actualizar_producto(existente, self.usuario, {"nombre": fila["nombre"]}, self._ficha(fila))
        producto = servicios.crear_producto(self.usuario, {"codigo": fila["codigo"], "nombre": fila["nombre"],
                                                           "unidad_texto": "PZA"}, self._ficha(fila))
        existencia = fila.get("existencia") or Decimal("0")
        if existencia > 0:
            almacen = almacen_de(self.razon_social) if self.razon_social else None
            inventario.entrada(producto, almacen, existencia, costo_conocido(producto), usuario=self.usuario,
                               motivo="Inventario inicial")  # fmt: skip
        return producto
