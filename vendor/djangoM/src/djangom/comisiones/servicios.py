"""Escrituras de comisiones: cada una en su transacción y con su registro en la bitácora. Una regla de negocio rota es
ValidationError. Las vistas y los agentes llegan por `acciones.py`, que publica los eventos.

Candado: `_periodo_abierto` bloquea la fila del mes. Calcular, ajustar y cerrar el mismo mes se forman, y un cierre no
se cuela a media corrida.
"""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from djangom.auditoria import Evento, nuevo_registro, registrar
from djangom.auditoria.models import Registro
from djangom.fechas import fin_de_mes
from djangom.organizacion.activa import para_alta
from djangom.pagos import servicios as pagos

from . import calculo, consultas, fuentes
from .models import CERO, Comision, EstadoPeriodo, PeriodoComision, ReglaComision, TipoComision

LOTE = 500
PENDIENTES_MAX = 50
TOPE_MONTO = Decimal("1000000000000")
SIN_BASE = "Su base ya no está en la fuente."
SE_REVIRTIO = "Se revirtió su base."
SIN_REGLA = "Su base ya no tiene regla vigente o comisionista."
CAMBIO = "Cambió su base o su regla."
COMPARADOS = ("periodo", "fecha", "comisionista_id", "categoria", "base", "porcentaje", "regla_id", "monto")


def _mes(fecha: date) -> date:
    return fecha.replace(day=1)


def _texto_mes(mes: date) -> str:
    return f"{mes:%Y-%m}"


def _periodo_abierto(mes: date, organizacion) -> PeriodoComision:
    """La fila del mes bloqueada, o ValidationError si está cerrado."""
    fila, _ = PeriodoComision.objects.get_or_create(mes=mes, organizacion=organizacion)
    fila = PeriodoComision.objects.select_for_update().get(pk=fila.pk)
    if consultas.cierre_de(mes, organizacion) is not None:
        raise ValidationError(f"El periodo {_texto_mes(mes)} está cerrado: no cambia.")
    return fila


def _no_futuro(mes: date) -> None:
    if mes > _mes(timezone.localdate()):
        raise ValidationError({"mes": "Ese mes todavía no empieza."})


def _motivo(motivo: str) -> str:
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo."})
    return motivo


def _reversa(original: Comision, motivo: str, fecha: date, mes: date, usuario) -> Comision:
    return Comision(
        tipo=TipoComision.REVERSA, periodo=mes, fecha=fecha, comisionista_id=original.comisionista_id,
        organizacion_id=original.organizacion_id, fuente=original.fuente, clave=original.clave,
        categoria=original.categoria, referencia=original.referencia, base=-original.base,
        porcentaje=original.porcentaje, regla_id=original.regla_id, monto=-original.monto, motivo=motivo,
        revierte=original, creado_por=usuario,
    )  # fmt: skip


def _valores(base: fuentes.Base, regla: ReglaComision, mes: date, fijo_revertido: Decimal = CERO) -> dict:
    # El monto sale de la base que se guarda: quien revise la fila debe poder rehacer la cuenta con lo que ve.
    redondeada = calculo.centavos(base.monto)
    return {
        "periodo": mes, "fecha": base.fecha, "comisionista_id": base.comisionista_id, "categoria": base.categoria,
        "base": redondeada, "porcentaje": regla.porcentaje, "regla_id": regla.pk,
        "monto": calculo.monto_de(
            redondeada, regla.modo, regla.porcentaje, regla.monto, fijo_revertido=fijo_revertido
        ),
    }  # fmt: skip


def _igual(fila: Comision, valores: dict) -> bool:
    return all(getattr(fila, c) == valores[c] for c in COMPARADOS)


def _elegir(base: fuentes.Base, reglas: calculo.Reglas, fuente: fuentes.Fuente, conteo: Counter, pendientes: list):
    if base.comisionista_id is None:
        conteo["sin_comisionista"] += 1
        return None
    regla = reglas.para(base.comisionista_id, fuente.nombre, base.categoria, base.fecha)
    if regla is None:
        conteo["sin_regla"] += 1
        if len(pendientes) < PENDIENTES_MAX:
            pendientes.append(base.clave)
    return regla


def _bases_de(fuente: fuentes.Fuente, desde: date, hasta: date, organizacion) -> dict[str, fuentes.Base]:
    bases = {}
    for base in fuente.bases(desde, hasta, organizacion):
        if base.clave in bases:
            raise ValueError(f"La fuente {fuente.nombre} repitió la clave {base.clave}.")
        bases[base.clave] = base
    return bases


def _calcular_fuente(fuente, mes, organizacion, reglas, usuario, conteo, pendientes) -> tuple[list, list]:
    """(reversas, filas nuevas) de una fuente, sin guardar. Entra toda fila vigente de meses hasta este, porque una base
    de un mes ya cerrado también se puede revertir. Una base cuya fila vigente es de un mes posterior no se toca desde aquí:
    la corrige el recálculo de ese mes si sigue abierto, y entonces pasa a este; si cerró, se queda donde se pagó.

    shortcut: lee en memoria las vigentes de la fuente; basta para decenas de miles de filas. Mejorarlo acotando por fecha
    si un CRM lo rebasa."""
    hasta = fin_de_mes(mes)
    bases = _bases_de(fuente, mes, hasta, organizacion)
    filas = Comision.objects.filter(
        Q(periodo__lte=mes) | Q(clave__in=list(bases)), organizacion=organizacion, fuente=fuente.nombre,
        tipo=TipoComision.CALCULADA, reverso__isnull=True,
    )  # fmt: skip
    vigentes, posteriores = {}, set()
    for c in filas:
        if c.periodo > mes:
            posteriores.add(c.clave)
        else:
            vigentes[c.clave] = c
    fuera = [clave for clave in vigentes if clave not in bases]
    revertidas = fuente.revertidas(fuera) if fuera else {}
    reversas, nuevas = [], []
    for clave in fuera:
        fila = vigentes[clave]
        if clave in revertidas:
            reversas.append(_reversa(fila, SE_REVIRTIO, revertidas[clave], mes, usuario))
        elif fila.periodo == mes:
            reversas.append(_reversa(fila, SIN_BASE, hasta, mes, usuario))
    for clave, base in bases.items():
        if clave in posteriores:
            conteo["en_mes_posterior"] += 1
            continue
        fila = vigentes.get(clave)
        regla = _elegir(base, reglas, fuente, conteo, pendientes)
        if regla is None:
            if fila is not None:
                reversas.append(_reversa(fila, SIN_REGLA, hasta, mes, usuario))
            continue
        fijo = reglas.fijo_revertido(base.comisionista_id, fuente.nombre, base.categoria, base.fechas_revertidas)
        valores = _valores(base, regla, mes, fijo)
        if fila is not None and _igual(fila, valores):
            conteo["sin_cambios"] += 1
            continue
        if fila is not None:
            reversas.append(_reversa(fila, CAMBIO, hasta, mes, usuario))
        nuevas.append(Comision(
            tipo=TipoComision.CALCULADA, organizacion=organizacion, fuente=fuente.nombre, clave=clave,
            referencia=base.referencia[:200], creado_por=usuario, **valores,
        ))  # fmt: skip
    return reversas, nuevas


def _sin_organizacion(elegidas, mes: date, organizacion) -> list[dict]:
    """Lo que no entró al cálculo porque su base no tiene organización: una fila por fuente que tenga. `monto` es el de
    la base, sin impuestos y en moneda base, y sale de la misma consulta que usa el cálculo para que no difieran. Sin
    organización que calcular no hay nada omitido: esas bases son las que se están calculando."""
    if organizacion is None:
        return []
    filas = []
    for elegida in elegidas:
        montos = [base.monto for base in elegida.bases(mes, fin_de_mes(mes), None)]
        if montos:
            filas.append({"fuente": elegida.nombre, "etiqueta": elegida.etiqueta, "cuantos": len(montos),
                          "monto": calculo.centavos(sum(montos, CERO))})  # fmt: skip
    return filas


def calcular(mes: date, usuario=None, *, fuente: str = "") -> dict:
    """Calcula el mes abierto de la organización activa, con todas las fuentes o con una. Idempotente: otra corrida sin
    cambios no escribe nada. `sin_organizacion` solo viene si hubo bases omitidas por no tener organización."""
    mes = _mes(mes)
    _no_futuro(mes)
    if fuente and fuentes.obtener(fuente) is None:
        raise ValidationError({"fuente": "Esa fuente no está registrada."})
    elegidas = [fuentes.obtener(fuente)] if fuente else fuentes.todas()
    organizacion = para_alta(usuario)
    conteo, pendientes = Counter(), []
    with transaction.atomic():
        _periodo_abierto(mes, organizacion)
        reglas = calculo.Reglas(organizacion)
        reversas, nuevas = [], []
        for elegida in elegidas:
            r, n = _calcular_fuente(elegida, mes, organizacion, reglas, usuario, conteo, pendientes)
            reversas += r
            nuevas += n
        Comision.objects.bulk_create(reversas + nuevas, batch_size=LOTE)
        registros = []
        for fila in reversas:
            registros.append(nuevo_registro(fila.revierte, usuario, Evento.NOTA, nota=f"Revertida: {fila.motivo}"))
            registros.append(nuevo_registro(fila, usuario, Evento.CREADO, {"monto": [None, str(fila.monto)]}, fila.motivo))
        registros += [nuevo_registro(c, usuario, Evento.CREADO, {"monto": [None, str(c.monto)]}) for c in nuevas]
        Registro.objects.bulk_create(registros, batch_size=LOTE)
    resultado = {
        "mes": _texto_mes(mes), "creadas": len(nuevas), "reversas": len(reversas), "sin_cambios": conteo["sin_cambios"],
        "sin_regla": conteo["sin_regla"], "sin_comisionista": conteo["sin_comisionista"], "pendientes": pendientes,
        "en_mes_posterior": conteo["en_mes_posterior"],
    }  # fmt: skip
    if sin_organizacion := _sin_organizacion(elegidas, mes, organizacion):
        resultado["sin_organizacion"] = sin_organizacion
    return resultado


def cerrar_periodo(mes: date, usuario=None) -> PeriodoComision:
    """Cierra un mes ya terminado de la organización activa: ni el cálculo ni los ajustes lo vuelven a tocar."""
    mes = _mes(mes)
    if mes >= _mes(timezone.localdate()):
        raise ValidationError({"mes": "Solo se cierra un mes que ya terminó."})
    organizacion = para_alta(usuario)
    with transaction.atomic():
        fila = _periodo_abierto(mes, organizacion)
        filas = Comision.objects.filter(periodo=mes, organizacion=organizacion).order_by()
        fila.comisiones = filas.count()
        fila.total = filas.aggregate(t=Sum("monto"))["t"] or CERO
        fila.estado, fila.cerrado_el, fila.cerrado_por = EstadoPeriodo.CERRADO, timezone.now(), usuario
        fila.save()
        registrar(fila, usuario, Evento.ESTADO, {"estado": [EstadoPeriodo.ABIERTO, EstadoPeriodo.CERRADO]},
                  f"{fila.comisiones} filas, neto {fila.total}.", estado="estado")  # fmt: skip
    return fila


def reabrir_periodo(mes: date, motivo: str, usuario=None) -> PeriodoComision:
    """Reabre un mes con motivo. Sus filas no cambian: lo que corrija un recálculo entra como filas nuevas."""
    mes = _mes(mes)
    motivo = _motivo(motivo)
    organizacion = para_alta(usuario)
    with transaction.atomic():
        fila = consultas.cierre_de(mes, organizacion)
        if fila is None:
            raise ValidationError(f"El periodo {_texto_mes(mes)} no está cerrado.")
        fila = PeriodoComision.objects.select_for_update().get(pk=fila.pk)
        fila.estado, fila.cerrado_el, fila.cerrado_por = EstadoPeriodo.ABIERTO, None, None
        fila.save()
        registrar(fila, usuario, Evento.ESTADO, {"estado": [EstadoPeriodo.CERRADO, EstadoPeriodo.ABIERTO]}, motivo,
                  estado="estado")  # fmt: skip
    return fila


def ajustar(comisionista, mes: date, monto: Decimal, motivo: str, usuario=None, *, referencia: str = "") -> Comision:
    """Suma o resta a mano en un mes abierto. Sin regla ni base: el motivo es lo que la explica."""
    mes = _mes(mes)
    _no_futuro(mes)
    motivo = _motivo(motivo)
    if not monto.is_finite() or monto == 0 or abs(monto) >= TOPE_MONTO:
        raise ValidationError({"monto": "Escribe un monto distinto de cero."})
    organizacion = para_alta(usuario)
    with transaction.atomic():
        _periodo_abierto(mes, organizacion)
        fila = Comision.objects.create(
            tipo=TipoComision.AJUSTE, periodo=mes, fecha=timezone.localdate(), comisionista=comisionista,
            organizacion=organizacion, referencia=referencia.strip()[:200], monto=calculo.centavos(monto), motivo=motivo,
            creado_por=usuario,
        )  # fmt: skip
        registrar(fila, usuario, Evento.CREADO, {"monto": [None, str(fila.monto)]}, motivo)
    return fila


def revertir_ajuste(ajuste: Comision, motivo: str, usuario=None) -> Comision:
    """El ajuste no se edita: la reversa va en su mismo mes si sigue abierto; si no, en el mes en curso."""
    motivo = _motivo(motivo)
    with transaction.atomic():
        ajuste = Comision.objects.select_for_update().get(pk=ajuste.pk)
        if ajuste.tipo != TipoComision.AJUSTE:
            raise ValidationError("Solo un ajuste se revierte a mano: lo calculado se corrige al recalcular.")
        if ajuste.revertida:
            raise ValidationError("Ese ajuste ya estaba revertido.")
        mes = ajuste.periodo
        if consultas.cierre_de(mes, ajuste.organizacion) is not None:
            mes = _mes(timezone.localdate())
        _periodo_abierto(mes, ajuste.organizacion)
        fila = _reversa(ajuste, motivo, timezone.localdate(), mes, usuario)
        fila.save()
        registrar(ajuste, usuario, Evento.NOTA, nota=f"Revertido: {motivo}")
        registrar(fila, usuario, Evento.CREADO, {"monto": [None, str(fila.monto)]}, motivo)
    return fila


def _bloquear_meses(ids) -> None:
    """Las filas de los meses de esas comisiones, con el candado de cerrar y reabrir. Antes que las comisiones y en orden:
    calcular toma el mes y luego escribe reversas que apuntan a ellas, y al revés se interbloquearía."""
    llaves = set(Comision.objects.filter(pk__in=ids).order_by().values_list("periodo", "organizacion_id"))
    if not llaves:
        return
    filtro = Q()
    for mes, organizacion in llaves:
        filtro |= Q(mes=mes, organizacion=organizacion) | Q(mes=mes, organizacion__isnull=True)
    list(PeriodoComision.objects.select_for_update().filter(filtro).order_by("mes", "pk"))


def _con_parejas(ids) -> list[int]:
    """`ids` más la comisión que cada una revierte y la que la revierte."""
    filas = Comision.objects.filter(Q(pk__in=ids) | Q(revierte__in=ids)).order_by().values_list("pk", "revierte_id")
    return sorted({pk for fila in filas for pk in fila if pk is not None})


def _bloquear(ids) -> list[Comision]:
    """Las filas `ids`, ya con el candado de ellas y de sus parejas: pagar una reversa pide su original pagada y revertir el
    pago de la original pide su reversa sin pagar. Sin candado cada uno lee a la otra sin ver lo que el otro no confirma."""
    candados = Comision.objects.select_for_update().filter(pk__in=_con_parejas(ids)).order_by("pk")
    list(candados.values_list("pk", flat=True))
    # Otra consulta: la pareja se lee ya con su candado, porque `of=("self",)` no vuelve a leer lo que trae select_related.
    return list(
        Comision.objects.select_for_update(of=("self",))
        .select_related("revierte", "reverso")
        .filter(pk__in=ids)
        .order_by("pk")
    )


def _exigir_pagable(fila: Comision, cerrados: dict) -> None:
    llave = (fila.periodo, fila.organizacion_id)
    if llave not in cerrados:
        cerrados[llave] = consultas.cierre_de(fila.periodo, fila.organizacion_id) is not None
    if not cerrados[llave]:
        raise ValidationError(f"El periodo {_texto_mes(fila.periodo)} sigue abierto: ciérralo antes de marcar pagada.")
    if fila.revertida and not fila.pagada:
        raise ValidationError(f"{fila} ya se revirtió: se anula con su reversa, no se paga.")
    if fila.revierte is not None and not fila.revierte.pagada:
        raise ValidationError(f"{fila} revierte una fila sin pagar: se anulan entre sí, no se paga.")


def _pagar_neto(filas: list[Comision], referencia: str, fecha: date, usuario, forma_pago: str):
    """La fila de djangom.pagos por el neto de las filas de una persona y una organización. Un neto en cero no mueve dinero:
    las filas se compensan y quedan pagadas sin fila."""
    neto = sum((f.monto for f in filas), CERO)
    if not neto:
        return None
    meses = sorted({_texto_mes(f.periodo) for f in filas})
    return pagos.registrar_pago_a_persona(
        filas[0].comisionista, neto, origenes=filas, documento_texto=f"Comisiones {', '.join(meses)}",
        forma_pago=forma_pago, fecha=fecha, referencia=referencia, notas=f"{len(filas)} filas de comisión.", usuario=usuario,
    )[0]  # fmt: skip


def marcar_pagadas(ids, referencia: str, usuario=None, *, fecha: date | None = None, forma_pago: str = "") -> dict:
    """Paga filas de meses cerrados: por cada persona y organización, una fila de djangom.pagos por su neto, en esta
    transacción y ligada a cada fila. Las ya pagadas con esta misma referencia se saltan, así un reenvío no cambia nada; con
    otra referencia es un doble pago y se rechaza. El candado de las filas forma a dos pagos simultáneos: el segundo las lee
    pagadas. Todo en pesos: `Comision` no lleva moneda porque sus bases ya vienen en moneda base."""
    referencia = (referencia or "").strip()
    if not referencia:
        raise ValidationError({"referencia": "Escribe la referencia del pago."})
    if len(referencia) > 100:  # lo que cabe en la referencia de Pago
        raise ValidationError({"referencia": "La referencia pasa de 100 caracteres."})
    fecha = fecha or timezone.localdate()
    if fecha > timezone.localdate():
        raise ValidationError({"fecha": "La fecha de pago no puede ser futura."})
    with transaction.atomic(using=router.db_for_write(Comision)):
        _bloquear_meses(_con_parejas(ids))
        bloqueadas = _bloquear(ids)
        for fila in bloqueadas:
            if fila.pagada and fila.referencia_pago != referencia:
                raise ValidationError(f"{fila} ya se pagó con la referencia {fila.referencia_pago}: no se paga dos veces.")
        filas = [f for f in bloqueadas if not f.pagada]
        cerrados, grupos = {}, defaultdict(list)
        for fila in filas:
            _exigir_pagable(fila, cerrados)
            grupos[(fila.comisionista_id, fila.organizacion_id or 0)].append(fila)
        if any(sum((f.monto for f in g), CERO) < 0 for g in grupos.values()):
            raise ValidationError("El neto de una persona sale negativo: se descuenta de su siguiente pago.")
        recibos = []
        # En orden, como el candado de cada persona que toma pagos: dos pagos cruzados no se traban.
        for llave in sorted(grupos):
            pago = _pagar_neto(grupos[llave], referencia, fecha, usuario, forma_pago)
            if pago is not None:
                recibos.append(pago.folio)
            for fila in grupos[llave]:
                fila.pagada_el, fila.pagada_por, fila.referencia_pago, fila.pago = fecha, usuario, referencia, pago
                fila.save(update_fields=["pagada_el", "pagada_por", "referencia_pago", "pago"])
                registrar(fila, usuario, Evento.CAMPO,
                          {"pagada_el": [None, str(fecha)], "referencia_pago": ["", referencia]})  # fmt: skip
    return {"marcadas": len(filas), "total": sum((f.monto for f in filas), CERO), "recibos": recibos}


def revertir_pago(comision: Comision, motivo: str, usuario=None) -> dict:
    """Revierte el pago de esta comisión. Sale entero: las demás filas de ese pago también vuelven a sin pagar, por
    `al_revertir_pagos`. Lo que no tiene fila en pagos se corrige con `desmarcar_pagadas`."""
    motivo = _motivo(motivo)
    if comision.pago_id is None:
        raise ValidationError("Esta comisión no tiene fila en pagos: no hay dinero que revertir.")
    pago = comision.pago
    n = pago.comisiones.count()
    reverso = pagos.revertir(pago, motivo, usuario)
    return {"revertidas": n, "folio": reverso[0].folio}


def al_revertir_pagos(sender, filas, motivo, usuario, **kwargs) -> None:
    """Receptor de pagos.senales.por_revertir: revertir un pago de comisiones, venga de donde venga, deja sus filas sin
    pagar. Se rechaza si la reversa de una ya salió en otro pago: se descontó ahí y hay que revertir ese primero."""
    ids = list(Comision.objects.filter(pago__in=filas).order_by("pk").values_list("pk", flat=True))
    if not ids:
        return
    for fila in _bloquear(ids):
        if fila.revertida and fila.reverso.pagada and fila.reverso.pago_id != fila.pago_id:
            raise ValidationError(f"Su reversa ya se pagó: revierte primero el pago de la reversa de {fila}.")
        antes = fila.pagada_el
        fila.pagada_el, fila.pagada_por, fila.referencia_pago, fila.pago = None, None, "", None
        fila.save(update_fields=["pagada_el", "pagada_por", "referencia_pago", "pago"])
        registrar(fila, usuario, Evento.CAMPO, {"pagada_el": [str(antes), None]}, f"Se revirtió su pago: {motivo}")


def desmarcar_pagadas(ids, motivo: str, usuario=None) -> dict:
    """Deshace una marca sin dinero detrás, con motivo: un histórico o filas compensadas en cero. Si hay fila en pagos se
    rechaza: la corrección es revertirla (`revertir_pago`), o la caja diría que salió dinero por algo sin pagar."""
    motivo = _motivo(motivo)
    with transaction.atomic():
        filas = [f for f in _bloquear(ids) if f.pagada]
        for fila in filas:
            if fila.pago_id is not None:
                raise ValidationError(f"{fila} salió en un pago registrado: revierte ese pago en vez de desmarcarla.")
            if fila.revertida and fila.reverso.pagada:
                raise ValidationError(f"Su reversa ya se pagó: desmarca primero la reversa de {fila}.")
            antes = fila.pagada_el
            fila.pagada_el, fila.pagada_por, fila.referencia_pago = None, None, ""
            fila.save(update_fields=["pagada_el", "pagada_por", "referencia_pago"])
            registrar(fila, usuario, Evento.CAMPO, {"pagada_el": [str(antes), None]}, motivo)
    return {"desmarcadas": len(filas)}


def _guardar_regla(regla: ReglaComision, datos: dict, usuario) -> ReglaComision:
    for campo, valor in datos.items():
        setattr(regla, campo, valor)
    if regla.fuente and fuentes.obtener(regla.fuente) is None:
        raise ValidationError({"fuente": "Esa fuente no está registrada."})
    regla.full_clean()
    regla.save()
    regla.auditar(usuario)
    return regla


def crear_regla(datos: dict, usuario=None) -> ReglaComision:
    with transaction.atomic():
        return _guardar_regla(ReglaComision(organizacion=para_alta(usuario)), datos, usuario)


def editar_regla(regla: ReglaComision, datos: dict, usuario=None) -> ReglaComision:
    """Lo ya calculado no cambia hasta el siguiente recálculo, y lo de un mes cerrado no cambia nunca."""
    with transaction.atomic():
        return _guardar_regla(ReglaComision.objects.select_for_update().get(pk=regla.pk), datos, usuario)


def eliminar_regla(regla: ReglaComision, usuario=None) -> None:
    """Solo una regla que no ha servido para calcular; una usada se cierra con su «vigente hasta»."""
    with transaction.atomic():
        regla = ReglaComision.objects.select_for_update().get(pk=regla.pk)
        if regla.comisiones.exists():
            raise ValidationError("La regla ya se usó: ciérrala con «vigente hasta» en vez de borrarla.")
        registrar(regla, usuario, Evento.BORRADO, nota=str(regla))
        regla.delete()
