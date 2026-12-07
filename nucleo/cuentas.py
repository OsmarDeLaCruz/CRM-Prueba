"""Cuentas de usuario para llevarlas de una base a otra (la del VPS a la de producción) sin tocar las contraseñas.

    manage.py exportar_cuentas cuentas.json        # en la base de origen
    manage.py importar_cuentas cuentas.json        # en la base de destino (--simular para ver qué haría)

Cada cuenta lleva su contraseña ya cifrada (nadie debe restablecerla), su rol (el grupo), los permisos que se le
sumaron, su ficha (empresas asignadas por prefijo, no por id: los ids cambian de una base a otra), los ajustes de
permisos y su alta como autorizador de compras. Una cuenta que ya existe en el destino (mismo usuario) no se toca.
Las cuentas del portal (ligadas a un cliente) y las contraseñas temporales no se llevan: dependen de datos de la base
de origen.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.utils.dateparse import parse_datetime

from abasto.models import Autorizador
from nucleo.models import AjustePermisos, FichaUsuario, RazonSocial

CAMPOS = ("username", "password", "first_name", "last_name", "email", "is_active", "is_staff", "is_superuser")
FECHAS = ("last_login", "date_joined")
VERSION = 1


def exportar() -> dict:
    cuentas = []
    for u in get_user_model().objects.order_by("pk").prefetch_related("groups", "user_permissions__content_type"):
        cuenta = {c: getattr(u, c) for c in CAMPOS}
        cuenta |= {c: getattr(u, c).isoformat() if getattr(u, c) else None for c in FECHAS}
        cuenta["grupos"] = sorted(g.name for g in u.groups.all())
        cuenta["permisos"] = sorted(f"{p.content_type.app_label}.{p.codename}" for p in u.user_permissions.all())
        ficha = FichaUsuario.objects.filter(usuario=u).first()
        cuenta["ficha"] = None if ficha is None else {
            "telefono": ficha.telefono, "color_fondo": ficha.color_fondo, "barra_fija": ficha.barra_fija,
            "razones": sorted(ficha.razones.values_list("prefijo_folios", flat=True)),
        }  # fmt: skip
        ajuste = AjustePermisos.objects.filter(usuario=u).first()
        cuenta["ajuste_permisos"] = None if ajuste is None else {"modulos": ajuste.modulos, "banderas": ajuste.banderas}
        autorizador = Autorizador.objects.filter(usuario=u).first()
        cuenta["autorizador"] = None if autorizador is None else {
            "monto_maximo": str(autorizador.monto_maximo) if autorizador.monto_maximo is not None else None,
            "activo": autorizador.activo,
        }  # fmt: skip
        cuentas.append(cuenta)
    return {"version": VERSION, "cuentas": cuentas}


def cargar(datos: dict, *, simular: bool = False) -> dict:
    """Crea las cuentas que faltan. Devuelve {"creadas": [...], "existentes": [...], "avisos": [...]}."""
    if datos.get("version") != VERSION:
        raise ValueError(f"Versión de cuentas desconocida: {datos.get('version')!r}.")
    User = get_user_model()
    informe = {"creadas": [], "existentes": [], "avisos": []}
    with transaction.atomic():
        for c in datos["cuentas"]:
            if User.objects.filter(username=c["username"]).exists():
                informe["existentes"].append(c["username"])
                continue
            usuario = User(**{k: c[k] for k in CAMPOS}, **{k: parse_datetime(c[k]) if c.get(k) else None for k in FECHAS})
            usuario.save()
            _grupos_y_permisos(usuario, c, informe)
            _ficha(usuario, c, informe)
            informe["creadas"].append(c["username"])
        if simular:
            transaction.set_rollback(True)
    return informe


def _grupos_y_permisos(usuario, cuenta: dict, informe: dict) -> None:
    for nombre in cuenta["grupos"]:
        grupo = Group.objects.filter(name=nombre).first()
        if grupo is None:
            informe["avisos"].append(f"{usuario.username}: el rol «{nombre}» no existe en esta base; sin rol.")
            continue
        usuario.groups.add(grupo)
    for clave in cuenta["permisos"]:
        app, _, codename = clave.partition(".")
        permiso = Permission.objects.filter(content_type__app_label=app, codename=codename).first()
        if permiso is None:
            informe["avisos"].append(f"{usuario.username}: el permiso {clave} no existe en esta base; se omite.")
            continue
        usuario.user_permissions.add(permiso)


def _ficha(usuario, cuenta: dict, informe: dict) -> None:
    if cuenta.get("ficha"):
        f = cuenta["ficha"]
        ficha = FichaUsuario.objects.create(usuario=usuario, telefono=f["telefono"], color_fondo=f["color_fondo"],
                                            barra_fija=f["barra_fija"])  # fmt: skip
        for prefijo in f["razones"]:
            razon = RazonSocial.objects.filter(prefijo_folios=prefijo).first()
            if razon is None:
                informe["avisos"].append(f"{usuario.username}: la empresa {prefijo} no existe en esta base; no se le asigna.")
                continue
            ficha.razones.add(razon)
    if cuenta.get("ajuste_permisos"):
        AjustePermisos.objects.create(usuario=usuario, **cuenta["ajuste_permisos"])
    if cuenta.get("autorizador"):
        Autorizador.objects.create(usuario=usuario, **cuenta["autorizador"])
