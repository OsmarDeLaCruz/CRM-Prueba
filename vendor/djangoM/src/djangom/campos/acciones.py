"""Acciones de djangom.campos: lo que un administrador define y lo que cualquiera con permiso sobre un registro escribe.

Definiciones, con el módulo de permisos «campos»: modelos, listar y detalle (lee, ver); definir, editar, desactivar y
activar (configuracion, administrar).

Valores, una pareja por modelo registrado (ver `registro`): campos.valores.<app>.<modelo> y
campos.escribir.<app>.<modelo>, con ver y editar del módulo del registro destino. El ejecutor busca el registro entre
lo que el usuario ve: lo ajeno da no encontrado.
"""

from typing import Any, Literal

from pydantic import Field

from djangom.acciones import Efecto, Entrada, Repetida, accion

from . import registro, servicios
from .apps import modulo
from .models import CampoPersonalizado, Tipo

VER = f"{modulo()}.ver"
ADMINISTRAR = f"{modulo()}.administrar"
TOPE = 200

SIN_ACCION = {
    "definiciones": "bloque de consulta de campos.listar y de los formularios",
    "crudos": "bloque de lectura: lo devuelve campos.valores.<app>.<modelo> como `valor` de cada campo",
    "valores_de": "los mismos valores que campos.valores.<app>.<modelo>, ya como objetos de Python",
    "validar": "revisión interna de escribir_valores; una simulación de campos.escribir.<app>.<modelo> da lo mismo",
    "filtrar": "bloque de consulta que encadena el CRM sobre su propio queryset; no devuelve datos por sí solo",
    "resumen": "lo devuelven campos.listar y campos.detalle",
}


class OpcionIn(Entrada):
    valor: str = Field("", max_length=60, description="Estable; sin él sale de la etiqueta.")
    etiqueta: str = Field("", max_length=120)
    activa: bool = True


class DefinirIn(Entrada):
    modelo: str = Field(max_length=100, description="«app_label.modelo», uno de campos.modelos.")
    clave: str = Field(max_length=60, pattern=r"^[a-z][a-z0-9_]*$", description="Estable: no cambia tras crearse.")
    etiqueta: str = Field(min_length=1, max_length=120)
    tipo: Literal[*Tipo.values]
    opciones: list[str | OpcionIn] = Field(default_factory=list, description="Solo en opcion y opcion_multiple.")
    requerido: bool = False
    orden: int | None = Field(None, ge=0, description="Sin él, va al final.")
    ayuda: str = Field("", max_length=300)


def _opciones(opciones) -> list:
    return [o if isinstance(o, str) else o.model_dump(exclude_unset=True) for o in opciones]


@accion("campos.definir", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=DefinirIn,
        evento="campos.definido", servicio=servicios.definir)  # fmt: skip
def definir(usuario, datos: DefinirIn):
    """Crea un campo sobre un modelo registrado. La clave, el modelo y el tipo no cambian después."""
    return servicios.definir(
        usuario, modelo=datos.modelo, clave=datos.clave, etiqueta=datos.etiqueta, tipo=datos.tipo,
        opciones=_opciones(datos.opciones), requerido=datos.requerido, orden=datos.orden, ayuda=datos.ayuda,
    )  # fmt: skip


class EditarIn(Entrada):
    """Solo cambia lo que viene. Una opción que ya no viene queda retirada: sus valores se conservan."""

    id: int
    etiqueta: str = Field("", min_length=1, max_length=120)
    opciones: list[str | OpcionIn] = Field(default_factory=list)
    requerido: bool = False
    orden: int = Field(0, ge=0)
    ayuda: str = Field("", max_length=300)


@accion("campos.editar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=EditarIn, modelo=CampoPersonalizado,
        evento="campos.editado", servicio=servicios.editar)  # fmt: skip
def editar(usuario, campo: CampoPersonalizado, datos: EditarIn):
    """Cambia etiqueta, opciones, requerido, orden o ayuda."""
    cambios = {nombre: getattr(datos, nombre) for nombre in datos.model_fields_set - {"id"}}
    if "opciones" in cambios:
        cambios["opciones"] = _opciones(cambios["opciones"])
    return servicios.editar(campo, usuario, **cambios)


class CampoIn(Entrada):
    id: int


@accion("campos.desactivar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CampoIn,
        modelo=CampoPersonalizado, evento="campos.desactivado", servicio=servicios.desactivar)  # fmt: skip
def desactivar(usuario, campo: CampoPersonalizado, datos: CampoIn):
    """El campo deja de pedirse y de aceptar escrituras. Ningún valor se borra."""
    return servicios.desactivar(campo, usuario)


@accion("campos.activar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CampoIn,
        modelo=CampoPersonalizado, evento="campos.activado", servicio=servicios.activar)  # fmt: skip
def activar(usuario, campo: CampoPersonalizado, datos: CampoIn):
    """El campo vuelve a pedirse; los valores que ya tenía cada registro reaparecen."""
    return servicios.activar(campo, usuario)


@accion("campos.modelos", permiso=VER, efecto=Efecto.LEE)
def modelos(usuario, datos):
    """Los modelos que admiten campos, con el nombre de sus dos acciones de valores."""
    return {
        "modelos": [
            {
                "modelo": r.etiqueta,
                "permiso_ver": f"{r.modulo}.ver",
                "permiso_editar": f"{r.modulo}.editar",
                "leer": f"campos.valores.{r.etiqueta}",
                "escribir": f"campos.escribir.{r.etiqueta}",
            }
            for r in registro.registrados()
            if registro.admite(r.modelo)
        ]
    }


class ListarIn(Entrada):
    modelo: str = Field("", max_length=100, description="«app_label.modelo»; sin él, los de todos.")
    inactivos: bool = False
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("campos.listar", permiso=VER, efecto=Efecto.LEE, entrada=ListarIn)
def listar(usuario, datos: ListarIn):
    """Las definiciones, en su orden. Con el tope de `limite`; `ocultas` dice cuántas no caben."""
    consulta = CampoPersonalizado.objects.all()
    if datos.modelo:
        consulta = consulta.filter(modelo=datos.modelo.lower())
    if not datos.inactivos:
        consulta = consulta.filter(activo=True)
    total = consulta.count()
    filas = [servicios.resumen(c) for c in consulta[: datos.limite]]
    return {"campos": filas, "total": total, "ocultas": total - len(filas)}


@accion("campos.detalle", permiso=VER, efecto=Efecto.LEE, entrada=CampoIn, modelo=CampoPersonalizado)
def detalle(usuario, campo: CampoPersonalizado, datos: CampoIn):
    """Una definición."""
    return servicios.resumen(campo)


class ValoresIn(Entrada):
    id: int | str = Field(description="El pk del registro.")
    inactivos: bool = Field(False, description="Incluir los campos desactivados, que conservan sus valores.")


class EscribirIn(Entrada):
    id: int | str = Field(description="El pk del registro.")
    valores: dict[str, Any] = Field(
        description="{clave: valor}. null o vacío quita el valor. Lo que no viene no cambia."
    )


def registrar_acciones(modelo, nombre_modulo: str) -> None:
    def leer(usuario, objeto, datos: ValoresIn):
        """Los campos personalizados del registro: definición, valor y texto; `faltan` son los requeridos sin valor."""
        return {"id": objeto.pk, "texto": str(objeto), **servicios.ficha(objeto, inactivos=datos.inactivos)}

    def escribir(usuario, objeto, datos: EscribirIn):
        """Escribe campos personalizados del registro, con el permiso de editarlo. Lo que no viene no cambia."""
        cambios = servicios.escribir_valores(objeto, usuario, datos.valores)
        salida = {"id": objeto.pk, "cambios": cambios}
        return salida if cambios else Repetida(salida, "Ningún valor cambió.")

    # La acción es de quien registró el modelo: la instantánea del catálogo solo toma lo que vive en djangom.*.
    leer.__module__ = escribir.__module__ = modelo.__module__
    etiqueta = modelo._meta.label_lower
    accion(f"campos.valores.{etiqueta}", permiso=f"{nombre_modulo}.ver", efecto=Efecto.LEE, entrada=ValoresIn,
           modelo=modelo, servicio=servicios.ficha)(leer)  # fmt: skip
    accion(f"campos.escribir.{etiqueta}", permiso=f"{nombre_modulo}.editar", efecto=Efecto.ESCRIBE, entrada=EscribirIn,
           modelo=modelo, evento="campos.valores_escritos", servicio=servicios.escribir_valores)(escribir)  # fmt: skip
