"""Esqueleto de un CRM nuevo que ya usa djangom: lo que genera `manage.py djangom_nuevo_crm`.

Nació de CRM que reimplementaban lo que djangom ya traía y repetían sus bugs (comedores 9429ce1: fecha extrema que
daba 500, perfil incompleto que abría todos los clientes, folios fijos que rompían la demo al día siguiente).
Arrancar de aquí deja cableados desde el primer commit periodo, permisos, folios, hoja, despliegue, el middleware de
djangom.web, /cuenta/ y /media/ con `servir_media`.

Las plantillas viven en `esqueleto/` (`$paquete`, `$version`... de string.Template); `proyecto/` se renombra al
paquete de settings. Las llaves de DJANGOM y los middleware de las apps extra salen de su AppConfig
(`djangom_requiere`, `djangom_middleware`), lo mismo que lee `djangom_check`.
"""

import keyword
import re
from importlib import util
from pathlib import Path
from string import Template

from django.apps import AppConfig

ESQUELETO = Path(__file__).parent / "esqueleto"
APPS_BASE = (
    "djangom.ui",
    "djangom.web",
    "djangom.acciones",  # «Mi cuenta» de djangom.web guarda por acciones (check djangom_web.E001)
    "djangom.periodo",
    "djangom.permisos",
    "djangom.folios",
    "djangom.hoja",
    "djangom.despliegue",
)
# Los de djangom.web ya van escritos en settings.py.tpl.
MIDDLEWARE_BASE = frozenset(AppConfig.create("djangom.web").djangom_middleware)
# Llaves requeridas con un valor seguro de arranque; las demás quedan en None para que djangom_check las pida.
CERRADAS = {
    "ACCIONES_AGENTES": ("{}", "cerrado: ningún agente actúa hasta declarar su alcance (djangom.acciones.alcance)"),
}
VERSION = re.compile(r"^v\d+\.\d+\.\d+$")
ARCHIVOS = {
    "manage.py.tpl": "manage.py",
    "pyproject.toml.tpl": "pyproject.toml",
    "AGENTS.md.tpl": "AGENTS.md",
    "gitignore.tpl": ".gitignore",
    "proyecto/settings.py.tpl": "{paquete}/settings.py",
    "proyecto/urls.py.tpl": "{paquete}/urls.py",
    "proyecto/wsgi.py.tpl": "{paquete}/wsgi.py",
    "proyecto/asgi.py.tpl": "{paquete}/asgi.py",
}


class EsqueletoInvalido(ValueError):
    pass


def validar(destino: Path, version: str, paquete: str) -> None:
    if not VERSION.match(version):
        raise EsqueletoInvalido(f"Versión «{version}»: se fija por etiqueta, con la forma v0.9.0.")
    if not paquete.isidentifier() or keyword.iskeyword(paquete) or paquete != paquete.lower():
        raise EsqueletoInvalido(f"Paquete «{paquete}»: un identificador de Python en minúsculas.")
    if util.find_spec(paquete) is not None:
        raise EsqueletoInvalido(f"Paquete «{paquete}»: choca con un módulo que ya existe; usa otro nombre.")
    if destino.exists() and (not destino.is_dir() or any(destino.iterdir())):
        raise EsqueletoInvalido(f"{destino} ya existe y no está vacío: no se sobrescribe nada.")


def _nombre(destino: Path) -> str:
    return re.sub(r"[^a-z0-9]+", "-", destino.resolve().name.lower()).strip("-") or "crm"


def _requisitos(apps: list[str]) -> tuple[dict, list[str]]:
    llaves, middleware = {}, []
    for nombre in apps:
        config = AppConfig.create(nombre)
        llaves.update(getattr(config, "djangom_requiere", {}))
        for clase in getattr(config, "djangom_middleware", ()):
            if clase not in MIDDLEWARE_BASE and clase not in middleware:
                middleware.append(clase)
    return llaves, middleware


def _llave(llave: str, motivo: str) -> str:
    valor, nota = CERRADAS.get(llave, ("None", f"PROYECTO: {motivo}"))
    return f"    {llave!r}: {valor},  # {nota}\n"


def generar(destino: Path | str, version: str, paquete: str = "crm", apps_extra: list[str] | None = None) -> list[Path]:
    """Escribe el esqueleto en `destino` (que no existe o está vacío) y devuelve los archivos creados."""
    destino = Path(destino)
    validar(destino, version, paquete)
    extra = [a for a in dict.fromkeys(apps_extra or []) if a not in APPS_BASE]
    llaves, middleware = _requisitos([*APPS_BASE, *extra])
    valores = {
        "paquete": paquete,
        "version": version,
        "nombre": _nombre(destino),
        "apps_extra": "".join(f'    "{a}",\n' for a in extra),
        "middleware_extra": "".join(f'    "{m}",\n' for m in middleware),
        "djangom_llaves": "".join(_llave(llave, motivo) for llave, motivo in llaves.items()),
    }
    creados = []
    for origen, ruta in ARCHIVOS.items():
        archivo = destino / ruta.format(paquete=paquete)
        archivo.parent.mkdir(parents=True, exist_ok=True)
        archivo.write_text(Template((ESQUELETO / origen).read_text()).substitute(valores))
        creados.append(archivo)
    (destino / paquete / "__init__.py").write_text("")
    (destino / "manage.py").chmod(0o755)
    (destino / ".agents" / "memories").mkdir(parents=True)
    (destino / "CLAUDE.md").symlink_to("AGENTS.md")
    return [*creados, destino / paquete / "__init__.py", destino / "CLAUDE.md"]
