"""Paridad: lo que hace una persona en la UI lo puede hacer un agente. Lo usan las pruebas de cada módulo.

    huecos(servicios, SIN_ACCION)              # funciones de servicios.py sin acción ni motivo escrito
    escrituras_directas(vistas, servicios)     # vistas que escriben llamando al servicio sin pasar por el ejecutor
    formularios_que_escriben(forms, servicios) # métodos de un formulario (save) que escriben sin el ejecutor

`SIN_ACCION` vive en el `acciones.py` del módulo: {"recalcular": "interna: la llama guardar_borrador"}. Cada entrada
lleva su porqué; una función nueva de servicios.py sin acción hace fallar la prueba hasta que se decida.
"""

import ast
import inspect
from pathlib import Path
from types import ModuleType

from . import registro


def funciones_publicas(modulo: ModuleType) -> dict[str, object]:
    """Las funciones públicas del módulo, incluidas las que re-exporta desde su propio paquete (compras re-exporta
    facturas.py), sin las que importa de afuera (timezone.now)."""
    paquete = modulo.__name__.rpartition(".")[0]
    return {
        nombre: funcion
        for nombre, funcion in inspect.getmembers(modulo, inspect.isfunction)
        if not nombre.startswith("_") and (funcion.__module__ or "").startswith(paquete + ".")
    }


def huecos(modulo: ModuleType, sin_accion: dict[str, str] | None = None) -> list[str]:
    sin_accion = sin_accion or {}
    vacias = [n for n, motivo in sin_accion.items() if not str(motivo).strip()]
    if vacias:
        raise ValueError(f"SIN_ACCION sin motivo: {vacias}.")
    cubiertas = {a.servicio for a in registro.todas() if a.servicio is not None}
    return sorted(
        nombre
        for nombre, funcion in funciones_publicas(modulo).items()
        if funcion not in cubiertas and nombre not in sin_accion
    )


def escrituras_directas(archivo_vistas: str | Path, modulo_servicios: ModuleType) -> list[str]:
    """«archivo:línea servicios.enviar» por cada referencia, en las vistas, a un servicio que tiene acción de
    escritura: esa vista debe llamar a acciones.ejecutar. Lee `servicios.x` y `from .servicios import x`, y también
    `form.save()` (un nombre con «form»): el save de un ModelForm escribe sin pasar por el ejecutor."""
    publicas = set(funciones_publicas(modulo_servicios).values())
    escrituras = {a.servicio.__name__ for a in registro.todas() if a.servicio in publicas and not a.lee}
    ruta = Path(archivo_vistas)
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    ultimo = modulo_servicios.__name__.rpartition(".")[2]
    alias_modulo, alias_funcion = set(), {}
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.ImportFrom):
            origen = nodo.module or ""
            for nombre in nodo.names:
                if nombre.name == ultimo and (origen == "" or modulo_servicios.__name__.startswith(origen)):
                    alias_modulo.add(nombre.asname or nombre.name)
                elif origen == ultimo or origen.endswith("." + ultimo) or origen == modulo_servicios.__name__:
                    alias_funcion[nombre.asname or nombre.name] = nombre.name
    hallados = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Attribute) and isinstance(nodo.value, ast.Name) and nodo.value.id in alias_modulo:
            if nodo.attr in escrituras:
                hallados.append(f"{ruta.name}:{nodo.lineno} {nodo.value.id}.{nodo.attr}")
        elif isinstance(nodo, ast.Name) and isinstance(nodo.ctx, ast.Load) and alias_funcion.get(nodo.id) in escrituras:
            hallados.append(f"{ruta.name}:{nodo.lineno} {nodo.id}")
        elif (
            isinstance(nodo, ast.Call)
            and isinstance(nodo.func, ast.Attribute)
            and isinstance(nodo.func.value, ast.Name)
            and "form" in nodo.func.value.id.lower()
            and nodo.func.attr in ("save", "save_m2m")
            and _escribe(nodo)
        ):
            hallados.append(f"{ruta.name}:{nodo.lineno} {nodo.func.value.id}.{nodo.func.attr}")
    return sorted(hallados)


# Métodos que escriben en la base: `.save()`/`.delete()` sobre lo que sea y, colgados de un `.objects`, los de queryset.
ESCRIBE_SIEMPRE = {"save", "delete", "save_m2m", "_save_m2m"}
ESCRIBE_EN_QUERYSET = {"create", "update", "delete", "bulk_create", "bulk_update", "get_or_create", "update_or_create"}


def _cuelga_de_objects(nodo: ast.AST) -> bool:
    while isinstance(nodo, ast.Call | ast.Attribute):
        nodo = nodo.func if isinstance(nodo, ast.Call) else nodo.value
        if isinstance(nodo, ast.Attribute) and nodo.attr == "objects":
            return True
    return False


def _escribe(llamada: ast.Call) -> bool:
    funcion = llamada.func
    if not isinstance(funcion, ast.Attribute):
        return False
    if funcion.attr in ESCRIBE_SIEMPRE:
        # ModelForm.save(commit=False) arma el objeto sin guardarlo: quien guarda es el ejecutor.
        return not any(
            k.arg == "commit" and isinstance(k.value, ast.Constant) and k.value.value is False for k in llamada.keywords
        )
    return funcion.attr in ESCRIBE_EN_QUERYSET and _cuelga_de_objects(funcion.value)


def _pasa_por_ejecutor(metodo: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Call)
        and (getattr(n.func, "attr", None) or getattr(n.func, "id", None)) in ("ejecutar", "lote")
        for n in ast.walk(metodo)
    )


def formularios_que_escriben(archivo_forms: str | Path, modulo_servicios: ModuleType | None = None) -> list[str]:
    """«forms.py:línea Clase.metodo» por cada método de una clase del archivo que escribe en la base (save, create,
    update, delete) sin pasar por acciones.ejecutar, y las referencias a servicios con acción de escritura (como
    `escrituras_directas`). Un formulario valida; la escritura la hace la acción, para que un agente pueda hacerla.

    shortcut: lee el árbol del archivo, no sigue funciones auxiliares de otro módulo que el método llame. Mejorarlo
    si un formulario delega su guardado fuera del archivo."""
    ruta = Path(archivo_forms)
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    hallados = []
    for clase in (n for n in ast.walk(arbol) if isinstance(n, ast.ClassDef)):
        for metodo in clase.body:
            if not isinstance(metodo, ast.FunctionDef | ast.AsyncFunctionDef) or _pasa_por_ejecutor(metodo):
                continue
            for nodo in ast.walk(metodo):
                if isinstance(nodo, ast.Call) and _escribe(nodo):
                    hallados.append(f"{ruta.name}:{nodo.lineno} {clase.name}.{metodo.name}")
    if modulo_servicios is not None:
        hallados += escrituras_directas(ruta, modulo_servicios)
    return sorted(set(hallados))
