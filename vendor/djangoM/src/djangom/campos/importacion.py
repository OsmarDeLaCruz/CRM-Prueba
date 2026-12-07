"""Los campos personalizados en una importación de djangom.importar.

    class ImportarContactos(ConCamposImportados, Importacion):    # el mixin primero
        modelo = Contacto
        llave = "correo"
        columnas = [col.Texto("correo", requerida=True), col.Texto("nombre", requerida=True)]

Cada campo activo agrega una columna que se reconoce por su etiqueta, su clave o «campo <clave>». Es opcional en el
archivo: una plantilla vieja sigue sirviendo, y un requerido que falta se reporta por fila en los registros nuevos. Si
un encabezado ya es de una columna del proyecto, gana la del proyecto.

Si el proyecto redefine `revisar` o `guardar`, llama a super(). Con guardar propio sin super, `valores_de_fila(fila)`
da {clave: valor} para pasarlo a servicios.escribir_valores.
"""

import re

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from djangom.importar import columnas as col
from djangom.importar.columnas import ErrorDeCelda, texto_de_celda

from . import servicios, tipos
from .models import PREFIJO, Tipo

_SEPARA_OPCIONES = re.compile(r"\s*[,;|]\s*")
_LECTOR = {
    Tipo.NUMERO: col.Entero,
    Tipo.DECIMAL: col.Decimal,
    Tipo.FECHA: col.Fecha,
    Tipo.BOOLEANO: col.Booleano,
}


class ColumnaCampo(col.Columna):
    """Lee la celda con las reglas de djangom.importar (dd/mm/aaaa, «$1,234.50», «sí») y la pasa a `tipos.convertir`.
    Una opción retirada se acepta aquí: la fila decide, porque el registro puede conservarla (`revisar`)."""

    def __init__(self, definicion):
        super().__init__(definicion.llave, definicion.etiqueta, encabezados=[definicion.clave.replace("_", " ")])
        self.definicion = definicion
        self.tipo = definicion.tipo
        self._usuarios: dict = {}
        lector = _LECTOR.get(definicion.tipo)
        self._lector = lector(definicion.llave, definicion.etiqueta) if lector else None
        self._opcion = None
        if definicion.con_opciones:
            pares = [(o["valor"], o["etiqueta"]) for o in definicion.opciones]
            self._opcion = col.Opcion(definicion.llave, definicion.etiqueta, opciones=pares)

    def _usuario(self, valor):
        texto = texto_de_celda(valor)
        if texto not in self._usuarios:
            modelo = get_user_model()
            usuario = modelo._base_manager.filter(**{modelo.USERNAME_FIELD: texto}).first()
            self._usuarios[texto] = usuario.pk if usuario is not None else None
        if self._usuarios[texto] is None:
            raise ErrorDeCelda(f"no hay un usuario «{texto}».")
        return self._usuarios[texto]

    def convertir(self, valor):
        d = self.definicion
        if d.tipo == Tipo.OPCION_MULTIPLE:
            partes = [p for p in _SEPARA_OPCIONES.split(texto_de_celda(valor)) if p]
            leido = [self._opcion.convertir(p) for p in partes]
        elif d.tipo == Tipo.OPCION:
            leido = self._opcion.convertir(valor)
        elif d.tipo == Tipo.USUARIO:
            leido = self._usuario(valor)
        elif self._lector is not None:
            leido = self._lector.convertir(valor)
        else:
            leido = texto_de_celda(valor)
        try:
            return tipos.convertir(d, leido, vigente=False)
        except ValidationError as error:
            raise ErrorDeCelda(" ".join(error.messages)) from None


def columnas_importar(modelo) -> list[ColumnaCampo]:
    return [ColumnaCampo(c) for c in servicios.definiciones(modelo)]


def valores_de_fila(fila: dict) -> dict:
    """{clave: valor} de los campos personalizados de una fila limpia de la importación."""
    return {k.removeprefix(PREFIJO): v for k, v in fila.items() if k.startswith(PREFIJO)}


class ConCamposImportados:
    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario
        self._definidos = {c.clave: c for c in servicios.definiciones(self.modelo, inactivos=True)}
        for columna in columnas_importar(self.modelo):
            self.columnas.append(columna)
            # setdefault y no el error de la clase: una etiqueta que escribió un administrador no debe tumbar la
            # pantalla de importar.
            for nombre in columna.nombres():
                self._por_nombre.setdefault(nombre, columna)

    def revisar(self, fila: dict, existente) -> None:
        super().revisar(fila, existente)
        try:
            servicios.validar(
                self.modelo, valores_de_fila(fila), objeto=existente, completo=existente is None,
                definidos=self._definidos,
            )  # fmt: skip
        except ValidationError as error:
            raise ValidationError(
                {f"{PREFIJO}{clave}": mensajes for clave, mensajes in error.message_dict.items()}
            ) from None

    def cambios(self, fila: dict, existente) -> list[str]:
        guardados = servicios.crudos(existente)
        propios = [
            f"{PREFIJO}{clave}" for clave, valor in valores_de_fila(fila).items() if guardados.get(clave) != valor
        ]
        return [*super().cambios(fila, existente), *propios]

    def guardar(self, fila: dict, existente):
        objeto = super().guardar(fila, existente)
        servicios.escribir_valores(objeto, self.usuario, valores_de_fila(fila), definidos=self._definidos)
        return objeto
