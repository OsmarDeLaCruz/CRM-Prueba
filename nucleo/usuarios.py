"""Lo de COEBSA sobre una cuenta: su ficha (teléfono y empresas asignadas) y su eliminación.

La regla del sistema es que nada con historia se borra: una cuenta que ya hizo algo se desactiva. Eliminar queda para
la cuenta dada de alta por error, la que no tiene nada a su nombre; `eliminar` lo comprueba recorriendo todo lo que
apunta a ella, no una lista de tablas que habría que mantener al día.
"""

from django.contrib.admin.utils import NestedObjects
from django.contrib.auth import get_user_model
from django.db import router, transaction
from djangom.auditoria import Evento, registrar
from djangom.web.models import ContrasenaTemporal

from .empresa import olvidar_empresas
from .models import AjustePermisos, FichaUsuario


class NoSeElimina(Exception):
    """La cuenta no se puede eliminar; el mensaje dice por qué y qué hacer."""


def ficha_de(usuario) -> FichaUsuario | None:
    try:
        return usuario.ficha_coebsa
    except FichaUsuario.DoesNotExist:
        return None


def guardar_ficha(usuario, telefono: str, razones, por) -> FichaUsuario:
    """Teléfono y empresas asignadas de la cuenta; `razones` vacío es «todas». Queda en la bitácora."""
    telefono = (telefono or "").strip()
    razones = list(razones or [])
    with transaction.atomic():
        ficha, nueva = FichaUsuario.objects.get_or_create(usuario=usuario)
        antes = sorted(r.nombre_corto for r in ficha.razones.all())
        despues = sorted(r.nombre_corto for r in razones)
        cambios = {}
        if ficha.telefono != telefono:
            cambios["telefono"] = [ficha.telefono, telefono]
            ficha.telefono = telefono
            ficha.save(update_fields=["telefono", "actualizado"])
        if antes != despues:
            cambios["razones"] = [", ".join(antes) or "Todas", ", ".join(despues) or "Todas"]
            ficha.razones.set(razones)
        if cambios and not (nueva and not telefono and not razones):
            registrar(ficha, por, Evento.CAMPO, cambios)
    olvidar_empresas(usuario)
    return ficha


def _propio_de_la_cuenta() -> set:
    """Lo que nace con la cuenta y se va con ella sin ser historia de nadie."""
    modelo = get_user_model()
    return {modelo, modelo.groups.through, modelo.user_permissions.through, FichaUsuario, FichaUsuario.razones.through,
            AjustePermisos, ContrasenaTemporal}  # fmt: skip


def rastro_de(usuario) -> list[str]:
    """Los nombres de lo que quedaría huérfano o se borraría al eliminar la cuenta: documentos, movimientos, bitácora.
    Vacío si la cuenta no dejó rastro."""
    colector = NestedObjects(using=router.db_for_write(type(usuario)))
    colector.collect([usuario])
    propio = _propio_de_la_cuenta()
    rastro = {m._meta.verbose_name_plural for m in colector.model_objs if m not in propio}
    rastro |= {m._meta.verbose_name_plural for m in {type(o) for o in colector.protected}}
    # Lo que no se borraría pero perdería a su autor (vendedor de una venta, responsable de un cliente…).
    for (campo, _valor), grupos in colector.field_updates.items():
        if any(grupos):
            rastro.add(campo.model._meta.verbose_name_plural)
    return sorted(str(nombre) for nombre in rastro)


def eliminar(usuario, por) -> None:
    """Elimina la cuenta si no tiene nada a su nombre. Si lo tiene, NoSeElimina: se desactiva."""
    if usuario.pk == por.pk:
        raise NoSeElimina("No puedes eliminar tu propia cuenta.")
    with transaction.atomic():
        usuario = get_user_model().objects.select_for_update().get(pk=usuario.pk)
        rastro = rastro_de(usuario)
        if rastro:
            raise NoSeElimina(
                f"La cuenta de {usuario.get_full_name() or usuario.username} tiene historia ({', '.join(rastro[:4])}"
                f"{'…' if len(rastro) > 4 else ''}): no se elimina, se desactiva."
            )
        usuario.delete()
