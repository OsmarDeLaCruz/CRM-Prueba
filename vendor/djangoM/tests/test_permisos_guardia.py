"""Guardia: `de_organizacion` no es un filtro de seguridad.

Auditoría de seguridad run-1, 2026-11-15 (`djangom.pagos.org-membership-bypass-de_organizacion-without-visibles`): sin
organización activa (dos o más activas y un usuario sin membresía en todas, o sin elegir) `de_organizacion` devuelve la
consulta sin tocar; la membresía solo la aplica `permisos.visibles`. Toda lectura en `src/djangom` que pase por
`de_organizacion(` lleva `visibles` en la misma llamada, salvo la lista blanca de abajo, cada una con su porqué.
"""

import ast
from pathlib import Path
from unittest import TestCase

import djangom

RAIZ = Path(djangom.__file__).parent

# (archivo relativo a src/djangom, función que llama): porqué no lleva `visibles` en la llamada.
PERMITIDOS = {
    (
        "uuid_fiscal.py",
        "exigir_libre",
    ): "validación de escritura: busca el UUID repetido en todo, no lista nada al usuario",
    ("compras/facturas.py", "ordenes_abiertas_de"): "facturas de proveedor: alcance pendiente de decisión de producto",
    ("ventas/notas.py", "de_contacto"): "con `usuario` las notas ya pasaron por permisos.visibles en la línea anterior",
    ("pagos/saldos.py", "_abiertos"): "servicio: el `filtrar` del llamador (visibles_de) se aplica justo después",
    ("pagos/saldos.py", "filas_de_caja"): "servicio: movimientos_de_caja lo envuelve en visibles; corte_parcial solo "
    "pregunta si existe algo fuera del alcance de contactos",
    ("produccion/tablero.py", "consulta"): "super().consulta ya aplica permisos.visibles (Tablero.alcance = True)",
}


def _usos():
    """[(archivo, función, línea, texto de la llamada)] de cada `de_organizacion(...)` en src/djangom."""
    for ruta in sorted(RAIZ.rglob("*.py")):
        fuente = ruta.read_text(encoding="utf-8")
        if "de_organizacion(" not in fuente:
            continue
        arbol = ast.parse(fuente)
        relativo = ruta.relative_to(RAIZ).as_posix()
        for funcion in ast.walk(arbol):
            if not isinstance(funcion, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for nodo in ast.walk(funcion):
                if not isinstance(nodo, ast.Call):
                    continue
                nombre = getattr(nodo.func, "id", None) or getattr(nodo.func, "attr", None)
                if nombre == "de_organizacion":
                    yield relativo, funcion.name, nodo.lineno, ast.get_source_segment(fuente, nodo) or ""


class DeOrganizacionConVisiblesTests(TestCase):
    def test_toda_lectura_por_organizacion_pasa_por_visibles(self):
        sueltos, usados = [], set()
        for archivo, funcion, linea, texto in _usos():
            if "visibles" in texto:
                continue
            if (archivo, funcion) in PERMITIDOS:
                usados.add((archivo, funcion))
                continue
            sueltos.append(f"{archivo}:{linea} en {funcion}(): {texto}")
        self.assertEqual(sueltos, [], "de_organizacion sin permisos.visibles: envuélvelo o justifícalo en PERMITIDOS")
        self.assertEqual(set(PERMITIDOS) - usados, set(), "PERMITIDOS con entradas que ya no hacen falta")
