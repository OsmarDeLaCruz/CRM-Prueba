"""Carga masiva de equipos entregados antes de la plataforma (Configuración › Importar datos), con djangom.importar.

Cada fila es una pieza entregada: su serie de bomba (la llave), las de motor, reductor y variador, el cliente, el equipo
y la entrega. Crea un acta ya entregada con esa pieza (SerieEquipo), de la empresa activa del encabezado. Idempotente
por serie de bomba: subir el mismo archivo deja todo «sin cambios» y un archivo corregido actualiza las actas que vinieron
de una importación. Una serie que ya está en un acta capturada en la plataforma no se toca (queda «sin cambios»): el
acta de verdad manda. Solo Excel (.xlsx): djangom.importar no lee CSV; un CSV se abre y se guarda como Excel.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from djangom.auditoria import Evento, registrar
from djangom.importar import Importacion
from djangom.importar import columnas as col

from catalogos.importaciones_historicos import BuscadorClientes, _con_y_sin_espacios
from nucleo.folios import folio

from .models import Equipo, EstadoActa, SerieEquipo

MARCA_IMPORTADA = "Equipo entregado antes de la plataforma: importado de Excel."
CAMPOS_SERIE = ("motor", "reductor", "variador")
CAMPOS_ACTA = ("cliente", "marca", "modelo", "fecha_entrega", "factura", "oc_cliente", "ubicacion_en_cliente")


class ImportarEquiposEntregados(Importacion):
    modelo = SerieEquipo
    llave = "bomba"
    validar_modelo = False  # la pieza no existe sin su acta: guardar() arma las dos
    permitir_saltar_errores = True
    columnas = [
        col.Texto("bomba", "Serie de la bomba", requerida=True,
                  encabezados=["SERIE", *_con_y_sin_espacios("NO SERIE", "NUM SERIE", "NUMERO SERIE", "SERIE BOMBA")]),
        col.Texto("cliente_texto", "Cliente", requerida=True),
        col.Texto("marca", "Marca"),
        col.Texto("modelo", "Modelo", encabezados=_con_y_sin_espacios("MODELO BOMBA", "MODELO DE BOMBA")),
        col.Texto("motor", "Serie del motor", encabezados=_con_y_sin_espacios("SERIE MOTOR")),
        col.Texto("reductor", "Serie del reductor", encabezados=_con_y_sin_espacios("SERIE REDUCTOR")),
        col.Texto("variador", "Serie del variador", encabezados=_con_y_sin_espacios("SERIE VARIADOR")),
        col.Fecha("fecha_entrega", "Fecha de entrega", encabezados=["FECHA", "ENTREGA"]),
        col.Texto("factura", "Factura"),
        col.Texto("oc_cliente", "OC del cliente", encabezados=["OC", *_con_y_sin_espacios("ORDEN DE COMPRA")]),
        col.Texto("ubicacion_en_cliente", "Ubicación en planta", encabezados=["UBICACION", "AREA"]),
    ]  # fmt: skip

    def __init__(self, usuario=None, razon_social=None):
        super().__init__()
        self.usuario = usuario
        self.razon_social = razon_social
        self.buscar_cliente = BuscadorClientes()

    def clave(self, valor):
        return " ".join(str(valor).split()).upper() if valor is not None else None

    def revisar(self, fila: dict, existente) -> None:
        fila["bomba"] = " ".join(fila["bomba"].split())[:80]
        fila["cliente"] = self.buscar_cliente(fila.get("cliente_texto"))
        if fila["cliente"] is None:
            raise ValidationError({"cliente_texto": "No hay un cliente con ese nombre o RFC en el catálogo."})
        if existente is None and self.razon_social is None:
            raise ValidationError("Selecciona una razón social en el encabezado: el acta lleva la suya.")

    @staticmethod
    def _importada(existente) -> bool:
        return existente.acta.observaciones_internas.startswith(MARCA_IMPORTADA)

    def cambios(self, fila: dict, existente) -> list[str]:
        if not self._importada(existente):
            return []
        acta = existente.acta
        cambian = [c for c in CAMPOS_SERIE if fila.get(c) and getattr(existente, c) != fila[c]]
        return cambian + [c for c in CAMPOS_ACTA if fila.get(c) and getattr(acta, c) != fila[c]]

    def instancia(self, fila: dict, existente):
        return existente

    def guardar(self, fila: dict, existente):
        datos_acta = {c: fila[c] for c in CAMPOS_ACTA if fila.get(c)}
        datos_serie = {c: fila[c][:80] for c in CAMPOS_SERIE if fila.get(c)}
        with transaction.atomic():
            if existente is not None:
                cambios = self.cambios(fila, existente)
                if not cambios:
                    return existente
                acta = existente.acta
                for campo, valor in datos_acta.items():
                    setattr(acta, campo, valor)
                acta.save()
                for campo, valor in datos_serie.items():
                    setattr(existente, campo, valor)
                existente.save()
                registrar(acta, self.usuario, Evento.CAMPO, nota=f"Importación de equipos: {', '.join(cambios)}")
                return existente
            entrega = fila.get("fecha_entrega")
            acta = Equipo(
                razon_social=self.razon_social, estado=EstadoActa.ENTREGADO, cantidad_equipos=1,
                fecha=entrega or timezone.localdate(), observaciones_internas=MARCA_IMPORTADA, creado_por=self.usuario,
                entregado_en=timezone.now(), **datos_acta,
            )  # fmt: skip
            acta.folio = folio(self.razon_social, "equipo", acta.fecha)
            acta.save()
            pieza = SerieEquipo.objects.create(acta=acta, orden=1, bomba=fila["bomba"], **datos_serie)
            registrar(acta, self.usuario, Evento.CREADO, nota=MARCA_IMPORTADA)
        return pieza
