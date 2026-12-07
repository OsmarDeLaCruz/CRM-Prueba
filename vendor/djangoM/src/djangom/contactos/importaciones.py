"""Importar contactos desde Excel con djangom.importar: vista previa por fila y columna, y alta o actualización
por servicios (auditadas, con quien importó).

La llave es el nombre, comparado sin acentos ni mayúsculas: muchos contactos no tienen RFC y una columna llave es
obligatoria. Un RFC que ya es de otro contacto sale como error de su fila (es único). Sin tipo, lo define el largo del
RFC (cimejal: «sin tipo capturado, el RFC lo define»); sin los dos, empresa. Un código postal de 4 dígitos es uno que
Excel guardó como número y le quitó el 0 de adelante (los de la Ciudad de México empiezan con 0): se le devuelve.
"""

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.urls import reverse_lazy

from djangom.importar import Importacion
from djangom.importar import columnas as col
from djangom.importar.vistas import VistaImportar
from djangom.permisos.vistas import revisar
from djangom.sat import normalizar_rfc, rfc_valido, tipo_persona, validar_cp, validar_rfc

from . import servicios
from .models import Contacto, Tipo
from .servicios import CAMPOS

# Lo que se escribe en la columna Tipo: el tipo del contacto o el de persona del SAT.
OPCIONES_TIPO = [
    (Tipo.EMPRESA, "Empresa"), (Tipo.EMPRESA, "Persona moral"), (Tipo.EMPRESA, "Moral"),
    (Tipo.PERSONA, "Persona"), (Tipo.PERSONA, "Persona física"), (Tipo.PERSONA, "Física"),
]  # fmt: skip


def _cp(valor: str) -> str:
    valor = str(valor).strip()
    return validar_cp(valor.zfill(5) if valor.isdigit() and len(valor) == 4 else valor)


def _correo(valor: str) -> str:
    validate_email(valor)
    return valor


def _etiquetas(valor: str) -> list[str]:
    return sorted({" ".join(p.split()) for p in str(valor).split(",") if p.strip()}, key=str.lower)


class ImportarContactos(Importacion):
    modelo = Contacto
    permiso = "contactos.administrar"
    llave = "nombre"
    columnas = [
        col.Texto("nombre", "Nombre", encabezados=["Empresa", "Nombre o razón"], requerida=True),
        col.Opcion("tipo", "Tipo", encabezados=["Tipo de persona"], opciones=OPCIONES_TIPO),
        col.Texto("nombre_comercial", "Nombre comercial"),
        col.Texto("rfc", "RFC", validar=validar_rfc),
        col.Texto("razon_social", "Razón social"),
        col.Opcion("regimen_fiscal", "Régimen fiscal", encabezados=["Régimen"]),
        col.Texto("cp_fiscal", "Código postal fiscal", encabezados=["CP fiscal", "Código postal", "CP"], validar=_cp),
        col.Opcion("uso_cfdi", "Uso del CFDI", encabezados=["Uso CFDI"]),
        col.Texto("correo", "Correo", encabezados=["Email", "Correo electrónico"], validar=_correo),
        col.Telefono("telefono", "Teléfono", encabezados=["Celular", "Tel"]),
        col.Texto("sitio", "Sitio web", encabezados=["Sitio", "Página web"]),
        col.Booleano("es_cliente", "Cliente", encabezados=["Es cliente"]),
        col.Booleano("es_proveedor", "Proveedor", encabezados=["Es proveedor"]),
        col.Texto("notas", "Notas", encabezados=["Observaciones"]),
        col.Texto("etiquetas", "Etiquetas", ayuda="separadas por coma", validar=_etiquetas),
    ]

    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario

    def revisar(self, fila: dict, existente) -> None:
        """Tipo a partir del RFC cuando no viene; las reglas fiscales las revisa el modelo (full_clean)."""
        rfc = normalizar_rfc(fila.get("rfc"))
        if not fila.get("tipo") and existente is None and rfc and rfc_valido(rfc):
            fila["tipo"] = Tipo.EMPRESA if tipo_persona(rfc) == "moral" else Tipo.PERSONA

    def cambios(self, fila: dict, existente) -> list[str]:
        cambios = super().cambios(fila, existente)
        if fila.get("etiquetas") is not None:
            actuales = sorted((e.nombre for e in existente.etiquetas.all()), key=str.lower)
            if [e.lower() for e in actuales] != [e.lower() for e in fila["etiquetas"]]:
                cambios.append("etiquetas")
        return cambios

    def guardar(self, fila: dict, existente):
        datos = {c: fila[c] for c in CAMPOS if c in fila and fila[c] is not None}
        etiquetas = fila.get("etiquetas")
        try:
            if existente is None:
                return servicios.crear(self.usuario, datos, etiquetas, origen="importar")
            datos = {c: v for c, v in datos.items() if c != self.llave}  # la escritura capturada se conserva
            return servicios.actualizar(existente, self.usuario, datos, etiquetas, origen="importar")
        except ValueError as error:  # un campo que no se puede escribir: error de la definición, no del archivo
            raise ValidationError(str(error)) from error


class VistaImportarContactos(VistaImportar):
    """Importar contactos: pide `contactos.administrar` (cambia muchos registros de una vez)."""

    importacion = ImportarContactos
    titulo = "Importar contactos"
    url_exito = reverse_lazy("djangom_contactos:listado")

    def dispatch(self, request, *args, **kwargs):
        respuesta = revisar(request, "contactos.administrar")
        return respuesta if respuesta is not None else super().dispatch(request, *args, **kwargs)

    def crear_importacion(self):
        return self.importacion(usuario=self.request.user)
