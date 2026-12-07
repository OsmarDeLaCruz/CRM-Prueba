"""Datos de demo reiniciables y borrables: `manage.py sembrar_demo [--reiniciar]` y `manage.py limpiar_demo [--confirmar]`.

Sacado de hatch-crm (053815c: sembrar_demo, limpiar_demo), fina (sembrar_demo con --reiniciar) y gardenia (cargar_demo
solo con DEBUG). djangoM solo trae la base; cada CRM registra sus sembradores y sus modelos marcados.

Lo sembrado se reconoce por una sola marca: `extra={"demo": true}` en un modelo con JSONField `extra` (no se edita desde
ninguna pantalla, a diferencia de una etiqueta). `limpiar_demo` borra solo filas con esa marca y lo que Django borre en
cascada desde ellas: una fila real idéntica, sin la marca, nunca se toca. Lo que no tenga `extra` (usuarios, por ejemplo)
cuelga de una fila marcada o no se limpia aquí.

La cascada se revisa antes de borrar (Collector de Django): si alcanza una fila de un modelo con campo `extra` sin la
marca, es un dato real que cuelga de la demo y no se borra nada, igual que con PROTECT. Las filas de modelos sin `extra`
(direcciones, partidas) no pueden llevar la marca: son parte de su padre y caen con él. Por eso lo que tenga vida propia
y dinero (un Pago) apunta con PROTECT, como todo djangom.pagos; un modelo del CRM con datos reales que cuelgue con
CASCADE de algo que se siembra lleva `extra` o PROTECT.

    from djangom.despliegue import demo

    def sembrar():                                 # en el CRM, p. ej. crm/demo.py
        cliente = Contacto.objects.create(nombre="Ferretería Ejemplo", extra=demo.marca())
        Nota.objects.create(contacto=cliente, ...)  # cae en cascada con el contacto

    DJANGOM = {
        "DEMO_SEMBRADORES": ["crm.demo.sembrar"],             # en orden; callables o rutas «modulo.funcion»
        "DEMO_MODELOS": ["djangom_contactos.Contacto"],       # modelos con la marca, en orden de borrado
        "DEMO_PERMITIDA": True,                               # solo en la preview: sin DEBUG, sembrar exige esto
    }

Ajustes (`DJANGOM`): DEMO_SEMBRADORES ([]), DEMO_MODELOS ([]: «app_label.Modelo», cada uno con campo `extra`; se borran
en ese orden, lo que protege antes que lo protegido), DEMO_PERMITIDA (False: sin DEBUG=1, `sembrar_demo` se niega; se
enciende solo en una preview pública, nunca en la base de un cliente).

`limpiar_demo` no exige DEBUG: solo borra filas marcadas, y quitar una demo que se coló a producción es justo lo que se
quiere. Sin `--confirmar` cuenta sin borrar (borra y revierte, así los conteos incluyen las cascadas). Si algo real
apunta con PROTECT a algo demo, o caería en su cascada (ver arriba), no se borra nada y el error dice qué lo bloquea.

shortcut: los archivos de un FileField o de djangom.adjuntos ligados a la demo no se quitan del storage; si la demo
sube archivos, el sembrador los guarda bajo una ruta fija y los reutiliza (como fina) para no acumularlos.
"""

from collections import Counter

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import router, transaction
from django.db.models import ProtectedError, RestrictedError
from django.db.models.deletion import Collector
from django.utils.module_loading import import_string

from djangom.conf import ajuste

MARCA = "demo"
MAX_BLOQUEOS = 10


class DemoBloqueada(Exception):
    """La demo no se puede sembrar aquí, o algo real apunta a ella: no se tocó nada."""


def marca(**extra) -> dict:
    """El `extra` de una fila demo, con lo que el sembrador quiera agregar."""
    return {**extra, MARCA: True}


def permitida() -> bool:
    return bool(settings.DEBUG or ajuste("DEMO_PERMITIDA", False))


def modelos() -> list:
    resultado = []
    for etiqueta in ajuste("DEMO_MODELOS", []):
        modelo = apps.get_model(etiqueta)
        if not any(campo.name == "extra" for campo in modelo._meta.get_fields()):
            raise ImproperlyConfigured(
                f"DJANGOM['DEMO_MODELOS']: {etiqueta} no tiene campo `extra` para la marca demo."
            )
        resultado.append(modelo)
    return resultado


def marcadas(modelo):
    """Solo `extra.demo` igual a true en JSON: un «true» de texto, un 1 o un false no cuentan.

    El filtro de la base es solo un primer corte: en SQLite `extra__demo=True` también empata el texto «true», así
    que la marca se confirma en Python antes de borrar nada."""
    gestor = modelo._default_manager
    candidatas = gestor.filter(**{f"extra__{MARCA}": True}).values_list("pk", "extra")
    return gestor.filter(pk__in=[pk for pk, extra in candidatas if _con_marca(extra)])


def _con_marca(extra) -> bool:
    return isinstance(extra, dict) and extra.get(MARCA) is True


def _tiene_extra(modelo) -> bool:
    return any(campo.name == "extra" and not campo.is_relation for campo in modelo._meta.concrete_fields)


def _reales_en_cascada(qs) -> list:
    """Las filas con `extra` y sin la marca que borraría `qs.delete()`: datos reales colgados de la demo."""
    colector = Collector(using=router.db_for_write(qs.model), origin=qs)
    colector.collect(qs)
    reales = [
        fila
        for modelo, filas in colector.data.items()
        if _tiene_extra(modelo)
        for fila in filas
        if not _con_marca(fila.extra)
    ]
    for rapido in colector.fast_deletes:
        if _tiene_extra(rapido.model):
            reales += [fila for fila in rapido.only("pk", "extra") if not _con_marca(fila.extra)]
    return reales


def hay_demo() -> bool:
    return any(marcadas(modelo).exists() for modelo in modelos())


def _texto_bloqueo(objetos) -> str:
    objetos = list(objetos)
    lineas = [f"- {o._meta.verbose_name} #{o.pk}: {o}" for o in objetos[:MAX_BLOQUEOS]]
    if len(objetos) > MAX_BLOQUEOS:
        lineas.append(f"- … y {len(objetos) - MAX_BLOQUEOS} más")
    return "No se borró nada: hay datos reales que apuntan a datos de demo. Quítales esa referencia.\n" + "\n".join(
        lineas
    )


def limpiar(confirmar: bool = False) -> Counter:
    """Conteos por modelo («app.Modelo»: n), cascadas incluidas. Sin `confirmar` se revierte y no borra nada."""
    conteos = Counter()
    try:
        with transaction.atomic():
            for modelo in modelos():
                reales = _reales_en_cascada(marcadas(modelo))
                if reales:
                    raise DemoBloqueada(_texto_bloqueo(reales))
                _, por_modelo = marcadas(modelo).delete()
                conteos.update({k: v for k, v in por_modelo.items() if v})
            if not confirmar:
                transaction.set_rollback(True)
    except (ProtectedError, RestrictedError) as error:
        objetos = getattr(error, "protected_objects", None) or getattr(error, "restricted_objects", None) or []
        raise DemoBloqueada(_texto_bloqueo(objetos)) from error
    return conteos


def sembradores() -> list:
    return [import_string(s) if isinstance(s, str) else s for s in ajuste("DEMO_SEMBRADORES", [])]


def sembrar(reiniciar: bool = False) -> tuple[bool, Counter]:
    """Corre los sembradores en una transacción. Con demo ya sembrada y sin `reiniciar` no hace nada (no duplica);
    con `reiniciar` la borra antes, en la misma transacción. Devuelve (sembró, conteos de lo borrado)."""
    if not permitida():
        raise DemoBloqueada("La demo solo se siembra con DEBUG=1 o con DJANGOM['DEMO_PERMITIDA'] en una preview.")
    lista = sembradores()
    if not lista:
        raise ImproperlyConfigured("DJANGOM['DEMO_SEMBRADORES'] está vacío: el CRM no registró qué sembrar.")
    borrado = Counter()
    if hay_demo() and not reiniciar:
        return False, borrado
    with transaction.atomic():
        if reiniciar:
            borrado = limpiar(confirmar=True)
        for sembrador in lista:
            sembrador()
    return True, borrado


def conteos_marcados() -> dict:
    return {modelo._meta.label: marcadas(modelo).count() for modelo in modelos()}
