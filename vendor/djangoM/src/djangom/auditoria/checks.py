"""System check: un modelo auditado no se edita desde el admin de Django.

Un alta, cambio o borrado en el admin no pasa por `servicios.py` y no deja registro en la bitácora (T3-08; hatch-crm
749b757 y af5069b: las transcripciones se corregían en el admin y el historial no se enteraba). Auditado es todo
modelo que hereda de `Auditado` o que aparece en `DJANGOM["AUDITORIA_MODELOS"]`. Su ModelAdmin debe negar
`has_add_permission`, `has_change_permission` y `has_delete_permission` (patrón en djangom/comisiones/admin.py).
Un caso consciente se silencia con `SILENCED_SYSTEM_CHECKS = ["djangom_auditoria.W001"]`.
"""

from django.apps import apps
from django.core import checks

from djangom.conf import ajuste


class _Todopoderoso:
    """Lo que el admin de fábrica deja hacer a un superusuario activo: si el ModelAdmin no lo niega, se puede."""

    is_active = is_staff = is_superuser = is_authenticated = True
    pk = id = None

    def has_perm(self, *args, **kwargs):
        return True

    def has_module_perms(self, *args, **kwargs):
        return True


class _Peticion:
    method = "GET"
    GET = POST = {}  # noqa: RUF012 - solo se leen
    user = _Todopoderoso()


def _auditados() -> set:
    from .bitacora import Auditado

    modelos = {m for m in apps.get_models() if issubclass(m, Auditado)}
    for etiqueta in ajuste("AUDITORIA_MODELOS", None) or {}:
        try:
            modelos.add(apps.get_model(etiqueta))
        except (LookupError, ValueError):
            pass  # una etiqueta mal escrita la reporta verificar_produccion, no este check
    return modelos


def _edita(modelo_admin) -> list[str]:
    peticion = _Peticion()
    pruebas = {
        "alta": lambda: modelo_admin.has_add_permission(peticion),
        "cambio": lambda: modelo_admin.has_change_permission(peticion),
        "borrado": lambda: modelo_admin.has_delete_permission(peticion),
    }
    permitidas = []
    for nombre, prueba in pruebas.items():
        try:
            if prueba():
                permitidas.append(nombre)
        except Exception:  # noqa: BLE001 - un permiso que necesita una petición real no prueba que la niegue
            permitidas.append(nombre)
    return permitidas


def revisar_admin(app_configs=None, **kwargs) -> list[checks.CheckMessage]:
    if not apps.is_installed("django.contrib.admin"):
        return []
    from django.contrib.admin.sites import all_sites

    auditados = _auditados()
    avisos = []
    for sitio in all_sites:
        for modelo, modelo_admin in sitio._registry.items():
            if modelo not in auditados:
                continue
            permitidas = _edita(modelo_admin)
            if permitidas:
                avisos.append(checks.Warning(
                    f"{modelo._meta.label} es auditado y el admin «{sitio.name}» permite {', '.join(permitidas)}: "
                    "ese cambio no pasa por el servicio y no deja bitácora.",
                    hint="Niega has_add_permission, has_change_permission y has_delete_permission en su ModelAdmin "
                    "(ver djangom/comisiones/admin.py).",
                    obj=type(modelo_admin), id="djangom_auditoria.W001",
                ))  # fmt: skip
    return avisos
