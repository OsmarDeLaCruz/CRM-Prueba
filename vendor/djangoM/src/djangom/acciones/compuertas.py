"""Compuertas del ejecutor para vías de agente (fase 2): límite de tasa, confirmación humana y topes.

Solo existen si el alcance global o uno propio trae `confirmar` o `topes` (ver `alcance`); sin esas llaves no hay
límites. El ejecutor las pide en este orden:

1. `tasa()`, antes de todo lo que escribe: el tope `por_minuto` cuenta llamadas en la caché de Django.
2. `pide_confirmacion()`: si la acción exige confirmación y no llega una `confirmacion` aprobada, el ejecutor simula
   la llamada (si se puede) y `crear_confirmacion()` deja la Confirmacion y lanza RequiereConfirmacion con su id.
3. `antes()`, ya dentro de la transacción de la acción: gasta la confirmación con un update condicionado (de dos
   llamadas a la vez, gana una) y revisa los topes de monto y de operaciones con el renglón del usuario bloqueado, para
   que dos llamadas simultáneas no pasen juntas un tope por día. Si la acción falla, todo se revierte y la
   confirmación sigue aprobada.

Quién cuenta para un tope: el del alcance global, el usuario en todas las vías de agente; el de un alcance propio, el
token (`token_id` del contexto). El día es el día local de TIME_ZONE.
"""

import hashlib
import hmac
import time as reloj
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from fnmatch import fnmatchcase

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import router, transaction
from django.db.models import Count, Sum
from django.db.models.functions import Abs
from django.utils import timezone

from djangom.conf import ajuste
from djangom.contexto import Contexto

from . import alcance, registro, secretos
from .errores import (
    ConfirmacionInvalida,
    EntradaInvalida,
    LimiteDeTasa,
    NoEncontrado,
    RequiereConfirmacion,
    TopeExcedido,
)
from .models import Confirmacion, Ejecucion, EstadoConfirmacion, Resultado, Token
from .registro import Efecto


def _monto(definicion: registro.Accion, entrada) -> Decimal | None:
    if definicion.monto is None or entrada is None:
        return None
    valor = definicion.monto(entrada)
    if valor is None:
        return None
    try:
        monto = Decimal(str(valor))
        if not monto.is_finite():
            # NaN o Infinity (el JSON de Python los acepta): quantize truena, y un NaN guardado envenena el Sum del día.
            raise InvalidOperation
        return monto.quantize(Decimal("0.01"))
    except InvalidOperation:
        raise EntradaInvalida(f"{definicion.nombre}: el monto declarado no es un número ({valor!r}).") from None


def coincide(confirmacion: Confirmacion, nombre: str, datos_json: dict, huella: str) -> bool:
    """La confirmación es de esta acción con estos datos y secretos, exactos: se aprueba lo que se pidió."""
    mismos_secretos = hmac.compare_digest(confirmacion.huella_secretos, huella)
    return confirmacion.accion == nombre and confirmacion.datos == datos_json and mismos_secretos


def aprobada_que_ampara(definicion, usuario, entrada, datos_json: dict, *, via: str, token_id: str) -> int | None:
    """La aprobada más reciente que `pide_confirmacion` aceptaría para esta llamada, o None. Para quien reintenta solo: una
    caducada o de otros datos no se elige, porque el ejecutor la rechazaría en cada intento en vez de pedir otra."""
    huella = secretos.huella(definicion.entrada, entrada)
    aprobadas = Confirmacion.objects.filter(
        accion=definicion.nombre, usuario=usuario, via=via, token_ref=token_id, estado=EstadoConfirmacion.APROBADA,
        caduca_en__gt=timezone.now(),
    ).order_by("-pk")  # fmt: skip
    return next((c.pk for c in aprobadas if coincide(c, definicion.nombre, datos_json, huella)), None)


class Guardia:
    def __init__(self, definicion, usuario, entrada, datos_json: dict, ctx: Contexto, confirmacion: int | None = None):
        self.definicion = definicion
        self.usuario = usuario
        self.datos_json = datos_json
        self.ctx = ctx
        self.confirmacion_id = confirmacion
        self.topes = alcance.topes_de(definicion, ctx)
        self.exige = alcance.exige_confirmacion(definicion, ctx)
        self.monto = _monto(definicion, entrada)
        self.huella = secretos.huella(definicion.entrada, entrada) if self.exige else ""
        self.aprobada: Confirmacion | None = None

    def tasa(self) -> None:
        minuto = int(reloj.time() // 60)
        for i, (origen, patron, tope) in enumerate(self.topes):
            if "por_minuto" not in tope:
                continue
            huella = hashlib.sha256(patron.encode()).hexdigest()[:16]
            llave = f"djangom_acciones_tasa:{i}:{self._sujeto(origen)}:{huella}:{minuto}"
            cache.add(llave, 0, timeout=90)
            try:
                cuenta = cache.incr(llave)
            except ValueError:  # la llave venció entre add e incr
                cache.set(llave, 1, timeout=90)
                cuenta = 1
            if cuenta > tope["por_minuto"]:
                raise LimiteDeTasa(
                    f"{self.definicion.nombre}: pasa el tope de {tope['por_minuto']} llamadas por minuto de "
                    f"{patron!r}{self._de(origen)}; reintenta en un minuto."
                )

    def _sujeto(self, origen: str) -> str:
        if origen == "propio" and self.ctx.token_id:
            return f"t{self.ctx.token_id}"
        return f"u{getattr(self.usuario, 'pk', '')}"

    def _de(self, origen: str) -> str:
        return " de este token" if origen == "propio" else ""

    def pide_confirmacion(self, simular: bool, lote_id: str) -> bool:
        """True si hay que crear la Confirmacion. Una simulación no la pide: no cambia nada."""
        if not self.exige or simular:
            return False
        if lote_id:
            raise RequiereConfirmacion(
                f"{self.definicion.nombre} necesita confirmación de una persona: no va dentro de un lote, ejecútala "
                "sola."
            )
        if self.confirmacion_id is None:
            return True
        confirmacion = Confirmacion.objects.filter(
            pk=self.confirmacion_id, usuario=self.usuario, via=self.ctx.via, token_ref=self.ctx.token_id
        ).first()
        if confirmacion is None:
            raise NoEncontrado(f"No se encontró la confirmación {self.confirmacion_id}.")
        if not coincide(confirmacion, self.definicion.nombre, self.datos_json, self.huella):
            raise ConfirmacionInvalida(
                f"La confirmación {confirmacion.pk} es de otra acción o de otros datos: se aprueba lo que se pidió, "
                "exacto."
            )
        if confirmacion.estado == EstadoConfirmacion.RECHAZADA:
            motivo = f": {confirmacion.motivo}" if confirmacion.motivo else "."
            raise ConfirmacionInvalida(f"La confirmación {confirmacion.pk} fue rechazada{motivo}")
        if confirmacion.estado == EstadoConfirmacion.USADA:
            raise ConfirmacionInvalida(f"La confirmación {confirmacion.pk} ya se usó: ampara una sola ejecución.")
        if confirmacion.caduca_en <= timezone.now():
            raise ConfirmacionInvalida(f"La confirmación {confirmacion.pk} caducó: pide otra.")
        if confirmacion.estado == EstadoConfirmacion.PENDIENTE:
            raise RequiereConfirmacion(
                f"La confirmación {confirmacion.pk} sigue pendiente: una persona tiene que aprobarla en el CRM.",
                confirmacion=confirmacion.pk,
            )
        self.aprobada = confirmacion
        return False

    def crear_confirmacion(self, simulada) -> None:
        """Deja la Confirmacion (con lo que devolvió la simulación, si hubo) y lanza RequiereConfirmacion."""
        minutos = int(ajuste("ACCIONES_CONFIRMACION_MINUTOS", 60))
        # El token_id de un Token es su pk; el de otra credencial (una concesión OAuth) queda solo en token_ref.
        token_pk = int(self.ctx.token_id) if self.ctx.token_id.isdigit() else None
        if token_pk is not None and not Token.objects.filter(pk=token_pk).exists():
            token_pk = None
        with transaction.atomic(using=router.db_for_write(Confirmacion)):
            confirmacion = Confirmacion.objects.create(
                accion=self.definicion.nombre, version=self.definicion.version, datos=self.datos_json,
                huella_secretos=self.huella, usuario=self.usuario, via=self.ctx.via, token_id=token_pk, token_ref=self.ctx.token_id,
                contaminado=self.ctx.contaminado, resumen=None if simulada is None else simulada.salida,
                simulada=simulada is not None, caduca_en=timezone.now() + timedelta(minutes=minutos),
            )  # fmt: skip
        raise RequiereConfirmacion(
            f"{self.definicion.nombre} necesita que una persona la apruebe en el CRM (confirmación {confirmacion.pk}). "
            f"Cuando esté aprobada, repite la misma llamada con confirmacion={confirmacion.pk}.",
            confirmacion=confirmacion.pk,
        )

    def antes(self, usando: str, simular: bool) -> dict:
        """Dentro de la transacción de la acción. Devuelve los campos extra de la Ejecucion."""
        if self.aprobada is not None and not simular:
            gastada = (
                Confirmacion.objects.using(usando)
                .filter(pk=self.aprobada.pk, estado=EstadoConfirmacion.APROBADA, caduca_en__gt=timezone.now())
                .update(estado=EstadoConfirmacion.USADA)
            )
            if not gastada:
                raise ConfirmacionInvalida(f"La confirmación {self.aprobada.pk} ya se usó o caducó.")
        if self.topes:
            self._revisar_topes(usando)
        return {"monto": self.monto}

    def despues(self, ejecucion: Ejecucion) -> None:
        if self.aprobada is not None:
            Confirmacion.objects.using(ejecucion._state.db).filter(pk=self.aprobada.pk).update(ejecucion=ejecucion)

    def _revisar_topes(self, usando: str) -> None:
        nombre = self.definicion.nombre
        de_dinero = self.definicion.efecto == Efecto.DINERO
        bloqueado = False
        for origen, patron, tope in self.topes:
            montos = de_dinero and any(llave in tope for llave in alcance.TOPES_MONTO)
            if montos and self.monto is None:
                raise TopeExcedido(f"{nombre} no declara su monto: el tope de {patron!r} no se puede revisar.")
            limite = alcance.monto_de(tope.get("monto_operacion"))
            if de_dinero and limite is not None and abs(self.monto) > limite:
                raise TopeExcedido(
                    f"{nombre}: {abs(self.monto)} pasa el tope por operación de {limite} de {patron!r}"
                    f"{self._de(origen)}."
                )
            por_dia = alcance.monto_de(tope.get("monto_dia")) if de_dinero else None
            if por_dia is None and "operaciones_dia" not in tope:
                continue
            if not bloqueado:
                # Serializa las llamadas del mismo usuario: sin esto, dos a la vez leen el mismo uso y pasan juntas.
                modelo = get_user_model()
                list(modelo.objects.using(usando).select_for_update().filter(pk=self.usuario.pk).values_list("pk"))
                bloqueado = True
            uso = self._uso_del_dia(usando, origen, patron)
            if "operaciones_dia" in tope and uso["n"] + 1 > tope["operaciones_dia"]:
                raise TopeExcedido(
                    f"{nombre}: ya van {uso['n']} operaciones hoy de {patron!r}{self._de(origen)}; el tope es "
                    f"{tope['operaciones_dia']} por día."
                )
            if por_dia is not None and (uso["total"] or 0) + abs(self.monto) > por_dia:
                raise TopeExcedido(
                    f"{nombre}: con {abs(self.monto)} el día llegaría a {(uso['total'] or 0) + abs(self.monto)}, más que "
                    f"el tope de {por_dia} por día de {patron!r}{self._de(origen)}."
                )

    def _uso_del_dia(self, usando: str, origen: str, patron: str) -> dict:
        inicio = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
        nombres = [a.nombre for a in registro.todas() if fnmatchcase(a.nombre, patron)]
        qs = Ejecucion.objects.using(usando).filter(accion__in=nombres, resultado=Resultado.OK, fecha__gte=inicio)
        if origen == "propio" and self.ctx.token_id:
            qs = qs.filter(token_id=self.ctx.token_id)
        else:
            qs = qs.filter(usuario=self.usuario).exclude(via="web")
        return qs.aggregate(n=Count("pk"), total=Sum(Abs("monto")))
