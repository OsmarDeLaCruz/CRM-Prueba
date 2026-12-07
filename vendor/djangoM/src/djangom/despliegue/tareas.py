"""Tareas periódicas de un CRM en un VPS: units y timers de systemd generados desde los settings.

    DJANGOM = {"TAREAS_PERIODICAS": [
        {"nombre": "respaldo", "comando": "respaldar_base", "cuando": "*-*-* 03:00:00 America/Mexico_City"},
        {"nombre": "vencimientos", "comando": "marcar_vencimientos --avisar", "cuando": "*:0/15"},
    ]}

`nombre` da el unit (`<proyecto>-<nombre>.service` y `.timer`); `comando` es un comando de manage.py con sus argumentos;
`cuando` es el OnCalendar de systemd, con zona horaria si hace falta. Cada comando debe ser idempotente: con
`Persistent=true` un tick perdido corre al arrancar, y uno repetido no debe duplicar nada.

Los units salen de Python y no del shell: fina los armaba con un `for` sobre la salida de `--listar`, y el calendario
perdía la zona horaria al partirse por espacios y expandía los `*` como comodines (fina a2982d3).
"""

import re
import shlex

from django.core.exceptions import ImproperlyConfigured
from django.core.management import get_commands

from djangom.conf import ajuste

NOMBRE = re.compile(r"[a-z][a-z0-9-]{0,40}")
# Sin comillas, `$`, `%` ni `;`: ExecStart de systemd los interpreta (especificadores, variables, separador).
ARGUMENTO = re.compile(r"[A-Za-z0-9_./:=,@+-]+")
RUTA = re.compile(r"/[A-Za-z0-9_./-]+")
CALENDARIO = re.compile(r"[A-Za-z0-9_*:/,.~ +-]+")


def tareas(lista=None) -> list[dict]:
    """La lista validada de DJANGOM["TAREAS_PERIODICAS"] ([] si no hay); ImproperlyConfigured con la tarea que falla."""
    lista = ajuste("TAREAS_PERIODICAS", []) if lista is None else lista
    comandos = get_commands()
    vistas, salida = set(), []
    for tarea in lista:
        faltan = {"nombre", "comando", "cuando"} - set(tarea)
        if faltan:
            raise ImproperlyConfigured(f"TAREAS_PERIODICAS: a {tarea!r} le falta {', '.join(sorted(faltan))}.")
        nombre, cuando = str(tarea["nombre"]), str(tarea["cuando"]).strip()
        if not NOMBRE.fullmatch(nombre) or nombre in vistas:
            raise ImproperlyConfigured(
                f"TAREAS_PERIODICAS: nombre «{nombre}» inválido o repetido (minúsculas, dígitos y guiones)."
            )
        argumentos = shlex.split(str(tarea["comando"]))
        if not argumentos or argumentos[0] not in comandos:
            raise ImproperlyConfigured(
                f"TAREAS_PERIODICAS «{nombre}»: «{tarea['comando']}» no es un comando de manage.py."
            )
        if not all(ARGUMENTO.fullmatch(a) for a in argumentos):
            raise ImproperlyConfigured(
                f"TAREAS_PERIODICAS «{nombre}»: argumentos con caracteres que systemd interpreta ({tarea['comando']})."
            )
        if not cuando or not CALENDARIO.fullmatch(cuando):
            raise ImproperlyConfigured(f"TAREAS_PERIODICAS «{nombre}»: calendario inválido «{cuando}».")
        vistas.add(nombre)
        salida.append({"nombre": nombre, "comando": " ".join(argumentos), "cuando": cuando})
    return salida


def servicio(tarea: dict, proyecto: str, raiz: str) -> str:
    """El .service oneshot: mismo usuario, entorno y endurecimiento que el de gunicorn."""
    return (
        "[Unit]\n"
        f"Description={proyecto}: {tarea['nombre']}\n"
        "After=network.target docker.service\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"User={proyecto}\n"
        f"Group={proyecto}\n"
        f"WorkingDirectory={raiz}/app\n"
        f"EnvironmentFile={raiz}/entorno\n"
        f"ExecStart={raiz}/venv/bin/python manage.py {tarea['comando']}\n"
        "NoNewPrivileges=true\n"
        "ProtectSystem=strict\n"
        f"ReadWritePaths={raiz}/datos {raiz}/media\n"
        "PrivateTmp=true\n"
    )


def temporizador(tarea: dict, proyecto: str) -> str:
    return (
        "[Unit]\n"
        f"Description={proyecto}: {tarea['nombre']} ({tarea['cuando']})\n\n"
        "[Timer]\n"
        f"OnCalendar={tarea['cuando']}\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def units(proyecto: str, raiz: str = "", lista=None) -> dict[str, str]:
    """Nombre de archivo → contenido de cada .service y .timer. `raiz` por defecto /srv/<proyecto>."""
    if not NOMBRE.fullmatch(proyecto):
        raise ImproperlyConfigured(f"Proyecto «{proyecto}» inválido: es el usuario del sistema (minúsculas y guiones).")
    raiz = (raiz or f"/srv/{proyecto}").rstrip("/")
    if not RUTA.fullmatch(raiz):
        raise ImproperlyConfigured(f"Raíz «{raiz}» inválida: ruta absoluta sin espacios.")
    archivos = {}
    for tarea in tareas(lista):
        base = f"{proyecto}-{tarea['nombre']}"
        archivos[f"{base}.service"] = servicio(tarea, proyecto, raiz)
        archivos[f"{base}.timer"] = temporizador(tarea, proyecto)
    return archivos
