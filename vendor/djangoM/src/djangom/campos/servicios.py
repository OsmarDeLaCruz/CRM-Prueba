"""Escritura y consultas de campos personalizados: definiciones y valores en `extra`, con su registro en la bitácora."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.fields.json import KT

from djangom.auditoria.bitacora import Evento, cambios_entre, foto, registrar

from . import registro, tipos
from .models import INMUTABLES, PREFIJO, CampoPersonalizado, Tipo

EDITABLES = frozenset({"etiqueta", "opciones", "requerido", "orden", "ayuda"})
AUDITADOS = ("etiqueta", "opciones", "requerido", "orden", "ayuda", "activo")


def definiciones(modelo, *, inactivos: bool = False):
    """Los campos de un modelo, en su orden; `modelo` es la clase o «app_label.modelo»."""
    etiqueta = modelo if isinstance(modelo, str) else modelo._meta.label_lower
    consulta = CampoPersonalizado.objects.filter(modelo=etiqueta.lower())
    return consulta if inactivos else consulta.filter(activo=True)


def _etiqueta_libre(modelo: str, etiqueta: str, pk=None) -> None:
    # La bitácora nombra cada cambio por su etiqueta: dos campos iguales se pisarían, y el usuario tampoco los distingue.
    if definiciones(modelo, inactivos=True).filter(etiqueta=etiqueta).exclude(pk=pk).exists():
        raise ValidationError({"etiqueta": f"Ya hay un campo «{etiqueta}» en este modelo."})


def _opciones_limpias(campo: CampoPersonalizado, crudas) -> list:
    if not campo.con_opciones:
        if crudas:
            raise ValidationError({"opciones": "Este tipo de campo no lleva opciones."})
        return []
    opciones = tipos.normalizar_opciones(crudas, campo.opciones)
    if not any(o["activa"] for o in opciones):
        raise ValidationError({"opciones": "Hace falta al menos una opción vigente."})
    return opciones


def definir(
    usuario, *, modelo: str, clave: str, etiqueta: str, tipo: str, opciones=(), requerido: bool = False,
    orden: int | None = None, ayuda: str = "",
) -> CampoPersonalizado:  # fmt: skip
    """Crea un campo sobre un modelo registrado. Sin `orden`, va al final."""
    destino = registro.modelo_de(modelo)._meta.label_lower
    with transaction.atomic():
        if orden is None:
            orden = max(definiciones(destino, inactivos=True).values_list("orden", flat=True), default=-1) + 1
        campo = CampoPersonalizado(
            modelo=destino, clave=clave, etiqueta=str(etiqueta).strip(), tipo=tipo, requerido=requerido, orden=orden,
            ayuda=ayuda,
        )  # fmt: skip
        campo.opciones = _opciones_limpias(campo, list(opciones))
        _etiqueta_libre(destino, campo.etiqueta)
        campo.full_clean()
        try:
            with transaction.atomic():
                campo.save()
        except IntegrityError:  # dos altas a la vez con la misma clave: full_clean no vio la otra
            raise ValidationError({"clave": "Ya hay un campo con esa clave en este modelo."}) from None
        registrar(campo, usuario, Evento.CREADO, datos={"modelo": destino, "clave": clave, "tipo": tipo})
    return campo


def _guardar_cambios(campo, usuario, cambios: dict) -> CampoPersonalizado:
    antes = foto(campo, AUDITADOS)
    for nombre, valor in cambios.items():
        setattr(campo, nombre, valor)
    campo.full_clean()
    campo.save()
    registrar(campo, usuario, Evento.CAMPO, cambios_entre(antes, campo, AUDITADOS))
    return campo


def editar(campo: CampoPersonalizado, usuario, **cambios) -> CampoPersonalizado:
    """Cambia lo editable. La clave, el modelo y el tipo no cambian; quitar una opción la retira sin tocar los valores."""
    for nombre in cambios.keys() - EDITABLES:
        mensaje = "No cambia tras crearse." if nombre in INMUTABLES else "No se edita por aquí."
        raise ValidationError({nombre: mensaje})
    with transaction.atomic():
        campo = CampoPersonalizado.objects.select_for_update().get(pk=campo.pk)
        if "etiqueta" in cambios:
            cambios["etiqueta"] = str(cambios["etiqueta"]).strip()
            _etiqueta_libre(campo.modelo, cambios["etiqueta"], campo.pk)
        if "opciones" in cambios:
            cambios["opciones"] = _opciones_limpias(campo, cambios["opciones"])
        return _guardar_cambios(campo, usuario, cambios)


def desactivar(campo: CampoPersonalizado, usuario) -> CampoPersonalizado:
    """Deja de pedirse y de aceptar escrituras. Los valores se quedan en cada registro."""
    with transaction.atomic():
        campo = CampoPersonalizado.objects.select_for_update().get(pk=campo.pk)
        return _guardar_cambios(campo, usuario, {"activo": False})


def activar(campo: CampoPersonalizado, usuario) -> CampoPersonalizado:
    """Vuelve a pedirse; los valores que ya tenía cada registro reaparecen."""
    with transaction.atomic():
        campo = CampoPersonalizado.objects.select_for_update().get(pk=campo.pk)
        return _guardar_cambios(campo, usuario, {"activo": True})


def crudos(objeto) -> dict:
    """{clave: valor guardado} de todo lo que el registro tiene en `extra` con el prefijo de los campos."""
    extra = objeto.extra if isinstance(objeto.extra, dict) else {}
    return {k.removeprefix(PREFIJO): v for k, v in extra.items() if k.startswith(PREFIJO)}


def valores_de(objeto, *, inactivos: bool = False) -> dict:
    """{clave: valor de Python} de los campos del registro; lo que no tiene valor viene en None."""
    registro.exigir(type(objeto))
    guardados = crudos(objeto)
    return {c.clave: tipos.a_python(c, guardados.get(c.clave)) for c in definiciones(type(objeto), inactivos=inactivos)}


def resumen(campo: CampoPersonalizado) -> dict:
    """La definición, como la necesita quien pinta el campo o lo llena."""
    return {
        "id": campo.pk,
        "modelo": campo.modelo,
        "clave": campo.clave,
        "etiqueta": campo.etiqueta,
        "tipo": campo.tipo,
        "opciones": campo.opciones,
        "requerido": campo.requerido,
        "orden": campo.orden,
        "activo": campo.activo,
        "ayuda": campo.ayuda,
    }


def ficha(objeto, *, inactivos: bool = False) -> dict:
    """Los campos del registro con su definición, su valor JSON y su texto; `faltan` son los requeridos sin valor."""
    registro.exigir(type(objeto))
    guardados = crudos(objeto)
    nombre_de = tipos.nombres_de_usuarios()
    campos = []
    for campo in definiciones(type(objeto), inactivos=inactivos):
        guardado = guardados.get(campo.clave)
        campos.append({**resumen(campo), "valor": guardado, "texto": tipos.texto(campo, guardado, nombre_de)})
    faltan = [c["clave"] for c in campos if c["requerido"] and c["activo"] and c["valor"] is None]
    return {"campos": campos, "faltan": faltan}


def validar(modelo, valores: dict, *, objeto=None, completo: bool = False, definidos: dict | None = None) -> dict:
    """{clave: valor JSON o None} de lo que llega, sin guardar, o ValidationError por clave con todos los errores.

    Un campo desactivado no acepta valor nuevo. Con `completo` (alta) también falla un requerido que no viene y el
    registro no tiene; sin él, solo lo que viene: un agente puede llenar un campo sin tocar los demás."""
    registro.exigir(modelo)
    if definidos is None:
        definidos = {c.clave: c for c in definiciones(modelo, inactivos=True)}
    anteriores = crudos(objeto) if objeto is not None else {}
    limpios, errores = {}, {}
    for clave, valor in valores.items():
        campo = definidos.get(clave)
        if campo is None:
            errores[clave] = ["Ese campo no existe en este modelo."]
            continue
        try:
            limpio = tipos.convertir(campo, valor, anterior=anteriores.get(clave))
        except ValidationError as error:
            errores[clave] = error.messages
            continue
        if not campo.activo and limpio != anteriores.get(clave):
            errores[clave] = ["Este campo está desactivado."]
            continue
        limpios[clave] = limpio
    if completo:
        for clave, campo in definidos.items():
            if campo.activo and campo.requerido and clave not in valores and anteriores.get(clave) is None:
                errores[clave] = ["Este campo es obligatorio."]
    if errores:
        raise ValidationError(errores)
    return limpios


def _para_guardar(modelo) -> list[str]:
    """`extra` y los auto_now: una lista por «actualizado» no debe perder el cambio de un campo personalizado."""
    return ["extra", *(f.name for f in modelo._meta.concrete_fields if getattr(f, "auto_now", False))]


def escribir_valores(objeto, usuario, valores: dict, *, completo: bool = False, definidos: dict | None = None) -> dict:
    """Guarda los valores en `extra` y deja en la bitácora los que cambiaron. Vacío quita el valor. Devuelve
    {clave: [antes, después]} en JSON; vacío si nada cambió."""
    modelo = type(objeto)
    registro.exigir(modelo)
    if objeto.pk is None:
        raise ValueError("Guarda el registro antes de escribir sus campos.")
    if definidos is None:
        definidos = {c.clave: c for c in definiciones(modelo, inactivos=True)}
    with transaction.atomic(using=objeto._state.db):
        # Se relee con candado: dos personas con campos distintos reescriben el mismo JSON, y la segunda pisaría a la
        # primera con su copia vieja.
        extra = modelo._base_manager.using(objeto._state.db).select_for_update().values_list("extra", flat=True)
        objeto.extra = dict(extra.get(pk=objeto.pk) or {})
        anteriores = crudos(objeto)
        limpios = validar(modelo, valores, objeto=objeto, completo=completo, definidos=definidos)
        cambios = {c: [anteriores.get(c), v] for c, v in limpios.items() if anteriores.get(c) != v}
        if not cambios:
            return {}
        for clave, (_, despues) in cambios.items():
            if despues is None:
                objeto.extra.pop(f"{PREFIJO}{clave}", None)
            else:
                objeto.extra[f"{PREFIJO}{clave}"] = despues
        objeto.save(update_fields=_para_guardar(modelo))
        nombre_de = tipos.nombres_de_usuarios()
        legibles = {
            definidos[c].etiqueta: [tipos.texto(definidos[c], a, nombre_de), tipos.texto(definidos[c], d, nombre_de)]
            for c, (a, d) in cambios.items()
        }
        crudo = {c: {"antes": a, "despues": d} for c, (a, d) in cambios.items()}
        registrar(objeto, usuario, Evento.CAMPO, legibles, datos={"campos_personalizados": crudo})
    return cambios


def filtrar(consulta, clave: str, valor):
    """Los registros de la consulta cuyo campo vale `valor`; vacío (None, ""): los que no tienen valor. En opción
    múltiple, los que incluyen la opción, o todas si son varias. Un campo desactivado o una opción retirada se pueden
    filtrar: sus valores siguen ahí. Clave desconocida, o valor que no es del tipo: ValidationError."""
    modelo = consulta.model
    registro.exigir(modelo)
    campo = definiciones(modelo, inactivos=True).filter(clave=clave).first()
    if campo is None:
        raise ValidationError({clave: "Ese campo no existe en este modelo."})
    ruta = f"extra__{campo.llave}"
    limpio = tipos.convertir(campo, valor, vigente=False)
    if limpio is None:
        return consulta.filter(**{f"{ruta}__isnull": True})
    if campo.tipo == Tipo.OPCION_MULTIPLE:
        # `contains` de JSONField no existe en SQLite. El texto del arreglo sí se puede buscar igual en las dos bases:
        # con comillas no empata a medias, y VALOR_DE_OPCION garantiza que ningún valor lleva escapes JSON.
        consulta = consulta.alias(_campo_texto=KT(ruta))
        for opcion in limpio:
            consulta = consulta.filter(_campo_texto__contains=f'"{opcion}"')
        return consulta
    return consulta.filter(**{ruta: limpio})
