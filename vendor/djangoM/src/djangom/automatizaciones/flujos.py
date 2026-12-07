"""Flujos en Python (fase F): una automatización escrita como función, para lo que no cabe en pasos JSON.

    # ventas/flujos.py, que se carga solo al arrancar (como acciones.py)
    from decimal import Decimal
    from djangom.automatizaciones import flujo

    @flujo("ventas.seguimiento_grande", disparador={"evento": "ventas.enviada"}, cuenta="servicio-ventas")
    def seguimiento(ctx):
        "Una llamada por cada venta grande."
        venta = ctx.accion("ventas.detalle", {"id": ctx.variables["evento"]["object_id"]})
        if Decimal(venta["total"]) > 50000:
            ctx.accion("actividades.crear", {...})

    python manage.py automatizaciones sincronizar_flujos   # también corre solo en post_migrate

Cada flujo tiene una `Regla` (`Regla.flujo` = su nombre, `pasos` vacío) con el disparador y las condiciones que
declara el decorador; cualquier disparador de las fases A y B sirve. La crea o la pone al día `sincronizar()`, inactiva
al crearse: activarla es decisión de una persona (`automatizaciones.activar`), que pasa por las mismas revisiones que
una regla (la cuenta no puede tener más nivel que ella). `cuenta` es el username de una cuenta de servicio; sin una
válida la regla queda sin cuenta y no se activa. Disparo, historial (`EjecucionDeRegla`, `PasoEjecutado`), profundidad
de cadena y «no se dispara con lo propio» son los de cualquier regla. Un flujo con disparador webhook no trae URL:
se genera con `automatizaciones.rotar_webhook`, que la muestra una vez.

El contexto `ctx`:
- `ctx.variables`: lo del disparo (`evento`, `disparo`, `objeto` o `webhook`), de solo lectura.
- `ctx.accion(nombre, datos)`: corre la acción como la cuenta del flujo por la vía «automatizacion» (permiso del rol y
  alcance de agentes), con la clave de idempotencia `<token>:f<n>` (n, el orden de la llamada en el flujo), y devuelve
  su salida JSON. Deja su `PasoEjecutado`. Si la acción falla lanza su `ErrorDeAccion`; sin atraparlo, la ejecución
  queda fallida con el resultado («negada», «invalida»...).
- `ctx.log(texto)`: un paso de tipo «log» en el historial.

Regla del determinismo: reintentar una ejecución fallida vuelve a correr la función desde el inicio. Las acciones que
ya se hicieron no se repiten: su clave devuelve el resultado guardado. Por eso, con las mismas variables, el flujo
debe pedir las mismas acciones con los mismos datos y en el mismo orden: nada de `random`, `now()` ni lecturas que
cambien entre intentos para decidir qué acción pedir o con qué datos (una clave con otros datos es ClaveEnConflicto).
Las lecturas (efecto «lee») no llevan clave y se vuelven a hacer.

Un error del código del flujo deja la ejecución fallida con el tipo de error, su mensaje y un extracto del traceback
(archivo, línea y función de los últimos marcos, sin variables ni código fuente), acotado a ERROR_MAX caracteres.

Esperas: `ctx.esperar(timedelta(days=3))` o `ctx.esperar(hasta=fecha)` deja la ejecución esperando (`Suspender`).
Al retomarse, la función corre otra vez desde el inicio: las acciones hechas devuelven lo guardado por su clave y la
espera ya cumplida sigue de largo, así que el código del flujo debe ser determinista entre una corrida y otra.

Ajustes (`DJANGOM`): AUTOMATIZACIONES_FLUJO_PASOS_MAX (200), tope de acciones y logs por ejecución de un flujo;
AUTOMATIZACIONES_FLUJOS_AL_MIGRAR (True), sincronizar los flujos en post_migrate.
"""

import inspect
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from pydantic import TypeAdapter, ValidationError

from djangom import acciones, contexto
from djangom.acciones.errores import ErrorDeAccion
from djangom.acciones.models import CuentaDeServicio
from djangom.acciones.registro import NOMBRE
from djangom.acciones.salida import a_json as a_json_valor
from djangom.conf import ajuste

from .esperas import espera_max_dias
from .esquema import Disparador, Grupo, a_json, fecha_iso
from .models import EjecucionDeRegla, Estado, PasoEjecutado, Regla

ERROR_MAX = 2000
MARCOS = 5
_DISPARADOR = TypeAdapter(Disparador)


@dataclass(frozen=True)
class Flujo:
    nombre: str
    funcion: Callable
    disparador_tipo: str
    disparador_config: dict
    cuenta: str
    condiciones: dict = field(default_factory=dict)
    se_dispara_con_lo_propio: bool = False
    descripcion: str = field(default="", compare=False)


_registro: dict[str, Flujo] = {}


def flujo(nombre: str, *, disparador: dict, cuenta: str, condiciones: dict | None = None,
          se_dispara_con_lo_propio: bool = False):  # fmt: skip
    """Registra la función como flujo. `disparador` y `condiciones` tienen la forma de los de una regla."""

    def decorar(funcion: Callable) -> Callable:
        registrar(nombre, funcion, disparador=disparador, cuenta=cuenta, condiciones=condiciones,
                  se_dispara_con_lo_propio=se_dispara_con_lo_propio)  # fmt: skip
        return funcion

    return decorar


def registrar(nombre, funcion, *, disparador, cuenta, condiciones=None, se_dispara_con_lo_propio=False) -> Flujo:
    if not NOMBRE.match(nombre) or len(nombre) > 120:
        raise ImproperlyConfigured(f"Nombre de flujo inválido: {nombre!r} (modulo.nombre, en minúsculas).")
    if nombre in _registro:
        raise ImproperlyConfigured(f"Flujo registrado dos veces: {nombre!r}.")
    if not isinstance(cuenta, str) or not cuenta:
        raise ImproperlyConfigured(f"{nombre}: `cuenta` es el username de una cuenta de servicio.")
    try:
        valido = _DISPARADOR.validate_python(disparador)
        grupo = Grupo.model_validate(condiciones) if condiciones else None
    except ValidationError as error:
        raise ImproperlyConfigured(f"{nombre}: disparador o condiciones inválidos: {error}") from None
    definicion = Flujo(
        nombre=nombre, funcion=funcion, disparador_tipo=valido.tipo, disparador_config=a_json(valido, {"tipo"}),
        cuenta=cuenta, condiciones=a_json(grupo), se_dispara_con_lo_propio=bool(se_dispara_con_lo_propio),
        descripcion=inspect.getdoc(funcion) or "",
    )  # fmt: skip
    _registro[nombre] = definicion
    return definicion


def todos() -> list[Flujo]:
    return sorted(_registro.values(), key=lambda f: f.nombre)


def obtener(nombre: str) -> Flujo | None:
    return _registro.get(nombre)


def quitar(nombre: str) -> None:
    """Solo para pruebas que registran flujos de mentira."""
    _registro.pop(nombre, None)


def _cuenta_de(username: str):
    """El usuario de la cuenta de servicio con ese username, o None: una persona no sirve de cuenta."""
    return (
        get_user_model().objects.filter(username=username, pk__in=CuentaDeServicio.objects.values("usuario_id")).first()
    )


def sincronizar() -> dict:
    """Crea la Regla de cada flujo registrado (inactiva) y pone al día disparador, condiciones y cuenta de las que ya
    existen, subiendo su versión si algo cambió. Una regla activa que se queda sin cuenta válida se pausa. La regla de
    un flujo que ya no está en el código se pausa y se conserva, con su historial."""
    resumen = {"creadas": [], "actualizadas": [], "pausadas": [], "sin_cuenta": []}
    for definicion in todos():
        cuenta = _cuenta_de(definicion.cuenta)
        if cuenta is None:
            resumen["sin_cuenta"].append(definicion.nombre)
        deseado = {
            "disparador_tipo": definicion.disparador_tipo,
            "disparador_config": definicion.disparador_config,
            "condiciones": definicion.condiciones,
            "se_dispara_con_lo_propio": definicion.se_dispara_con_lo_propio,
            "cuenta_id": None if cuenta is None else cuenta.pk,
            "pasos": [],
        }
        regla = Regla.objects.filter(flujo=definicion.nombre).first()
        if regla is None:
            Regla.objects.create(nombre=definicion.nombre, flujo=definicion.nombre, activa=False, **deseado)
            resumen["creadas"].append(definicion.nombre)
            continue
        cambios = [campo for campo, valor in deseado.items() if getattr(regla, campo) != valor]
        if regla.activa and cuenta is None:
            regla.activa = False
            cambios.append("activa")
            resumen["pausadas"].append(definicion.nombre)
        if cambios:
            for campo, valor in deseado.items():
                setattr(regla, campo, valor)
            regla.version += 1
            regla.modificada = contexto.ahora()
            regla.save()
            resumen["actualizadas"].append(definicion.nombre)
    huerfanas = Regla.objects.exclude(flujo="").exclude(flujo__in=list(_registro)).filter(activa=True)
    resumen["pausadas"] += list(huerfanas.values_list("flujo", flat=True))
    huerfanas.update(activa=False)
    return resumen


def al_migrar(sender=None, using="default", **kwargs) -> None:
    """Receptor de post_migrate: solo en la base por defecto y si la tabla de reglas ya trae la columna `flujo`."""
    from django.db import DEFAULT_DB_ALIAS, connections

    if using != DEFAULT_DB_ALIAS or not ajuste("AUTOMATIZACIONES_FLUJOS_AL_MIGRAR", True):
        return
    conexion = connections[using]
    if Regla._meta.db_table not in conexion.introspection.table_names():
        return
    with conexion.cursor() as cursor:  # con una migración parcial (antes de 0005_flujos) la columna aún no existe
        columnas = {c.name for c in conexion.introspection.get_table_description(cursor, Regla._meta.db_table)}
    if "flujo" not in columnas:
        return
    sincronizar()


class Suspender(BaseException):  # noqa: N818 - es una señal, no un error
    """La lanza `ctx.esperar`: el motor deja la ejecución esperando hasta `hasta`. Hereda de BaseException para que
    un `except Exception` en el código del flujo no se la trague y el flujo siga sin esperar."""

    def __init__(self, hasta=None, motivo: str = ""):
        super().__init__(motivo or "Esperar")
        self.hasta = hasta
        self.motivo = motivo


class _Tope(Exception):  # noqa: N818
    pass


def _solo_lectura(valor):
    if isinstance(valor, Mapping):
        return MappingProxyType({k: _solo_lectura(v) for k, v in valor.items()})
    if isinstance(valor, list | tuple):
        return tuple(_solo_lectura(v) for v in valor)
    return valor


def _descongelar(valor):
    """Lo inverso de `_solo_lectura` para los datos de `ctx.accion`: un subobjeto de `ctx.variables` pasado tal cual
    llegaría como mappingproxy, que la entrada estricta rechaza y la bitácora guardaría como texto."""
    if isinstance(valor, MappingProxyType | dict):
        return {k: _descongelar(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [_descongelar(v) for v in valor]
    return valor


class Contexto:
    """Lo que recibe la función del flujo. Ver el docstring del módulo."""

    def __init__(self, ejecucion: EjecucionDeRegla, cuenta, token: str):
        self._ejecucion, self._cuenta, self._token = ejecucion, cuenta, token
        self._orden = 0
        self._tope = int(ajuste("AUTOMATIZACIONES_FLUJO_PASOS_MAX", 200))
        self.fallo: str = ""
        self.variables = _solo_lectura({k: v for k, v in (ejecucion.variables or {}).items() if k != "pasos"})

    def _siguiente(self) -> int:
        if self._orden >= self._tope:
            raise _Tope(f"El flujo pasó el tope de {self._tope} pasos (AUTOMATIZACIONES_FLUJO_PASOS_MAX).")
        orden = self._orden
        self._orden += 1
        return orden

    def _previo(self, orden: int, tipo: str) -> PasoEjecutado | None:
        """El paso bueno de un intento anterior en ese orden: al reintentar no se duplica en el historial."""
        return self._ejecucion.pasos_ejecutados.filter(orden=orden, tipo=tipo, error="").order_by("-pk").first()

    def accion(self, nombre: str, datos: dict | None = None):
        orden = self._siguiente()
        datos = _descongelar(datos or {})
        entrada = {"accion": nombre, "datos": a_json_valor(datos)}
        try:
            from .motor import confirmacion_aprobada

            hecho = acciones.ejecutar(nombre, self._cuenta, datos, via="automatizacion", token_id=self._token,
                                      clave_idempotencia=f"{self._token}:f{orden}",
                                      confirmacion=confirmacion_aprobada(nombre, self._cuenta, self._token, datos))  # fmt: skip
        except ErrorDeAccion as error:
            from djangom.acciones.models import Ejecucion

            bitacora = Ejecucion.objects.filter(token_id=self._token, accion=nombre[:80]).order_by("-pk").first()
            PasoEjecutado.objects.create(
                ejecucion=self._ejecucion, orden=orden, tipo="accion", entrada=entrada,
                salida={"resultado": error.resultado, "errores": error.errores}, error=error.mensaje,
                accion_ejecucion=bitacora,
            )  # fmt: skip
            self.fallo = f"Paso {orden + 1} ({nombre}) {error.resultado}: {error.mensaje}"
            raise
        if self._previo(orden, "accion") is None:
            PasoEjecutado.objects.create(ejecucion=self._ejecucion, orden=orden, tipo="accion", entrada=entrada,
                                         salida=hecho.salida, accion_ejecucion_id=hecho.ejecucion)  # fmt: skip
        self.fallo = ""
        return a_json_valor(hecho.salida)  # copia: cambiarla no toca lo guardado

    def esperar(self, duracion: timedelta | None = None, *, hasta=None) -> None:
        """Detiene el flujo hasta `hasta` (con zona) o ahora + `duracion`. Al retomarse, la función vuelve a correr
        desde el inicio: las acciones ya hechas devuelven lo guardado y esta espera, ya cumplida, sigue de largo."""
        orden = self._siguiente()
        previo = self._previo(orden, "esperar")
        if previo is not None:
            reanudar = fecha_iso((previo.salida or {}).get("reanudar_en", ""))
        else:
            if (duracion is None) == (hasta is None):
                raise ValueError("ctx.esperar pide `duracion` o `hasta`, uno de los dos.")
            ahora = contexto.ahora()
            reanudar = hasta if hasta is not None else ahora + duracion
            if timezone.is_naive(reanudar):
                raise ValueError("`hasta` necesita zona horaria.")
            if reanudar - ahora > timedelta(days=espera_max_dias()):
                raise ValueError(f"La espera pasa el tope de {espera_max_dias()} días.")
            PasoEjecutado.objects.create(
                ejecucion=self._ejecucion, orden=orden, tipo="esperar", entrada={"hasta": reanudar.isoformat()},
                salida={"reanudar_en": reanudar.isoformat()},
            )  # fmt: skip
        if reanudar is not None and reanudar > contexto.ahora():
            raise Suspender(reanudar)

    def log(self, texto) -> None:
        orden = self._siguiente()
        texto = str(texto)[:2000]
        if self._previo(orden, "log") is None:
            PasoEjecutado.objects.create(ejecucion=self._ejecucion, orden=orden, tipo="log", entrada={"texto": texto})


def _corta(ruta: str) -> str:
    return "/".join(Path(ruta).parts[-2:])


def extracto(error: BaseException) -> str:
    """Tipo, mensaje y los últimos marcos (archivo:línea en función), sin locales, código fuente ni rutas absolutas."""
    mensaje = str(error)[:500]
    marcos = traceback.extract_tb(error.__traceback__)[-MARCOS:]
    lineas = [f"  {_corta(m.filename)}:{m.lineno} en {m.name}" for m in marcos]
    return "\n".join([f"{type(error).__name__}: {mensaje}", *lineas])[:ERROR_MAX]


def correr(ejecucion: EjecucionDeRegla, cuenta) -> tuple[str, str]:
    """Corre la función del flujo de la regla. Devuelve (estado, motivo) para que el motor termine la ejecución."""
    from .motor import token_de

    definicion = obtener(ejecucion.regla.flujo)
    if definicion is None:
        return Estado.FALLIDA, f"El flujo {ejecucion.regla.flujo!r} no está en el código."
    ctx = Contexto(ejecucion, cuenta, token_de(ejecucion))
    try:
        definicion.funcion(ctx)
    except Suspender as espera:
        ejecucion.paso_actual = min(ctx._orden, 32767)
        ejecucion.estado, ejecucion.reanudar_en = Estado.ESPERANDO, espera.hasta
        ejecucion.save(update_fields=["paso_actual", "estado", "reanudar_en"])
        return None  # queda esperando: el barrido de esperas la retoma (esperas.reanudar_vencidas)
    except _Tope as error:
        return Estado.FALLIDA, str(error)
    except ErrorDeAccion as error:
        return Estado.FALLIDA, ctx.fallo or extracto(error)
    except Exception as error:
        return Estado.FALLIDA, extracto(error)
    finally:
        ejecucion.paso_actual = min(ctx._orden, 32767)
    return Estado.HECHA, ""
