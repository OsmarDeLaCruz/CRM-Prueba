"""Toda escritura de pagos: cobros, pagos a proveedores, anticipos y su aplicación, devoluciones y reversos.

Cada función abre su `transaction.atomic` (en la base de escritura del router) y, antes de leer un saldo, bloquea con select_for_update al contacto y
después a los documentos (en orden de pk, siempre el mismo: dos cobros cruzados no se traban). Con eso dos cobros
simultáneos sobre el mismo saldo no lo sobrepasan: el segundo espera y lee el saldo que dejó el primero. En SQLite
quien serializa es el candado de escritura (transaction_mode IMMEDIATE, ver djangom.folios).

Todo o nada: se valida el reparto completo y solo entonces se inserta; un error en cualquier documento no deja fila.
Cada recibo toma su folio con djangom.folios.siguiente dentro de la misma transacción (serie PAGOS_SERIE_COBROS o
PAGOS_SERIE_PAGOS) y queda en djangom.auditoria: el alta en cada fila y una nota en la bitácora del documento.

Errores: ValidationError con el texto para el usuario; los de un documento llevan la llave `documento-<pk>`.
Las lecturas (saldos, antigüedad, estado de cuenta) viven en `saldos` y se reexportan aquí.

Un pago a una persona (`registrar_pago_a_persona`) no reparte ni revisa saldos: quien lo pide (gastos, comisiones) sabe
cuánto se debe, tiene bloqueado lo suyo y liga la fila en la misma transacción. Su candado es el de la persona.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.utils import timezone

from djangom.auditoria import Evento, registrar
from djangom.contactos.models import Contacto
from djangom.documentos.servicios import folio as _siguiente_folio
from djangom.formato import decimal_de
from djangom.organizacion.activa import organizacion_comun, para_alta, varias_activas
from djangom.periodo import limites
from djangom.sat import FormaPago, Moneda

from .fuentes import Fuente, fuente_de
from .models import CERO, Direccion, Pago, Tipo
from .saldos import (  # noqa: F401 - la API de lectura también se pide desde aquí
    anticipos_con_disponible,
    antiguedad,
    disponible_de,
    estado_de,
    estado_de_cuenta,
    pendientes,
    recibo,
    saldo_de,
    saldo_de_contacto,
)
from .saldos import pagado_por_documento as _pagado_por_documento
from .senales import por_revertir

# El monto más alto que cabe en DecimalField(14, 2).
TOPE = Decimal("999999999999.99")
SERIES = {
    Direccion.COBRO: ("PAGOS_SERIE_COBROS", "cobros", "PAGOS_PREFIJO_COBROS", "REC-"),
    Direccion.PAGO: ("PAGOS_SERIE_PAGOS", "pagos_proveedor", "PAGOS_PREFIJO_PAGOS", "PAG-"),
}


@dataclass
class Fila:
    """Lo que el reparto pone en un documento: su saldo antes, lo aplicado y lo que queda."""

    documento: object
    fuente: Fuente
    saldo: Decimal
    monto: Decimal

    @property
    def queda(self) -> Decimal:
        return self.saldo - self.monto

    @property
    def titulo(self) -> str:
        return self.fuente.titulo(self.documento)


@dataclass
class Reparto:
    monto: Decimal
    filas: list[Fila]
    anticipo: Decimal

    @property
    def aplicado(self) -> Decimal:
        return sum((f.monto for f in self.filas), CERO)


def a_decimal(valor, nombre: str = "monto") -> Decimal:
    """Un monto en centavos desde texto o número; ValidationError {nombre: texto para el usuario} si no sirve."""
    try:
        return decimal_de(valor, 2, "El monto", maximo=TOPE, miles=True)
    except ValidationError as error:
        raise ValidationError({nombre: error.messages}) from None


def _revisar_monto(monto: Decimal, nombre: str = "monto") -> None:
    if monto <= 0:
        raise ValidationError({nombre: "El monto tiene que ser mayor que cero."})


def _revisar_fecha(fecha: date) -> None:
    piso, _ = limites()
    if fecha > timezone.localdate():
        raise ValidationError({"fecha": "Un pago no puede ser de una fecha futura."})
    if fecha < piso:
        raise ValidationError({"fecha": f"Revisa la fecha: va del {piso:%d/%m/%Y} a hoy."})


def _revisar_captura(forma_pago: str, moneda: str, tipo_cambio) -> Decimal:
    """Lo común de registrar dinero; devuelve el tipo de cambio como Decimal."""
    if forma_pago and forma_pago not in FormaPago.values:
        raise ValidationError({"forma_pago": "Elige una forma de pago del catálogo del SAT."})
    if moneda not in Moneda.values:
        raise ValidationError({"moneda": "Elige una moneda del catálogo."})
    tipo_cambio = Decimal(str(1 if tipo_cambio in (None, "") else tipo_cambio))
    if tipo_cambio <= 0:
        raise ValidationError({"tipo_cambio": "El tipo de cambio tiene que ser mayor que cero."})
    return tipo_cambio


def _db() -> str:
    """La base de escritura del router: las transacciones y los candados van ahí."""
    return router.db_for_write(Pago)


def _por_fila(origenes) -> bool:
    """¿Cada fila lleva la organización de su documento o anticipo, en vez de la del recibo? Lo sin organización lo ven
    todas: sellar su pago con la activa lo escondería de las demás, que seguirían viendo el documento y sus cuentas no
    cuadrarían. Con una sola activa no hay vistas que cuidar y se sella con ella."""
    return any(getattr(o, "organizacion_id", None) is None for o in origenes) and varias_activas()


def _folio(direccion: str, fecha: date, organizacion=None) -> str:
    return _siguiente_folio(*SERIES[direccion], fecha, organizacion)


def _bloquear_contacto(contacto) -> Contacto:
    return Contacto.objects.select_for_update().get(pk=contacto.pk)


def _bloquear_documentos(documentos) -> dict:
    """{(modelo, pk): documento leído de nuevo con candado}, pidiendo los candados en orden de modelo y pk."""
    por_modelo: dict = {}
    for doc in documentos:
        por_modelo.setdefault(type(doc), set()).add(doc.pk)
    bloqueados = {}
    for modelo in sorted(por_modelo, key=lambda m: m._meta.label_lower):
        for doc in modelo._default_manager.select_for_update().filter(pk__in=por_modelo[modelo]).order_by("pk"):
            bloqueados[(modelo, doc.pk)] = doc
    return bloqueados


OTRO_USO = "Este formulario ya se usó para otro movimiento: recarga la página y vuelve a capturarlo."


class Reenvio(list):
    """Las filas de una operación que ya estaba hecha: lo que devuelven los servicios ante un `grupo` repetido, para que
    la acción sepa que no es nueva (`isinstance(filas, Reenvio)`). Se usa como cualquier lista de filas."""


def _mismo_grupo(grupo, contacto_id, direccion: str, es_igual) -> list[Pago] | None:
    """Las filas de `grupo` si ya existen y son la misma operación (un reenvío del formulario); None si es nuevo.

    El grupo lo manda el cliente: si ya es de otra operación (otro contacto u otro lado, o `es_igual(filas)` falso)
    es un error que no nombra a nadie, nunca un éxito que no hizo nada ni el folio de otro contacto."""
    if grupo is None:
        return None
    filas = list(Pago.objects.filter(grupo=grupo).order_by("pk"))
    if not filas:
        return None
    if all(f.contacto_id == contacto_id and f.direccion == direccion for f in filas) and es_igual(filas):
        return Reenvio(filas)
    raise ValidationError(OTRO_USO)


def _apunta_a(fila: Pago, documento) -> bool:
    """Si `fila` es de `documento`: un modelo, o solo su pk cuando la vista aún no lo resolvió (`aplicacion_hecha`)."""
    if documento is None:
        return not fila.tiene_documento
    if not hasattr(documento, "_meta"):
        return str(fila.venta_id or fila.documento_id) == str(documento)
    actual = fila.venta if fila.venta_id else fila.documento
    return actual is not None and type(actual) is type(documento) and actual.pk == documento.pk


def _es_registro(monto: Decimal, moneda: str):
    """Si las filas de un grupo son este mismo registro: mismo monto y moneda, cobros en caja sin anticipo aplicado.

    No compara los documentos a propósito: en un reenvío la vista los vuelve a calcular desde pendientes, y el que el
    primer envío liquidó ya no viene (consejo final 3). El grupo lo genera el servidor por formulario; reusarlo con
    otros documentos exige fabricar la petición, y lo único que logra es que no se registre el segundo pago."""

    def es_igual(filas):
        return sum((f.monto for f in filas), CERO) == monto and all(
            f.tipo in Tipo.positivos() and f.en_caja and f.anticipo_id is None and f.moneda == moneda for f in filas
        )

    return es_igual


def _es_aplicacion(anticipo_id, documento, monto: Decimal):
    def es_igual(filas):
        sale = [f for f in filas if f.tipo == Tipo.APLICACION]
        entra = [f for f in filas if f.tipo in (Tipo.ABONO, Tipo.LIQUIDACION)]
        return (
            len(sale) == len(entra) == 1 and len(filas) == 2
            and all(f.anticipo_id == anticipo_id and not f.en_caja for f in filas)
            and entra[0].monto == monto and _apunta_a(entra[0], documento)
        )  # fmt: skip

    return es_igual


def _es_devolucion(monto: Decimal, moneda: str, documento):
    def es_igual(filas):
        return -sum((f.monto for f in filas), CERO) == monto and all(
            f.tipo == Tipo.DEVOLUCION and f.moneda == moneda and _apunta_a(f, documento) for f in filas
        )

    return es_igual


def _pagados(documentos, al: date) -> dict:
    """{(modelo, pk como texto): pagado a `al`} de todos los documentos, con una consulta por fuente (antes,
    estado_de por documento)."""
    por_fuente: dict = {}
    for doc in documentos:
        por_fuente.setdefault(fuente_de(doc), []).append(doc.pk)
    return {
        (f.modelo, pk): monto
        for f, pks in por_fuente.items()
        for pk, monto in _pagado_por_documento(f, pks, al).items()
    }


def _con_reverso(pagos) -> set[int]:
    """Los pks de las filas que ya tienen reverso, en una consulta (Pago.revertido por fila es una consulta cada una)."""
    return set(Pago.objects.filter(revierte__in=[p.pk for p in pagos]).values_list("revierte_id", flat=True))


def _repartir_explicito(contacto, direccion, moneda, monto, documentos, bloqueados, fecha_pago=None) -> list[Fila]:
    errores = {}
    filas, vistos = [], set()
    hoy = timezone.localdate()
    pagados = _pagados([d for d, _ in documentos], hoy)
    for doc, aplicar in documentos:
        llave = f"documento-{doc.pk}"
        doc = bloqueados.get((type(doc), doc.pk), doc)
        fuente = fuente_de(doc)
        if (type(doc), doc.pk) in vistos:
            errores[llave] = "El documento va dos veces en el reparto."
            continue
        vistos.add((type(doc), doc.pk))
        if fuente.direccion != direccion:
            errores[llave] = f"{fuente.titulo(doc)} no es de este lado (cobro o pago)."
            continue
        if fuente.contacto_id_de(doc) != contacto.pk:
            errores[llave] = f"{fuente.titulo(doc)} es de otro contacto."
            continue
        if doc.moneda != moneda:
            errores[llave] = f"{fuente.titulo(doc)} está en {doc.moneda}; el pago va en {moneda}."
            continue
        if fecha_pago is not None and (fuente.fecha(doc) or fecha_pago) > fecha_pago:
            errores[llave] = f"{fuente.titulo(doc)} es del {fuente.fecha(doc):%d/%m/%Y}: el pago no puede ser de antes."
            continue
        saldo = fuente.cobrable(doc, hoy) - pagados.get((fuente.modelo, str(doc.pk)), CERO)
        if aplicar is None:
            aplicar = max(min(saldo, monto - sum((f.monto for f in filas), CERO)), CERO)
            if aplicar == 0:
                continue
        try:
            aplicar = a_decimal(aplicar, llave)
            _revisar_monto(aplicar, llave)
        except ValidationError as error:
            errores.update(error.message_dict)
            continue
        if saldo <= 0:
            errores[llave] = f"{fuente.titulo(doc)} no tiene saldo."
        elif aplicar > saldo:
            errores[llave] = f"{fuente.titulo(doc)} solo debe ${saldo:,.2f}: no se le puede aplicar ${aplicar:,.2f}."
        filas.append(Fila(doc, fuente, saldo, aplicar))
    if errores:
        raise ValidationError(errores)
    organizacion_comun(f.documento for f in filas)
    return filas


def repartir(contacto, monto, direccion: str = Direccion.COBRO, *, moneda: str = "MXN", documentos=None,
             anticipo: bool = False, al: date | None = None) -> Reparto:  # fmt: skip
    """El reparto de `monto` sin guardar nada (la vista previa usa este mismo cálculo que el registro).

    `documentos`: [(documento, monto o None)]. Un None toma lo que alcance de su saldo, en el orden dado. Con
    `documentos=None`, el monto va a los documentos con saldo del contacto del que vence primero al último; con `[]`,
    a ninguno. Lo que sobre es anticipo si `anticipo`; si no, es un error.
    """
    monto = a_decimal(monto)
    _revisar_monto(monto)
    al = al or timezone.localdate()
    if documentos is None:
        documentos = [
            (p.documento, None) for p in pendientes(direccion, al=al, contacto=contacto, moneda=moneda) if p.saldo > 0
        ]
    bloqueados = {(type(d), d.pk): d for d, _ in documentos}
    filas = _repartir_explicito(contacto, direccion, moneda, monto, documentos, bloqueados)
    return _cerrar_reparto(monto, filas, anticipo)


def _cerrar_reparto(monto: Decimal, filas: list[Fila], anticipo: bool) -> Reparto:
    aplicado = sum((f.monto for f in filas), CERO)
    if aplicado > monto:
        raise ValidationError({"monto": f"El reparto suma ${aplicado:,.2f} y el pago es de ${monto:,.2f}."})
    sobra = monto - aplicado
    if sobra and not anticipo:
        raise ValidationError(
            {"monto": f"Sobran ${sobra:,.2f}: repártelos en otro documento o regístralos como anticipo."}
        )
    if not filas and not sobra:
        raise ValidationError({"monto": "Elige a qué documentos va el pago o regístralo como anticipo."})
    return Reparto(monto, filas, sobra)


def _nota_de(pago: Pago, verbo: str) -> str:
    return f"{verbo} {pago.folio}: ${pago.monto:,.2f} {pago.moneda}"


def _auditar(filas: list[Pago], usuario, nota: str) -> None:
    for fila in filas:
        registrar(fila, usuario, Evento.CREADO, nota=nota, datos={"grupo": str(fila.grupo)})
        doc = fila.venta if fila.venta_id else (fila.documento if fila.documento_tipo_id else None)
        if doc is not None:
            registrar(doc, usuario, Evento.NOTA, nota=_nota_de(fila, nota), datos={"pago": fila.pk})


def _registrar(direccion, contacto, monto, *, documentos, anticipo, forma_pago, fecha, referencia, notas, usuario,
               moneda, tipo_cambio, grupo) -> list[Pago]:  # fmt: skip
    monto = a_decimal(monto)
    _revisar_monto(monto)
    fecha = fecha or timezone.localdate()
    _revisar_fecha(fecha)
    tipo_cambio = _revisar_captura(forma_pago, moneda, tipo_cambio)
    # El reenvío se reconoce antes de revisar los documentos: el que el primer envío liquidó ya no viene.
    es_igual = _es_registro(monto, moneda)
    with transaction.atomic(using=_db()):
        hechas = _mismo_grupo(grupo, contacto.pk, direccion, es_igual)
        if hechas:
            return hechas
        contacto = _bloquear_contacto(contacto)
        hechas = _mismo_grupo(grupo, contacto.pk, direccion, es_igual)
        if hechas:
            return hechas
        if not documentos and not anticipo:
            raise ValidationError({"monto": "Elige a qué documentos va el pago o regístralo como anticipo."})
        bloqueados = _bloquear_documentos([d for d, _ in documentos or []])
        filas = _repartir_explicito(contacto, direccion, moneda, monto, documentos or [], bloqueados, fecha)
        reparto = _cerrar_reparto(monto, filas, anticipo)
        # Lo sin documento (un anticipo) no tiene de dónde tomarla: esa es la única fila que exige que haya activa.
        documentos_del_recibo = [f.documento for f in reparto.filas]
        propia = organizacion_comun(documentos_del_recibo)
        organizacion = propia or para_alta(usuario, exigir=bool(reparto.anticipo))
        por_fila = _por_fila(documentos_del_recibo)
        sin_ninguna = por_fila and not propia and not reparto.anticipo
        folio = _folio(direccion, fecha, None if sin_ninguna else organizacion)
        comun = {
            "folio": folio, "grupo": grupo or uuid.uuid4(), "direccion": direccion, "contacto": contacto,
            "organizacion": organizacion,
            "moneda": moneda, "tipo_cambio": tipo_cambio, "fecha": fecha, "forma_pago": forma_pago or "",
            "referencia": (referencia or "").strip()[:100], "notas": (notas or "").strip(), "usuario": usuario,
        }  # fmt: skip
        creadas = []
        for f in reparto.filas:
            datos = {**comun, "monto": f.monto, "tipo": Tipo.LIQUIDACION if f.queda == 0 else Tipo.ABONO}
            if por_fila:
                datos["organizacion"] = getattr(f.documento, "organizacion", None)
            f.fuente.asignar(datos, f.documento)
            creadas.append(Pago.objects.create(**datos))
        if reparto.anticipo:
            creadas.append(Pago.objects.create(**comun, monto=reparto.anticipo, tipo=Tipo.ANTICIPO))
        _auditar(creadas, usuario, "Cobro" if direccion == Direccion.COBRO else "Pago")
    return creadas


def registrar_cobro(contacto, monto, *, documentos=None, anticipo: bool = False, forma_pago: str = "",
                    fecha: date | None = None, referencia: str = "", notas: str = "", usuario=None,
                    moneda: str = "MXN", tipo_cambio=1, grupo=None) -> list[Pago]:  # fmt: skip
    """Registra lo que pagó un cliente, repartido en sus documentos: [(venta, monto)]. Ningún documento recibe más que
    su saldo; lo que sobre es anticipo solo con `anticipo=True` (sin documentos, todo es anticipo). Todas las filas
    van en un recibo (un folio, un `grupo`). Con `grupo` de un recibo que ya existe lo devuelve sin cobrar otra vez.
    Devuelve las filas del recibo."""
    return _registrar(
        Direccion.COBRO, contacto, monto, documentos=documentos, anticipo=anticipo, forma_pago=forma_pago,
        fecha=fecha, referencia=referencia, notas=notas, usuario=usuario, moneda=moneda, tipo_cambio=tipo_cambio,
        grupo=grupo,
    )  # fmt: skip


def registrar_pago_a_proveedor(contacto, monto, *, documentos=None, anticipo: bool = False, forma_pago: str = "",
                               fecha: date | None = None, referencia: str = "", notas: str = "", usuario=None,
                               moneda: str = "MXN", tipo_cambio=1, grupo=None) -> list[Pago]:  # fmt: skip
    """Lo mismo que registrar_cobro del otro lado: lo que se le paga a un proveedor, repartido en los documentos de las
    fuentes de pago (compras, cuando exista) o como anticipo."""
    if not contacto.es_proveedor:
        raise ValidationError({"contacto": f"{contacto.nombre} no está marcado como proveedor."})
    return _registrar(
        Direccion.PAGO, contacto, monto, documentos=documentos, anticipo=anticipo, forma_pago=forma_pago,
        fecha=fecha, referencia=referencia, notas=notas, usuario=usuario, moneda=moneda, tipo_cambio=tipo_cambio,
        grupo=grupo,
    )  # fmt: skip


def _es_a_persona(persona_id, monto: Decimal, moneda: str, documento, organizacion):
    # La organización cuenta: una persona, a diferencia de un contacto, trabaja en varias, y su folio no es de la otra.
    organizacion_id = getattr(organizacion, "pk", None)

    def es_igual(filas):
        return len(filas) == 1 and all(
            f.persona_id == persona_id and f.tipo == Tipo.DIRECTO and f.monto == monto and f.moneda == moneda
            and f.organizacion_id == organizacion_id and _apunta_a(f, documento)
            for f in filas
        )  # fmt: skip

    return es_igual


def registrar_pago_a_persona(persona, monto, *, documento=None, documento_texto: str = "", origenes=None,
                             forma_pago: str = "", fecha: date | None = None, referencia: str = "", notas: str = "",
                             usuario=None, moneda: str = "MXN", tipo_cambio=1, grupo=None) -> list[Pago]:  # fmt: skip
    """Dinero que sale hacia una persona (un usuario, no un contacto): una fila «directo» en su propio recibo.

    `documento`, si lo hay, queda nombrado en el recibo y recibe la nota en su bitácora; `documento_texto` lo describe
    cuando son varios o ninguno. La organización sale de `origenes` (o del documento): lo pagado cuenta donde se generó,
    y lo sin organización con varias activas queda sin ella para que lo sigan viendo todas (ver `_por_fila`). Sin origen,
    la activa, que entonces es obligatoria. Con `grupo` de un pago igual ya hecho lo devuelve sin pagar otra vez."""
    monto = a_decimal(monto)
    _revisar_monto(monto)
    fecha = fecha or timezone.localdate()
    _revisar_fecha(fecha)
    tipo_cambio = _revisar_captura(forma_pago, moneda, tipo_cambio)
    origen = origenes if origenes is not None else ([documento] if documento is not None else [])
    if origen:
        organizacion = organizacion_comun(origen)
        if organizacion is None and not varias_activas():
            organizacion = para_alta(usuario, exigir=False)
    else:
        organizacion = para_alta(usuario)
    es_igual = _es_a_persona(persona.pk, monto, moneda, documento, organizacion)
    with transaction.atomic(using=_db()):
        # no_key: el reverso de otro pago a esta persona confirma su llave foránea con el folio tomado; con un candado
        # entero, ese reverso y este pago (persona y luego folio) se interbloquean.
        get_user_model()._default_manager.select_for_update(no_key=True).get(pk=persona.pk)
        # Después del candado: el envío gemelo pudo terminar mientras este esperaba a la persona.
        hechas = _mismo_grupo(grupo, None, Direccion.PAGO, es_igual)
        if hechas:
            return hechas
        datos = {
            "folio": _folio(Direccion.PAGO, fecha, organizacion), "grupo": grupo or uuid.uuid4(),
            "direccion": Direccion.PAGO, "tipo": Tipo.DIRECTO, "persona": persona, "organizacion": organizacion,
            "monto": monto, "moneda": moneda, "tipo_cambio": tipo_cambio, "fecha": fecha,
            "forma_pago": forma_pago or "", "referencia": (referencia or "").strip()[:100],
            "notas": (notas or "").strip(), "usuario": usuario, "documento_texto": documento_texto[:200],
        }  # fmt: skip
        if documento is not None:
            datos.update(documento_tipo=ContentType.objects.get_for_model(documento), documento_id=str(documento.pk))
            datos["documento_texto"] = datos["documento_texto"] or str(documento)[:200]
        creadas = [Pago.objects.create(**datos)]
        _auditar(creadas, usuario, "Pago")
    return creadas


def _copia(original: Pago, **cambios) -> dict:
    campos = ("direccion", "contacto", "persona", "venta", "documento_tipo", "documento_id", "documento_texto", "moneda",
              "tipo_cambio", "forma_pago", "referencia", "organizacion_id")  # fmt: skip
    return {**{c: getattr(original, c) for c in campos}, **cambios}


def aplicar_anticipo(anticipo: Pago, documento, monto, usuario=None, *, fecha: date | None = None,
                     grupo=None) -> list[Pago]:  # fmt: skip
    """Pasa `monto` de un anticipo a un documento del mismo contacto: dos filas que no mueven dinero (ver models), en
    un recibo propio. No aplica más de lo que queda del anticipo ni más que el saldo del documento. Con `grupo` de una
    aplicación que ya existe del mismo anticipo, documento y monto la devuelve sin aplicar otra vez (doble envío del
    formulario); con el grupo de otra operación es un error."""
    monto = a_decimal(monto)
    _revisar_monto(monto)
    fecha = fecha or timezone.localdate()
    _revisar_fecha(fecha)
    es_igual = _es_aplicacion(anticipo.pk, documento, monto)
    with transaction.atomic(using=_db()):
        hechas = _mismo_grupo(grupo, anticipo.contacto_id, anticipo.direccion, es_igual)
        if hechas:
            return hechas
        _bloquear_contacto(anticipo.contacto)
        hechas = _mismo_grupo(grupo, anticipo.contacto_id, anticipo.direccion, es_igual)
        if hechas:
            return hechas
        anticipo = Pago.objects.select_for_update(of=("self",)).select_related("contacto").get(pk=anticipo.pk)
        if anticipo.tipo != Tipo.ANTICIPO:
            raise ValidationError("Solo se aplica un anticipo.")
        queda = disponible_de(anticipo)
        if queda <= 0:
            raise ValidationError("Este anticipo ya no tiene saldo por aplicar.")
        if monto > queda:
            raise ValidationError({"monto": f"Del anticipo quedan ${queda:,.2f}: no alcanza para ${monto:,.2f}."})
        bloqueados = _bloquear_documentos([documento])
        filas = _repartir_explicito(
            anticipo.contacto, anticipo.direccion, anticipo.moneda, monto, [(documento, monto)], bloqueados, fecha
        )
        fila = filas[0]
        organizacion = organizacion_comun([anticipo, fila.documento])
        pk_comun = organizacion.pk if organizacion else None
        # Con la pareja partida, cada vista ve la mitad que le toca: saldos cuenta esa mitad (ver `_filas_de_la_vista`).
        de_sale, de_entra = pk_comun, pk_comun
        if _por_fila([anticipo, fila.documento]):
            de_sale, de_entra = anticipo.organizacion_id, getattr(fila.documento, "organizacion_id", None)
        comun = {"folio": _folio(anticipo.direccion, fecha, organizacion), "grupo": grupo or uuid.uuid4(),
                 "fecha": fecha, "usuario": usuario, "anticipo": anticipo, "en_caja": False,
                 "notas": f"Aplicación del anticipo {anticipo.folio}"}  # fmt: skip
        sale = Pago.objects.create(
            **_copia(anticipo, **comun, organizacion_id=de_sale, monto=-monto, tipo=Tipo.APLICACION)
        )
        datos = _copia(anticipo, **comun, organizacion_id=de_entra, monto=monto,
                       tipo=Tipo.LIQUIDACION if fila.queda == 0 else Tipo.ABONO)  # fmt: skip
        fila.fuente.asignar(datos, fila.documento)
        entra = Pago.objects.create(**datos)
        _auditar([sale, entra], usuario, "Aplicación de anticipo")
    return [sale, entra]


def aplicacion_hecha(anticipo: Pago, grupo, documento_id, monto) -> list[Pago] | None:
    """Las filas de la aplicación que ya se hizo con `grupo` de este anticipo, documento y monto (un reenvío), o None.

    Recibe lo que llegó en el POST, sin validar: la vista la pide antes de revisar el formulario contra los pendientes,
    de donde ya salió el documento que el primer envío liquidó. ValidationError si el grupo es de otra operación."""
    try:
        grupo, monto = uuid.UUID(str(grupo)), a_decimal(monto)
    except (ValueError, ValidationError):
        return None
    return _mismo_grupo(
        grupo, anticipo.contacto_id, anticipo.direccion, _es_aplicacion(anticipo.pk, documento_id, monto)
    )


def registrar_devolucion(contacto, monto, *, direccion: str = Direccion.COBRO, documento=None, forma_pago: str = "",
                         fecha: date | None = None, referencia: str = "", notas: str = "", usuario=None,
                         moneda: str = "MXN", tipo_cambio=None, grupo=None) -> list[Pago]:  # fmt: skip
    """Dinero que regresa: de un documento pagado de más (una venta cancelada con cobros) o, sin documento, del saldo a
    favor del contacto, consumiendo sus anticipos del más viejo al más nuevo. No devuelve más de lo que hay.

    Sin `tipo_cambio`, sale al de lo que devuelve (el documento, o cada anticipo): lo que lea la fila en moneda base, como
    la base de una comisión, tiene que restar lo mismo que sumó el cobro."""
    monto = a_decimal(monto)
    _revisar_monto(monto)
    fecha = fecha or timezone.localdate()
    _revisar_fecha(fecha)
    revisado = _revisar_captura(forma_pago, moneda, tipo_cambio)
    capturado = None if tipo_cambio in (None, "") else revisado
    es_igual = _es_devolucion(monto, moneda, documento)
    with transaction.atomic(using=_db()):
        hechas = _mismo_grupo(grupo, contacto.pk, direccion, es_igual)
        if hechas:
            return hechas
        contacto = _bloquear_contacto(contacto)
        # Otra vez con el candado: el envío gemelo pudo terminar mientras este esperaba al contacto.
        hechas = _mismo_grupo(grupo, contacto.pk, direccion, es_igual)
        if hechas:
            return hechas
        comun = {"grupo": grupo or uuid.uuid4(), "direccion": direccion,
                 "contacto": contacto, "moneda": moneda, "fecha": fecha, "forma_pago": forma_pago or "",
                 "referencia": (referencia or "").strip()[:100], "notas": (notas or "").strip(), "usuario": usuario,
                 "tipo": Tipo.DEVOLUCION}  # fmt: skip
        creadas = []
        if documento is not None:
            documento = _bloquear_documentos([documento])[(type(documento), documento.pk)]
            fuente = fuente_de(documento)
            de_mas = -estado_de(documento).saldo
            if fuente.contacto_id_de(documento) != contacto.pk or fuente.direccion != direccion:
                raise ValidationError({"documento": "El documento es de otro contacto."})
            if documento.moneda != moneda:
                raise ValidationError(
                    {"moneda": f"{fuente.titulo(documento)} está en {documento.moneda}; la devolución va en {moneda}."}
                )
            if monto > de_mas:
                raise ValidationError(
                    {"monto": f"De {fuente.titulo(documento)} hay ${max(de_mas, CERO):,.2f} pagados de más."}
                )
            organizacion = organizacion_comun([documento]) or para_alta(usuario, exigir=False)
            if _por_fila([documento]):
                organizacion = None
            datos = {**comun, "monto": -monto, "organizacion": organizacion,
                     "tipo_cambio": capturado or getattr(documento, "tipo_cambio", 1),
                     "folio": _folio(direccion, fecha, organizacion)}  # fmt: skip
            fuente.asignar(datos, documento)
            creadas.append(Pago.objects.create(**datos))
        else:
            disponibles = anticipos_con_disponible(contacto, direccion, moneda)
            total = sum((d for _, d in disponibles), CERO)
            if monto > total:
                raise ValidationError({"monto": f"El saldo a favor es de ${total:,.2f}."})
            falta = monto
            tomados = []
            for anticipo, queda in disponibles:
                tomar = min(queda, falta)
                tomados.append((anticipo, tomar))
                falta -= tomar
                if not falta:
                    break
            # La devolución es un recibo con un folio: como un cobro, no cruza organizaciones. Con «Todas» el saldo a
            # favor puede venir de dos; elegir una lo acota.
            organizacion = organizacion_comun([a for a, _ in tomados])
            por_fila = _por_fila([a for a, _ in tomados])
            comun.update(folio=_folio(direccion, fecha, organizacion), organizacion=organizacion)
            creadas = [
                Pago.objects.create(**{**comun, "organizacion": a.organizacion if por_fila else organizacion},
                                    monto=-tomar, anticipo=a, tipo_cambio=capturado or a.tipo_cambio)
                for a, tomar in tomados
            ]  # fmt: skip
        _auditar(creadas, usuario, "Devolución")
    return creadas


def _pareja(pago: Pago) -> Pago | None:
    """La otra fila de una aplicación de anticipo (mismo grupo, mismo anticipo, sin caja)."""
    if pago.en_caja or pago.anticipo_id is None:
        return None
    return (
        Pago.objects.filter(grupo=pago.grupo, anticipo_id=pago.anticipo_id, en_caja=False).exclude(pk=pago.pk).first()
    )


def _bloquear_beneficiario(pago: Pago) -> None:
    """El contacto, si lo hay. Un pago a persona no lee saldos: le basta el candado de su propia fila."""
    if pago.contacto_id is not None:
        _bloquear_contacto(pago.contacto)


def _revertir(originales: list[Pago], motivo: str, usuario, fecha: date) -> list[Pago]:
    """Un reverso por fila, todas en un recibo propio. Dentro de la transacción y con el beneficiario ya bloqueado."""
    revertidos = _con_reverso(originales)
    for p in originales:
        if p.tipo == Tipo.REVERSO:
            raise ValidationError("Un reverso no se revierte: registra el movimiento de nuevo.")
        if p.pk in revertidos:
            raise ValidationError(f"{p.folio} ya estaba revertido.")
        if p.tipo == Tipo.ANTICIPO and disponible_de(p) != p.monto:
            raise ValidationError(
                f"Del anticipo {p.folio} ya se aplicó o devolvió una parte: revierte primero esas aplicaciones."
            )
    _bloquear_documentos([p.venta or p.documento for p in originales if p.tiene_documento])
    por_revertir.send(sender=Pago, filas=originales, motivo=motivo, usuario=usuario)
    comun = {"folio": _folio(originales[0].direccion, fecha, originales[0].organizacion), "grupo": uuid.uuid4(),
             "fecha": fecha, "usuario": usuario, "notas": motivo, "tipo": Tipo.REVERSO}  # fmt: skip
    creadas = []
    for p in originales:
        anticipo = p if p.tipo == Tipo.ANTICIPO else p.anticipo
        datos = _copia(p, **comun, monto=-p.monto, revierte=p, anticipo=anticipo, en_caja=p.en_caja)
        creadas.append(Pago.objects.create(**datos))
    _auditar(creadas, usuario, "Reverso")
    return creadas


def _motivo_y_fecha(motivo: str, fecha: date | None) -> tuple[str, date]:
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo del reverso."})
    fecha = fecha or timezone.localdate()
    _revisar_fecha(fecha)
    return motivo, fecha


def revertir(pago: Pago, motivo: str, usuario=None, *, fecha: date | None = None) -> list[Pago]:
    """Anula una fila con otra de monto contrario que la apunta (`revierte`). La aplicación de un anticipo se revierte
    en pareja; un anticipo, solo si no se ha aplicado ni devuelto nada de él. Un reverso no se revierte y nada se
    revierte dos veces. Devuelve las filas del reverso (un recibo propio)."""
    motivo, fecha = _motivo_y_fecha(motivo, fecha)
    with transaction.atomic(using=_db()):
        _bloquear_beneficiario(pago)
        pago = Pago.objects.select_for_update().get(pk=pago.pk)
        pareja = _pareja(pago)
        return _revertir([pago] + ([pareja] if pareja else []), motivo, usuario, fecha)


def revertir_recibo(grupo, motivo: str, usuario=None, *, fecha: date | None = None) -> list[Pago]:
    """Revierte todas las filas vivas de un recibo (un cheque devuelto), en un solo reverso: todo o nada."""
    motivo, fecha = _motivo_y_fecha(motivo, fecha)
    with transaction.atomic(using=_db()):
        primera = Pago.objects.filter(grupo=grupo).order_by("pk").first()
        if primera is None:
            raise ValidationError("Ese recibo no existe.")
        _bloquear_beneficiario(primera)
        filas = list(Pago.objects.select_for_update().filter(grupo=grupo).order_by("pk"))
        revertidas = _con_reverso(filas)
        vivas = [p for p in filas if p.tipo != Tipo.REVERSO and p.pk not in revertidas]
        if not vivas:
            raise ValidationError("Ese recibo no tiene nada que revertir.")
        return _revertir(vivas, motivo, usuario, fecha)
