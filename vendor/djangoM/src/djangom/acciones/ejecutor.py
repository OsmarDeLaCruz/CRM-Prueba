"""El ejecutor: el único camino por el que un agente toca el CRM, y el que usan las vistas para escribir.

En orden: la acción existe, el rol alcanza su permiso, el alcance de agentes la deja pasar, la entrada cumple su
esquema, el objeto está entre los que el usuario ve (si no, «no encontrado»), y el servicio corre dentro de una
transacción junto con su Ejecucion y su Evento. Lo negado y lo fallido también queda en Ejecucion.

En una vía de agente, además, las compuertas del alcance (`compuertas`): límite de tasa, confirmación de una persona y
topes de monto y de operaciones.
"""

import hashlib
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import uuid4

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, router, transaction
from django.http import Http404
from django.utils import timezone
from pydantic import ValidationError as ErrorDeEsquema

from djangom import contexto, permisos
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste

from . import alcance, compuertas, registro, secretos
from .errores import (
    ClaveEnConflicto,
    EnCurso,
    EntradaInvalida,
    ErrorDeAccion,
    FueraDeAlcance,
    NoEncontrado,
    NoSimulable,
    ReglaDeNegocio,
    SinPermiso,
)
from .models import Ejecucion, Evento, Resultado
from .salida import a_json


@dataclass(frozen=True)
class Hecho:
    """Lo que devuelve el ejecutor. `valor` es lo que devolvió la función (la venta, el pago) para que la vista arme
    su respuesta; al repetir una clave de idempotencia solo queda `salida`, el JSON guardado."""

    accion: str
    salida: object
    ejecucion: int | None
    valor: object = None
    simulada: bool = False
    repetida: bool = False


class _Revertir(Exception):
    def __init__(self, hecho: Hecho | None):
        self.hecho = hecho


@contextmanager
def _organizacion_de_agente(usuario) -> Generator[None]:
    """Un agente no tiene sesión: su organización activa la guarda djangom.organizacion por credencial. La persona ya la
    trae del middleware, y un transporte que la fijó con `contexto.usar` manda."""
    ctx = contexto.actual()
    pk = None
    if ctx.es_agente and ctx.organizacion_id is None and apps.is_installed("djangom.organizacion"):
        from djangom.organizacion.activa import de_agente

        pk = de_agente(usuario)
    if pk is None:
        yield
        return
    with contexto.usar(organizacion=pk):
        yield


def ejecutar(
    nombre: str,
    usuario,
    datos: dict | None = None,
    *,
    simular: bool = False,
    clave_idempotencia: str = "",
    via: str | None = None,
    token_id: str | None = None,
    confirmacion: int | None = None,
) -> Hecho:
    """Corre una acción del catálogo como `usuario`. `via` y `token_id` fijan el contexto (la vista no los pasa:
    queda "web"). `simular` revierte todo y devuelve lo que habría pasado. Lanza un ErrorDeAccion con el motivo.

    Si el alcance pide confirmar la acción, lanza RequiereConfirmacion con el id de la Confirmacion creada; cuando una
    persona la aprueba, la misma llamada con `confirmacion=<id>` corre una sola vez."""
    with contexto.usar(via=via, token_id=token_id), _organizacion_de_agente(usuario):
        return _correr(
            nombre, usuario, datos, simular=simular, clave_idempotencia=clave_idempotencia, confirmacion=confirmacion
        )


def lote(pasos, usuario, *, simular: bool = False, via: str | None = None, token_id: str | None = None) -> list[Hecho]:
    """[(nombre, datos), …] en una sola transacción: si un paso falla no queda ninguno, y la bitácora guarda cuál
    falló y por qué. Cada paso pasa por todas las revisiones de `ejecutar`.

    shortcut: una sola transacción en la base por defecto; con un router que reparta modelos entre bases, el lote no es
    atómico entre ellas. Mejorarlo si algún CRM usa más de una base de escritura.
    """
    pasos = [(str(n), d) for n, d in pasos]
    marca = uuid4().hex
    hechos: list[Hecho] = []
    with contexto.usar(via=via, token_id=token_id), _organizacion_de_agente(usuario):
        inicio = time.monotonic()
        if simular:
            # Los pasos corren de verdad y el rollback final solo deshace la base: un correo o un archivo ya salió.
            for nombre, datos in pasos:
                definicion = registro.todas_por_nombre().get(nombre)
                if definicion is not None and definicion.externa:
                    error = NoSimulable(f"{nombre} tiene efectos fuera de la base: el lote no se puede simular.")
                    _anotar_fallo(nombre, usuario, datos, error, inicio, lote_id=marca)
                    raise error
        try:
            with transaction.atomic():
                for nombre, datos in pasos:
                    hechos.append(_correr(nombre, usuario, datos, lote_id=marca, anotar_fallo=False))
                if simular:
                    raise _Revertir(None)
        except _Revertir:
            return [replace(h, ejecucion=None, simulada=True) for h in hechos]
        except Exception as error:
            fallido = min(len(hechos), len(pasos) - 1)  # todos pasaron y falló el commit: se anota el último
            nombre, datos = pasos[fallido]
            prefijo = f"Paso {fallido + 1} de {len(pasos)}; el lote se revirtió. "
            _anotar_fallo(nombre, usuario, datos, error, inicio, lote_id=marca, prefijo=prefijo)
            raise
    return hechos


def catalogo(usuario=None) -> list[registro.Accion]:
    """Las acciones del catálogo; con `usuario`, solo las que su rol permite y el alcance de la vía en curso deja."""
    todas = registro.todas()
    if usuario is None:
        return todas
    ctx = contexto.actual()
    return [a for a in todas if a.permite(usuario) and not alcance.motivo_de_negacion(a, ctx)]


def _correr(
    nombre: str,
    usuario,
    datos,
    *,
    simular: bool = False,
    clave_idempotencia: str = "",
    lote_id: str = "",
    anotar_fallo: bool = True,
    confirmacion: int | None = None,
) -> Hecho:
    inicio = time.monotonic()
    reserva = None
    try:
        definicion = registro.obtener(nombre)
        # Permiso y alcance antes que el esquema: quien no puede ejecutar la acción no aprende sus campos.
        if not definicion.permite(usuario):
            raise SinPermiso(f"Tu rol no permite {definicion.nombre}.")
        motivo = alcance.motivo_de_negacion(definicion, contexto.actual())
        if motivo:
            raise FueraDeAlcance(motivo)
        entrada = _validar(definicion, datos)
        terceros = _marcar_si_trae_terceros(definicion, usuario, entrada)
        if terceros:
            motivo = alcance.motivo_de_negacion(definicion, contexto.actual())
            if motivo:
                raise FueraDeAlcance(motivo)
        if simular and definicion.externa:
            raise NoSimulable(f"{definicion.nombre} tiene efectos fuera de la base: no se puede simular.")
        datos_json = _datos_json(definicion, entrada)
        if len(clave_idempotencia) > CLAVE_MAX:
            raise EntradaInvalida(f"La clave de idempotencia pasa de {CLAVE_MAX} caracteres.")
        if definicion.lee or simular:
            clave_idempotencia = ""  # leer ya es idempotente, y una simulación no deja nada que repetir
        if clave_idempotencia:
            previo = _previo(definicion, usuario, clave_idempotencia, datos_json)
            if previo is not None:
                if terceros is None:
                    # El registro ya no se ve y no se puede saber qué traía: lo guardado cuenta como de terceros.
                    contexto.contaminar()
                    motivo = alcance.motivo_de_negacion(definicion, contexto.actual())
                    if motivo:
                        raise FueraDeAlcance(motivo)
                return previo
        guardia = compuertas.Guardia(definicion, usuario, entrada, datos_json, contexto.actual(), confirmacion)
        guardia.tasa()
        if guardia.pide_confirmacion(simular, lote_id):
            # La persona que aprueba ve lo que la llamada cambiaría; una acción externa no se simula.
            simulada = None
            if not definicion.externa:
                simulada = _en_transaccion(
                    definicion, usuario, entrada, datos_json, inicio, True, "", lote_id, guardia=guardia
                )
            guardia.crear_confirmacion(simulada)
        if clave_idempotencia:
            reserva = _reservar(definicion, usuario, clave_idempotencia, datos_json, lote_id)
            if isinstance(reserva, Hecho):
                return reserva
        return _en_transaccion(
            definicion, usuario, entrada, datos_json, inicio, simular, clave_idempotencia, lote_id, reserva,
            guardia=guardia,
        )  # fmt: skip
    except Exception as error:
        if reserva is not None:
            _cerrar_reserva(reserva, error, inicio)
        elif anotar_fallo:
            _anotar_fallo(nombre, usuario, datos, error, inicio, lote_id=lote_id, clave_idempotencia=clave_idempotencia)
        raise


def _marcar_si_trae_terceros(definicion: registro.Accion, usuario, entrada) -> bool | None:
    """`contamina`: True si esta llamada de agente acaba de quedar contaminada por el registro, y el alcance hay que volver a
    revisarlo. Antes de la idempotencia, para que repetir con la clave no entregue lo guardado a quien el sub-alcance niega. Un
    id que no existe da None y se deja seguir: lo dice `_en_transaccion` después de la tasa, y aquí no se sondea gratis."""
    ctx = contexto.actual()
    if definicion.contamina is None or not ctx.es_agente or ctx.contaminado:
        return False
    try:
        objeto = _objeto(definicion, usuario, getattr(entrada, definicion.pk))
    except NoEncontrado:
        return None
    if not definicion.contamina(objeto):
        return False
    contexto.contaminar()
    return True


def _datos_json(definicion: registro.Accion, entrada) -> dict:
    if entrada is None:
        return {}
    return _compactar(secretos.enmascarar(definicion.entrada, entrada.model_dump(mode="json")))


def confirmacion_que_ampara(nombre: str, usuario, datos, *, via: str, token_id: str) -> int | None:
    """La confirmación ya aprobada que ampara esta llamada, comparada como la compara el ejecutor. Si la acción o los datos
    no son válidos no hay ninguna: el error lo da `ejecutar`, que es quien lo anota."""
    try:
        definicion = registro.obtener(nombre)
        entrada = _validar(definicion, datos)
    except ErrorDeAccion:
        return None
    return compuertas.aprobada_que_ampara(
        definicion, usuario, entrada, _datos_json(definicion, entrada), via=via, token_id=token_id
    )


def _validar(definicion: registro.Accion, datos):
    if definicion.entrada is None:
        if datos:
            raise EntradaInvalida(f"{definicion.nombre} no recibe datos.", errores=[{"campo": "", "mensaje": "sobra"}])
        return None
    try:
        return definicion.entrada.model_validate(datos or {})
    except ErrorDeEsquema as error:
        errores = [{"campo": ".".join(str(p) for p in e["loc"]), "mensaje": e["msg"]} for e in error.errors()]
        raise EntradaInvalida(f"Datos inválidos para {definicion.nombre}.", errores=errores) from None


def _previo(definicion, usuario, clave_idempotencia: str, datos_json: dict) -> Hecho | None:
    previo = Ejecucion.objects.filter(
        usuario=_usuario_o_none(usuario), accion=definicion.nombre, clave_idempotencia=clave_idempotencia,
        resultado=Resultado.OK,
    ).first()  # fmt: skip
    if previo is None:
        return None
    if previo.datos != datos_json:
        raise ClaveEnConflicto(f"La clave {clave_idempotencia!r} ya se usó con otros datos en {definicion.nombre}.")
    return Hecho(definicion.nombre, previo.salida, previo.pk, repetida=True)


def _reservar(definicion, usuario, clave_idempotencia: str, datos_json: dict, lote_id: str):
    """Toma la clave en una transacción propia, antes de correr la acción: la restricción única deja pasar a una sola
    llamada. Devuelve la Ejecucion `en_curso`, o el Hecho guardado si otra ya terminó. Una reserva que pasa de
    ACCIONES_RESERVA_MINUTOS (10) es de un proceso que murió: se cierra como error y se toma de nuevo."""
    ctx = contexto.actual()
    filtro = {
        "usuario": _usuario_o_none(usuario),
        "accion": definicion.nombre,
        "clave_idempotencia": clave_idempotencia,
    }
    for _ in range(2):
        try:
            with transaction.atomic(using=router.db_for_write(Ejecucion)):
                return Ejecucion.objects.create(
                    **filtro, version=definicion.version, via=ctx.via, token_id=ctx.token_id,
                    contaminado=ctx.contaminado, resultado=Resultado.EN_CURSO, datos=datos_json, lote=lote_id,
                )  # fmt: skip
        except IntegrityError:
            otra = Ejecucion.objects.filter(**filtro, resultado__in=[Resultado.OK, Resultado.EN_CURSO]).first()
            if otra is None:
                continue
            if otra.datos != datos_json:
                raise ClaveEnConflicto(
                    f"La clave {clave_idempotencia!r} ya se usó con otros datos en {definicion.nombre}."
                ) from None
            if otra.resultado == Resultado.OK:
                return Hecho(definicion.nombre, otra.salida, otra.pk, repetida=True)
            vencida = timezone.now() - timedelta(minutes=ajuste("ACCIONES_RESERVA_MINUTOS", 10))
            if otra.fecha >= vencida:
                break
            Ejecucion.objects.filter(pk=otra.pk, resultado=Resultado.EN_CURSO).update(
                resultado=Resultado.ERROR, motivo="La reserva venció: el proceso que la tomó no terminó."
            )
    raise EnCurso(
        f"Otra llamada a {definicion.nombre} con la clave {clave_idempotencia!r} sigue en curso; reintenta en unos "
        "segundos."
    )


def _cerrar_reserva(reserva: Ejecucion, error: Exception, inicio: float) -> None:
    """La acción falló y su transacción se revirtió: la reserva queda con el resultado real y suelta la clave."""
    resultado = error.resultado if isinstance(error, ErrorDeAccion) else Resultado.ERROR
    motivo = error.mensaje if isinstance(error, ErrorDeAccion) else f"{type(error).__name__}: {error}"
    Ejecucion.objects.filter(pk=reserva.pk).update(
        resultado=resultado, motivo=motivo[:4000], contaminado=contexto.actual().contaminado, duracion_ms=_ms(inicio)
    )


def _en_transaccion(
    definicion, usuario, entrada, datos_json, inicio, simular, clave_idempotencia, lote_id, reserva=None, *,
    guardia: compuertas.Guardia | None = None,
) -> Hecho:  # fmt: skip
    usando = router.db_for_write(definicion.modelo or Ejecucion)
    ctx = contexto.actual()
    try:
        with transaction.atomic(using=usando):
            extra = guardia.antes(usando, simular) if guardia is not None else {}
            if definicion.modelo is not None:
                objeto = _objeto(definicion, usuario, getattr(entrada, definicion.pk))
                _exigir_calculado(definicion, usuario, objeto, entrada)
                referencia = _referencia(objeto)  # antes de correr: una acción destructiva lo deja sin pk
                valor = definicion.funcion(usuario, objeto, entrada)
            else:
                _exigir_calculado(definicion, usuario, None, entrada)
                valor = definicion.funcion(usuario, entrada)
                referencia = _referencia(valor if isinstance(valor, models.Model) and valor.pk is not None else None)
            repetida = isinstance(valor, registro.Repetida)
            motivo = valor.motivo if repetida else ""
            if repetida:
                valor = valor.valor
            salida = a_json(valor)
            ctx = contexto.actual()  # otra vez: la acción pudo marcar el contexto con contaminar() al leer de terceros
            if simular:
                raise _Revertir(Hecho(definicion.nombre, salida, None, valor=valor, simulada=True, repetida=repetida))
            campos = dict(
                accion=definicion.nombre, version=definicion.version, usuario=_usuario_o_none(usuario), via=ctx.via,
                token_id=ctx.token_id, contaminado=ctx.contaminado, resultado=Resultado.OK, motivo=motivo,
                datos=datos_json, salida=None if definicion.lee else salida,  # 200 filas no se guardan por consulta
                clave_idempotencia=clave_idempotencia, lote=lote_id, duracion_ms=_ms(inicio), **referencia, **extra,
            )  # fmt: skip
            if reserva is not None:
                for campo, valor_campo in campos.items():
                    setattr(reserva, campo, valor_campo)
                reserva.save()  # dentro de la transacción: si se revierte, la reserva sigue en curso y la cierra _correr
                ejecucion = reserva
            else:
                ejecucion = Ejecucion.objects.using(usando).create(**campos)
            if guardia is not None:
                guardia.despues(ejecucion)
            if definicion.evento and not repetida:
                Evento.objects.using(usando).create(
                    nombre=definicion.evento, ejecucion=ejecucion, datos={"accion": definicion.nombre, "salida": salida},
                    contaminado=ctx.contaminado, **referencia,
                )  # fmt: skip
            return Hecho(definicion.nombre, salida, ejecucion.pk, valor=valor, repetida=repetida)
    except _Revertir as revertida:
        hecho = revertida.hecho
        ejecucion = _anotar(definicion.nombre, definicion.version, usuario, Resultado.SIMULADA, datos_json, inicio,
                            salida=hecho.salida, lote_id=lote_id)  # fmt: skip
        return replace(hecho, ejecucion=ejecucion.pk)
    except Http404:
        raise NoEncontrado(f"No se encontró lo que pide {definicion.nombre}.") from None
    except ValidationError as error:
        raise ReglaDeNegocio("; ".join(error.messages), errores=_errores_de(error), original=error) from error
    except definicion.errores as error:
        raise ReglaDeNegocio(str(error), original=error) from error
    except IntegrityError:
        # Dos llamadas con la misma clave a la vez: la segunda choca con la restricción y revierte su cambio.
        if clave_idempotencia:
            previo = _previo(definicion, usuario, clave_idempotencia, datos_json)
            if previo is not None:
                return previo
        raise


def _exigir_calculado(definicion, usuario, objeto, entrada) -> None:
    """El permiso calculado se revisa con el objeto ya visible: lo ajeno sigue dando «no encontrado» antes que esto."""
    if definicion.calculado and not permisos.puede(usuario, definicion.permiso_para(usuario, objeto, entrada)):
        raise SinPermiso(f"Tu rol no permite {definicion.nombre} sobre esto.")


def _errores_de(error: ValidationError) -> list[dict]:
    """Con un ValidationError por campo (`{"vence": [...]}`), cada mensaje conserva su campo; `__all__` queda vacío."""
    if hasattr(error, "error_dict"):
        return [
            {"campo": "" if campo == "__all__" else campo, "mensaje": m}
            for campo, mensajes in error.message_dict.items()
            for m in mensajes
        ]
    return [{"campo": "", "mensaje": m} for m in error.messages]


def _objeto(definicion, usuario, pk):
    try:
        return permisos.obtener(usuario, definicion.modelo, pk=pk)
    except Http404:
        nombre = definicion.modelo._meta.verbose_name
        raise NoEncontrado(f"No se encontró {nombre} {pk}.") from None
    except (ValueError, ValidationError):  # un pk que no es del tipo del campo
        raise NoEncontrado(f"No se encontró {definicion.modelo._meta.verbose_name} {pk}.") from None


def _anotar_fallo(nombre, usuario, datos, error, inicio, *, lote_id="", clave_idempotencia="", prefijo="") -> None:
    resultado = error.resultado if isinstance(error, ErrorDeAccion) else Resultado.ERROR
    motivo = error.mensaje if isinstance(error, ErrorDeAccion) else f"{type(error).__name__}: {error}"
    try:
        definicion = registro.obtener(nombre)
    except ErrorDeAccion:
        version = 1
    else:
        version = definicion.version
        # Lo negado o fallido llega crudo, a veces sin validar: los secretos se tapan por nombre según el esquema.
        datos = secretos.enmascarar(definicion.entrada, datos)
    _anotar(nombre, version, usuario, resultado, datos, inicio, motivo=prefijo + motivo, lote_id=lote_id,
            clave_idempotencia=clave_idempotencia)  # fmt: skip


def _anotar(nombre, version, usuario, resultado, datos, inicio, *, motivo="", salida=None, lote_id="",
            clave_idempotencia="") -> Ejecucion:  # fmt: skip
    """Fuera de la transacción de la acción, que ya se revirtió.

    shortcut: si quien llama ya está dentro de un transaction.atomic propio (ATOMIC_REQUESTS) y lo revierte, este
    registro se va con él. Mejorarlo con una conexión aparte si algún CRM activa ATOMIC_REQUESTS.
    """
    ctx = contexto.actual()
    return Ejecucion.objects.create(
        accion=str(nombre)[:80], version=version, usuario=_usuario_o_none(usuario), via=ctx.via, token_id=ctx.token_id,
        contaminado=ctx.contaminado, resultado=resultado, motivo=motivo[:4000], datos=_datos_para_bitacora(datos),
        salida=salida, clave_idempotencia=clave_idempotencia[:100], lote=lote_id, duracion_ms=_ms(inicio),
    )  # fmt: skip


def _datos_para_bitacora(datos) -> dict:
    if datos is None:
        return {}
    valor = _compactar(a_json(datos))
    return valor if isinstance(valor, dict) else {"valor": valor}


TEXTO_LARGO = 2000
CLAVE_MAX = 100  # Ejecucion.clave_idempotencia


def _compactar(valor):
    """Un texto largo (un XML, un PDF en base64) queda como su huella: la bitácora no guarda megas por renglón, y la
    misma clave de idempotencia con otro archivo sigue dando conflicto porque la huella cambia."""
    if isinstance(valor, str) and len(valor) > TEXTO_LARGO:
        return f"sha256:{hashlib.sha256(valor.encode()).hexdigest()} ({len(valor)} caracteres)"
    if isinstance(valor, dict):
        return {k: _compactar(v) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_compactar(v) for v in valor]
    return valor


def _referencia(objeto) -> dict:
    if objeto is None:
        return {}
    return {"content_type": ContentType.objects.get_for_model(objeto), "object_id": clave(objeto)}


def _usuario_o_none(usuario):
    return usuario if usuario is not None and getattr(usuario, "is_authenticated", False) else None


def _ms(inicio: float) -> int:
    return int((time.monotonic() - inicio) * 1000)
