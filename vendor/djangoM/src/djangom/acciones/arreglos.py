"""Arreglos de datos en masa: comandos versionados en el repo del CRM que un agente corre en el servidor.

    class Command(Arreglo):
        help = "Quita los espacios de los teléfonos."
        permiso = "contactos.editar"          # obligatorio: el usuario del arreglo lo necesita

        def filas(self, **opciones):
            return Contacto.objects.filter(telefono__contains=" ")   # lo pendiente: se cuenta antes y después

        def aplicar(self, filas, usuario, **opciones):
            for c in filas:
                c.telefono = c.telefono.replace(" ", "")
                c.save(update_fields=["telefono"])
            return len(filas)                                          # filas cambiadas (opcional)

    python manage.py <comando> [--de-verdad --respaldo <ruta-o-id>] [--clave K] [--usuario agente]

Simula por default: todo corre en una transacción que se revierte, así que la salida de una simulación es lo que
haría de verdad en la base. Escribe solo con `--de-verdad`; sin DEBUG exige además `--respaldo`, la constancia del
respaldo previo (regla de respaldos de Chamba), y la deja en la bitácora. Corre en la vía "cli".

Compuertas que aplican a un arreglo, y solo estas:

- `permiso`, obligatorio en cada subclase (una sin él no carga): el rol del usuario lo necesita (`permisos.puede`).
- El usuario es una `CuentaDeServicio` activa (la cuenta `agente` por default). Solo con DEBUG se acepta la cuenta de
  una persona, para probar en local.
- Simulación por default, `--respaldo` sin DEBUG, idempotencia por `--clave` y fila en `Ejecucion`.

No aplican, porque el arreglo no pasa por el ejecutor de acciones: el alcance de agentes (`ACCIONES_AGENTES`), sus
topes y confirmaciones, `solo_personas` ni el alcance por registro de `permisos`. El código del arreglo es del CRM,
revisado y versionado; si `aplicar` llama a `acciones.ejecutar`, esa llamada sí pasa por todas, en la vía "cli".

Efectos fuera de la base: la simulación solo revierte la base. Un arreglo que manda correo, llama por HTTP o encola
trabajos declara `externo = True`, y entonces no se simula (como las acciones `externa` del ejecutor): se corre con
`--de-verdad`. Por si un arreglo lo olvida, durante la simulación el correo va al backend en memoria. Ojo: Procrastinate
usa su propia conexión, así que un trabajo encolado durante la simulación no se revierte con ella.

El rastro va a `Ejecucion` (accion="arreglo.<comando>") y no a `auditoria`: un arreglo es una operación de un agente
sobre muchas filas, no el cambio de un objeto, y `Ejecucion` ya trae lo que hace falta (usuario, vía, datos,
resultado, simulada, clave de idempotencia con su restricción única). La fila `ok` se escribe dentro de la misma
transacción que el cambio: existe si y solo si el cambio existe. Si el arreglo toca modelos auditados, sus registros
de `auditoria` salen además por su cuenta.

Con `--clave` (100 caracteres a lo más), repetir la misma clave con los mismos argumentos no vuelve a aplicar el
arreglo; con otros argumentos es un error.

Sin abreviaturas de opciones: con las de argparse, `--usu admin` pasaría por `--usuario admin` y burlaría al
envoltorio `herramientas/crm`.
"""

import json
import time

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.test.utils import override_settings

from djangom import contexto

from .models import CuentaDeServicio, Ejecucion, Resultado

CLAVE_MAX = 100  # Ejecucion.clave_idempotencia

# Opciones del arreglo que no son sus argumentos: no entran en la comparación de la clave.
_PROPIAS = {"de_verdad", "simular", "usuario", "respaldo", "clave"}
_DE_DJANGO = {"verbosity", "settings", "pythonpath", "traceback", "no_color", "force_color", "skip_checks"}


class _Revertir(Exception):
    pass


class Arreglo(BaseCommand):
    """Base de un arreglo en masa. La subclase define `permiso`, `filas` y `aplicar`, y si quiere `argumentos`,
    `describir` y `externo`. Una base intermedia sin `permiso` declara `abstracto = True`."""

    permiso = ""
    externo = False
    muestra = 5
    abstracto = True

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.__dict__.get("abstracto"):
            return
        cls.abstracto = False
        if not isinstance(cls.permiso, str) or not cls.permiso.strip():
            raise ImproperlyConfigured(
                f"{cls.__module__}.{cls.__qualname__}: un Arreglo declara `permiso` (p. ej. \"contactos.editar\")."
            )

    def argumentos(self, parser) -> None:
        """Los argumentos propios del arreglo."""

    def filas(self, **opciones):
        """QuerySet de lo que el arreglo toca o deja pendiente; se cuenta antes y después de aplicar."""
        raise NotImplementedError

    def aplicar(self, filas, usuario, **opciones) -> int | None:
        """Hace el cambio sobre `filas`. Devuelve cuántas cambió, o None si no lo sabe."""
        raise NotImplementedError

    def describir(self, fila) -> str:
        return f"#{fila.pk} {fila}"[:120]

    def create_parser(self, prog_name, subcommand, **kwargs):
        parser = super().create_parser(prog_name, subcommand, **kwargs)
        parser.allow_abbrev = False
        return parser

    def add_arguments(self, parser):
        parser.add_argument("--de-verdad", action="store_true", help="Escribe. Sin esto, simula y revierte.")
        parser.add_argument("--simular", action="store_true", help="Simula (es el default; explícito por claridad).")
        parser.add_argument("--usuario", default="agente", help="Cuenta de servicio que corre el arreglo.")
        parser.add_argument("--respaldo", default="", help="Ruta o id del respaldo previo; obligatorio sin DEBUG.")
        parser.add_argument("--clave", default="", help="Clave de idempotencia: repetirla no vuelve a aplicar.")
        self.argumentos(parser)

    def handle(self, *args, **opciones):
        if self.abstracto or not self.permiso.strip():
            raise CommandError("Este arreglo no declara `permiso`: no se corre.")
        if opciones["de_verdad"] and opciones["simular"]:
            raise CommandError("Usa --simular o --de-verdad, no los dos.")
        de_verdad = opciones["de_verdad"]
        if not de_verdad and self.externo:
            raise CommandError(
                f"{self._nombre()} tiene efectos fuera de la base (externo = True): no se puede simular. Revísalo y "
                "córrelo con --de-verdad."
            )
        clave = opciones["clave"]
        if len(clave) > CLAVE_MAX:
            raise CommandError(f"--clave pasa de {CLAVE_MAX} caracteres.")
        respaldo = opciones["respaldo"].strip()
        if de_verdad and not settings.DEBUG and not respaldo:
            raise CommandError(
                "--de-verdad sin DEBUG exige --respaldo <ruta-o-id>: respalda la base antes de un arreglo en masa."
            )
        usuario = self._usuario(opciones["usuario"])
        nombre = f"arreglo.{self._nombre()}"[:80]
        argumentos = _argumentos(opciones)
        datos = {"argumentos": argumentos, "respaldo": respaldo}
        inicio = time.monotonic()
        with contexto.usar(via="cli"):
            from djangom import permisos

            if not permisos.puede(usuario, self.permiso):
                self._anotar(nombre, usuario, Resultado.NEGADA, datos, inicio, clave="",
                             motivo=f"Sin el permiso {self.permiso}.")  # fmt: skip
                raise CommandError(f"negada: {usuario} no tiene {self.permiso}.")
            if clave and (previo := self._previo(nombre, usuario, clave, argumentos)):
                return self._repetido(previo)
            try:
                resumen, ejecucion = self._correr(nombre, usuario, datos, clave, de_verdad, inicio, opciones)
            except IntegrityError:
                previo = self._previo(nombre, usuario, clave, argumentos) if clave else None
                if previo is None:
                    raise
                return self._repetido(previo)
            if not de_verdad:
                ejecucion = self._anotar(nombre, usuario, Resultado.SIMULADA, datos, inicio, clave="", salida=resumen)
        self._imprimir(resumen, usuario, de_verdad, ejecucion.pk)

    def _correr(self, nombre, usuario, datos, clave, de_verdad, inicio, opciones):
        propias = {k: v for k, v in opciones.items() if k not in _PROPIAS}
        resumen = ejecucion = None
        # Un arreglo que olvidó declarar `externo` no manda correos reales mientras simula.
        correo = (
            override_settings()
            if de_verdad
            else override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
        )
        try:
            with correo, transaction.atomic():
                filas = self.filas(**propias)
                antes = filas.count()
                muestra = [self.describir(f) for f in filas[: self.muestra]]
                cambiadas = self.aplicar(filas, usuario, **propias)
                resumen = {"antes": antes, "despues": self.filas(**propias).count(), "cambiadas": cambiadas,
                           "muestra": muestra}  # fmt: skip
                if not de_verdad:
                    raise _Revertir
                ejecucion = self._anotar(nombre, usuario, Resultado.OK, datos, inicio, clave=clave, salida=resumen)
        except _Revertir:
            pass
        return resumen, ejecucion

    def _nombre(self) -> str:
        return self.__class__.__module__.rsplit(".", 1)[-1]

    def _usuario(self, nombre: str):
        modelo = get_user_model()
        try:
            usuario = modelo.objects.get_by_natural_key(nombre)
        except modelo.DoesNotExist:
            raise CommandError(f"No existe el usuario {nombre!r} (crea la cuenta con `cuenta_agente`).") from None
        if not usuario.is_active:
            raise CommandError(f"El usuario {nombre!r} está desactivado.")
        if not settings.DEBUG and not CuentaDeServicio.objects.filter(usuario=usuario).exists():
            raise CommandError(
                f"{nombre!r} no es una cuenta de servicio: un arreglo corre como la cuenta del agente "
                "(`cuenta_agente`). Solo con DEBUG se acepta una persona."
            )
        return usuario

    def _previo(self, nombre, usuario, clave, argumentos) -> Ejecucion | None:
        previo = Ejecucion.objects.filter(
            usuario=usuario, accion=nombre, clave_idempotencia=clave, resultado=Resultado.OK
        ).first()
        if previo is not None and previo.datos.get("argumentos") != argumentos:
            raise CommandError(f"La clave {clave!r} ya se usó con otros argumentos en {nombre}.")
        return previo

    def _anotar(self, nombre, usuario, resultado, datos, inicio, *, clave, salida=None, motivo="") -> Ejecucion:
        ctx = contexto.actual()
        return Ejecucion.objects.create(
            accion=nombre, usuario=usuario, via=ctx.via, token_id=ctx.token_id, resultado=resultado, motivo=motivo,
            datos=datos, salida=salida, clave_idempotencia=clave, duracion_ms=int((time.monotonic() - inicio) * 1000),
        )  # fmt: skip

    def _repetido(self, previo: Ejecucion) -> None:
        self.stdout.write(f"repetido {previo.accion}: ya se aplicó con esta clave, no se vuelve a aplicar "
                          f"ejecucion={previo.pk}")  # fmt: skip

    def _imprimir(self, resumen, usuario, de_verdad, ejecucion) -> None:
        if de_verdad:
            self.stdout.write(f"hecho {self._nombre()} usuario={usuario}")
        else:
            self.stdout.write(f"simulado {self._nombre()} usuario={usuario} (se revirtió; --de-verdad para escribir)")
        self.stdout.write(f"antes: {resumen['antes']}")
        for linea in resumen["muestra"]:
            self.stdout.write(f"  {linea}")
        if resumen["antes"] > len(resumen["muestra"]):
            self.stdout.write(f"  … y {resumen['antes'] - len(resumen['muestra'])} más")
        if resumen["cambiadas"] is not None:
            self.stdout.write(f"cambiadas: {resumen['cambiadas']}")
        self.stdout.write(f"despues: {resumen['despues']}")
        self.stdout.write(f"ejecucion={ejecucion}")


def _argumentos(opciones: dict) -> dict:
    """Los argumentos propios del arreglo, en JSON: lo que la clave compara y la bitácora guarda."""
    propios = {k: v for k, v in opciones.items() if k not in _PROPIAS | _DE_DJANGO and k not in {"stdout", "stderr"}}
    return json.loads(json.dumps(propios, default=str, sort_keys=True))


def es_arreglo(comando) -> bool:
    return isinstance(comando, Arreglo) and not comando.abstracto
