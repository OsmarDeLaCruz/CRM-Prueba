"""Consultas de contactos que comparten la pantalla y las acciones: el listado con sus filtros, la búsqueda del
autocompletar y los candidatos a fusionar. Viven aparte para que vistas.py y acciones.py devuelvan lo mismo sin que una
arme un request falso para llamar a la otra.
"""

from django.contrib.auth import get_user_model

from djangom import permisos
from djangom.texto import buscar

from .duplicados import posibles_duplicados
from .models import Contacto

# Columnas generadas con el texto ya normalizado (models.py): la búsqueda no recalcula nada por fila.
CAMPOS_BUSQUEDA = ["busqueda", "personas__busqueda"]
CAMPOS_TELEFONO = ["telefono", "personas__telefono"]
ESTADOS = {"activos": "Activos", "archivados": "Archivados", "todos": "Todos"}
ROLES = {"cliente": "Clientes", "proveedor": "Proveedores"}
TIPOS_BUSQUEDA = {"cliente": "es_cliente", "proveedor": "es_proveedor"}
LIMITE_BUSQUEDA = 20
LIMITE_CANDIDATOS = 20


def visibles(usuario):
    return permisos.visibles(usuario, Contacto)


def listar(usuario, f: dict):
    """El listado con los filtros ya limpios (q, tipo, rol, etiqueta, responsable, estado), ordenado por nombre."""
    qs = visibles(usuario).select_related("responsable").prefetch_related("etiquetas")
    if f["estado"] != "todos":
        qs = qs.filter(activo=f["estado"] == "activos")
    if f["tipo"]:
        qs = qs.filter(tipo=f["tipo"])
    if f["rol"]:
        qs = qs.filter(**{f"es_{f['rol']}": True})
    if f["etiqueta"]:
        qs = qs.filter(etiquetas=f["etiqueta"])
    if f["responsable"] == "yo":
        qs = qs.filter(responsable=usuario)
    elif f["responsable"] == "sin":
        qs = qs.filter(responsable__isnull=True)
    elif f["responsable"]:
        qs = qs.filter(responsable=f["responsable"])
    if f["q"]:
        # Las personas de contacto van por subconsulta (texto.buscar): la empresa no se repite y no hace falta DISTINCT.
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA, campos_telefono=CAMPOS_TELEFONO)
    return qs.order_by("nombre", "pk")


def responsables_en_uso(usuario):
    """Quienes aparecen como responsables en lo que el usuario ve (no toda la tabla de usuarios)."""
    ids = visibles(usuario).exclude(responsable=None).values("responsable")
    return get_user_model().objects.filter(pk__in=ids).order_by("first_name", "last_name", "username")


def buscar_activos(usuario, q: str, tipo: str = "") -> tuple[list[Contacto], bool]:
    """(contactos, hay_mas) para autocompletar: solo activos, con el alcance del usuario y, con `tipo` cliente o
    proveedor, solo esos."""
    qs = visibles(usuario).filter(activo=True)
    if tipo in TIPOS_BUSQUEDA:
        qs = qs.filter(**{TIPOS_BUSQUEDA[tipo]: True})
    qs = buscar(qs, q, CAMPOS_BUSQUEDA, campos_telefono=CAMPOS_TELEFONO)
    encontrados = list(qs.order_by("nombre", "pk")[: LIMITE_BUSQUEDA + 1])
    return encontrados[:LIMITE_BUSQUEDA], len(encontrados) > LIMITE_BUSQUEDA


def datos_para_duplicados(contacto: Contacto) -> dict:
    """Lo que posibles_duplicados compara de un contacto que ya existe, con los teléfonos y correos de sus personas."""
    datos = {
        c: getattr(contacto, c)
        for c in ("tipo", "nombre", "nombre_comercial", "razon_social", "rfc", "telefono", "correo")
    }
    datos["telefonos"] = list(contacto.personas.values_list("telefono", flat=True))
    datos["correos"] = list(contacto.personas.values_list("correo", flat=True))
    return datos


def candidatos(usuario, contacto: Contacto, q: str = "") -> list[tuple[Contacto, str]]:
    """Para fusionar: primero los posibles duplicados (con su motivo); con búsqueda, también lo que encuentre."""
    lista = [
        (d.contacto, d.texto_motivos)
        for d in posibles_duplicados(datos_para_duplicados(contacto), excluir=contacto, usuario=usuario)
    ]
    if q:
        vistos = {c.pk for c, _ in lista}
        encontrados = buscar(
            visibles(usuario).exclude(pk=contacto.pk), q, CAMPOS_BUSQUEDA, campos_telefono=CAMPOS_TELEFONO
        )
        lista += [(c, "") for c in encontrados.order_by("nombre")[:LIMITE_CANDIDATOS] if c.pk not in vistos]
    return lista
