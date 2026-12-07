"""Importar oportunidades desde Excel con djangom.importar: vista previa por fila y columna, y alta por servicios
(auditada, con quien importó y la etapa del alta en la bitácora).

Sin llave: cada fila es una oportunidad nueva (dos con el mismo título y contacto son dos ventas posibles). El
contacto, la etapa, el motivo de pérdida y el responsable se escriben por su nombre y se buscan sin acentos ni
mayúsculas; uno que no existe o que empata con dos es error de su celda, nunca se inventa ni se elige al azar
(Creativo H114). Sin etapa, la de entrada. Una fila puede traer historia: una ganada o perdida con su fecha de
cierre y su fecha de alta; una perdida sin motivo es error.
"""

from collections import defaultdict
from datetime import datetime, time

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Value
from django.db.models.functions import Concat
from django.urls import reverse_lazy
from django.utils import timezone

from djangom.contactos.models import Contacto
from djangom.importar import ErrorDeFila, Importacion
from djangom.importar import columnas as col
from djangom.importar.vistas import VistaImportar
from djangom.permisos.vistas import revisar
from djangom.texto import normalizar

from . import servicios
from .models import Etapa, MotivoPerdida, monedas, origenes


def _indice(pares) -> dict[str, list]:
    indice = defaultdict(list)
    for texto, objeto in pares:
        if texto:
            indice[normalizar(texto)].append(objeto)
    return indice


class ImportarOportunidades(Importacion):
    permiso = "embudo.administrar"
    columnas = [
        col.Texto("titulo", "Oportunidad", encabezados=["Título", "Nombre", "Descripción"], requerida=True,
                  max_largo=200),
        col.Texto("contacto", "Contacto", encabezados=["Cliente", "Empresa", "Prospecto"], requerida=True),
        col.Texto("etapa", "Etapa", encabezados=["Estado", "Fase"]),
        col.Decimal("monto", "Monto", encabezados=["Monto estimado", "Importe", "Valor"], decimales=2, minimo=0),
        col.Texto("moneda", "Moneda", max_largo=3),
        col.Entero("probabilidad", "Probabilidad", encabezados=["Probabilidad %", "%"], minimo=0, maximo=100),
        col.Fecha("cierre_estimado", "Cierre estimado", encabezados=["Fecha estimada", "Cierre"]),
        col.Fecha("fecha_cierre", "Cerrada el", encabezados=["Fecha de cierre"], futura=False),
        col.Texto("motivo_perdida", "Motivo de pérdida", encabezados=["Motivo"]),
        col.Opcion("origen", "Origen", encabezados=["Fuente", "Canal"], opciones=[]),
        col.Texto("responsable", "Responsable", encabezados=["Vendedor", "Usuario"]),
        col.Fecha("creado", "Alta", encabezados=["Fecha de alta", "Creada"], futura=False),
        col.Texto("notas", "Notas", encabezados=["Observaciones", "Comentarios"]),
    ]  # fmt: skip

    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario
        for columna in self.columnas:
            if columna.campo == "origen":
                columna.opciones = origenes()  # el catálogo del proyecto al momento de importar
        self._indices = None

    def indices(self) -> dict:
        """Contactos, etapas, motivos y usuarios por nombre normalizado; se arman una vez por importación."""
        if self._indices is None:
            usuarios = (
                get_user_model()
                .objects.filter(is_active=True)
                .annotate(dm_nombre=Concat("first_name", Value(" "), "last_name"))
            )
            self._indices = {
                "contacto": _indice((c.nombre, c) for c in Contacto.objects.filter(activo=True)),
                "etapa": _indice((e.nombre, e) for e in Etapa.objects.filter(activa=True)),
                "motivo_perdida": _indice((m.nombre, m) for m in MotivoPerdida.objects.all()),
                "responsable": _indice(
                    [(u.get_username(), u) for u in usuarios] + [(u.dm_nombre.strip(), u) for u in usuarios]
                ),
            }
        return self._indices

    def _buscar(self, campo: str, texto: str, que: str):
        encontrados = {o.pk: o for o in self.indices()[campo].get(normalizar(texto), [])}
        if not encontrados:
            raise ValidationError({campo: [f"No hay {que} «{texto}»."]})
        if len(encontrados) > 1:
            raise ValidationError({campo: [f"«{texto}» empata con {len(encontrados)}: escríbelo completo."]})
        return next(iter(encontrados.values()))

    def revisar(self, fila: dict, existente) -> None:
        """Resuelve los nombres a registros (en `fila["_objetos"]`) y revisa lo que pide el cierre."""
        objetos = {}
        objetos["contacto"] = self._buscar("contacto", fila["contacto"], "un contacto activo llamado")
        if fila.get("etapa"):
            objetos["etapa"] = self._buscar("etapa", fila["etapa"], "una etapa activa llamada")
        if fila.get("motivo_perdida"):
            objetos["motivo_perdida"] = self._buscar("motivo_perdida", fila["motivo_perdida"], "un motivo llamado")
        if fila.get("responsable"):
            objetos["responsable"] = self._buscar("responsable", fila["responsable"], "un usuario activo llamado")
        moneda = (fila.get("moneda") or "MXN").upper()
        if moneda not in dict(monedas()):
            raise ValidationError({"moneda": [f"«{moneda}» no es una de las monedas: {', '.join(dict(monedas()))}."]})
        etapa = objetos.get("etapa")
        if etapa is not None and etapa.perdida and "motivo_perdida" not in objetos:
            raise ErrorDeFila("Una oportunidad perdida necesita su motivo de pérdida.")
        if fila.get("fecha_cierre") and (etapa is None or etapa.abierta):
            raise ValidationError({"fecha_cierre": ["Solo una ganada o perdida lleva fecha de cierre."]})
        fila["_objetos"] = objetos

    def guardar(self, fila: dict, existente):
        datos = {**fila.get("_objetos", {})}
        for campo in ("titulo", "monto", "probabilidad", "cierre_estimado", "origen", "notas", "fecha_cierre"):
            if fila.get(campo) is not None:
                datos[campo] = fila[campo]
        datos["moneda"] = (fila.get("moneda") or "MXN").upper()
        if fila.get("creado"):
            datos["creado"] = timezone.make_aware(datetime.combine(fila["creado"], time(12)))
        try:
            return servicios.crear(self.usuario, datos, origen="importar")
        except ValueError as error:  # un campo que no se puede escribir: error de la definición, no del archivo
            raise ValidationError(str(error)) from error


class VistaImportarOportunidades(VistaImportar):
    """Importar oportunidades: pide `embudo.administrar` (da de alta muchas de una vez)."""

    importacion = ImportarOportunidades
    titulo = "Importar oportunidades"
    url_exito = reverse_lazy("djangom_embudo:lista")

    def dispatch(self, request, *args, **kwargs):
        respuesta = revisar(request, "embudo.administrar")
        return respuesta if respuesta is not None else super().dispatch(request, *args, **kwargs)

    def crear_importacion(self):
        return self.importacion(usuario=self.request.user)
