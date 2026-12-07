"""Importar cotizaciones históricas (Exa) y órdenes de trabajo históricas (Access) con djangom.importar, con las
columnas, alias y reglas de la especificación 10.6. Van a tablas de solo lectura (por qué, en catalogos.models).

Idempotente por folio original: volver a subir el mismo archivo deja todo «sin cambios», y un archivo corregido
actualiza las filas que cambiaron en vez de duplicarlas. La razón social de una cotización sale de la columna
«Razón social» si viene, y si no de la empresa activa (el original obligaba a elegirla antes de subir).

Diferencia deliberada: en una OT el cliente o el vendedor que no se encuentran no se marcan como aviso por fila
(djangom.importar solo deja avisos de lectura); se guarda el texto y la fila queda sin ligar, como el original.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from djangom.contactos.models import Contacto
from djangom.importar import Importacion
from djangom.importar import columnas as col
from djangom.sat import normalizar_rfc
from djangom.texto import normalizar

from nucleo.models import RazonSocial

from .importaciones import _moneda, vendedor_por_texto
from .models import CotizacionHistorica, EstadoCotizacionHistorica, OrdenTrabajoHistorica

E = EstadoCotizacionHistorica
ESTADOS = {
    **dict.fromkeys(("ACEPTADA", "GANADA", "VENDIDA", "AUTORIZADA", "CERRADA"), E.ACEPTADA),
    "PERDIDA": E.PERDIDA, "RECHAZADA": E.RECHAZADA, "CANCELADA": E.CANCELADA, "VENCIDA": E.VENCIDA,
    **dict.fromkeys(("ENVIADA", "ABIERTA", "PENDIENTE"), E.ENVIADA), "SEGUIMIENTO": E.EN_SEGUIMIENTO,
    "ENSEGUIMIENTO": E.EN_SEGUIMIENTO,
}  # fmt: skip
SIMILITUD_MINIMA = 0.88


def _con_y_sin_espacios(*nombres: str) -> list[str]:
    """Cada encabezado con y sin espacios. djangom.importar solo normaliza acentos, mayúsculas y signos: «Modelo Bomba»
    no empata con el alias «MODELOBOMBA» de la especificación, y el export de Exa/Access los trae de las dos formas."""
    return [v for n in nombres for v in (n, n.replace(" ", ""))]
_SOCIEDADES = ("SA DE CV", "S DE RL DE CV", "S DE RL", "SAPI DE CV", "SC", "SA")


def _nombre(texto: str) -> str:
    """Sin acentos, signos ni tipo de sociedad: «Lácteos del Bajío, S.A. de C.V.» y «LACTEOS DEL BAJIO» empatan."""
    # Los puntos se quitan antes que los demás signos: «S.A.» debe quedar «SA», no «S A».
    sin_puntos = normalizar(texto or "").upper().replace(".", "")
    limpio = " ".join("".join(ch if ch.isalnum() else " " for ch in sin_puntos).split())
    for sociedad in _SOCIEDADES:
        if limpio.endswith(" " + sociedad):
            return limpio[: -len(sociedad) - 1].strip()
    return limpio


def _dice(a: str, b: str) -> float:
    """Coeficiente de Dice sobre bigramas, el que usaba el original para «posible duplicado»."""
    if a == b:
        return 1.0
    if len(a) < 2 or len(b) < 2:
        return 0.0
    pares_a = [a[i : i + 2] for i in range(len(a) - 1)]
    pares_b = [b[i : i + 2] for i in range(len(b) - 1)]
    restantes, comunes = list(pares_b), 0
    for par in pares_a:
        if par in restantes:
            restantes.remove(par)
            comunes += 1
    return 2 * comunes / (len(pares_a) + len(pares_b))


class BuscadorClientes:
    """Cliente por RFC, nombre normalizado (nombre, comercial o razón social) o similitud ≥ 0.88. Carga los clientes
    una vez por importación: ~200-300 filas contra el catálogo entero, sin una consulta por fila."""

    def __init__(self):
        self._clientes = None

    def _cargar(self):
        self._clientes = [(c, {_nombre(n) for n in (c.nombre, c.nombre_comercial, c.razon_social) if n})
                          for c in Contacto.objects.filter(es_cliente=True)]  # fmt: skip

    def __call__(self, texto: str):
        texto = (texto or "").strip()
        if not texto:
            return None
        rfc = normalizar_rfc(texto)
        if 12 <= len(rfc or "") <= 13:
            por_rfc = Contacto.objects.filter(es_cliente=True, rfc=rfc).first()
            if por_rfc:
                return por_rfc
        if self._clientes is None:
            self._cargar()
        buscado = _nombre(texto)
        for cliente, nombres in self._clientes:
            if buscado in nombres:
                return cliente
        mejor, puntaje = None, 0.0
        for cliente, nombres in self._clientes:
            for nombre in nombres:
                p = _dice(buscado, nombre)
                if p > puntaje:
                    mejor, puntaje = cliente, p
        return mejor if puntaje >= SIMILITUD_MINIMA else None


def _original(fila: dict, columnas) -> dict:
    """Las celdas de las columnas del archivo, en texto JSON. Solo columnas: revisar() corre otra vez al aplicar
    sobre la misma fila, que para entonces ya trae el cliente y el vendedor ligados."""
    valores = {c.nombre: fila.get(c.campo) for c in columnas}
    return {k: (str(v) if isinstance(v, Decimal) or hasattr(v, "isoformat") else v) for k, v in valores.items()
            if v not in (None, "")}  # fmt: skip


class _ImportarHistorico(Importacion):
    llave = "folio"
    # El renglón original, quién importó y cuándo no cuentan como cambio: subir el mismo archivo otra vez no toca nada.
    NO_CAMBIAN = {"folio", "datos_originales", "importado", "importado_por"}

    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario
        self.buscar_cliente = BuscadorClientes()

    def clave(self, valor):
        return " ".join(str(valor).split()).upper() if valor is not None else None

    def cambios(self, fila: dict, existente) -> list[str]:
        return [c for c in super().cambios(fila, existente) if c not in self.NO_CAMBIAN]

    def _comunes(self, fila: dict) -> None:
        fila["datos_originales"] = _original(fila, self.columnas)
        fila["folio"] = " ".join(fila["folio"].split()).upper()
        fila["cliente"] = self.buscar_cliente(fila.get("cliente_texto"))
        fila["vendedor"] = vendedor_por_texto(fila.get("vendedor_texto"))
        fila.setdefault("cliente_texto", "")
        fila.setdefault("vendedor_texto", "")
        fila["importado_por"] = self.usuario if getattr(self.usuario, "pk", None) else None


class ImportarCotizacionesHistoricas(_ImportarHistorico):
    modelo = CotizacionHistorica
    columnas = [
        col.Texto("folio", "Folio", encabezados=["NUMERO", *_con_y_sin_espacios("NO COTIZACION", "NUM COTIZACION", "NUMERO COTIZACION", "FOLIO COTIZACION")], requerida=True),
        col.Fecha("fecha", "Fecha", requerida=True),
        col.Texto("cliente_texto", "Cliente", requerida=True),
        col.Texto("vendedor_texto", "Vendedor", encabezados=["AGENTE"]),
        col.Decimal("total", "Total", encabezados=["IMPORTE", "MONTO"], requerida=True, minimo=0),
        col.Texto("moneda", "Moneda", validar=_moneda),
        col.Texto("estado", "Estado", encabezados=["ESTATUS", "STATUS"], max_largo=40),
        col.Texto("empresa", "Razón social", encabezados=["EMPRESA"], max_largo=120),
    ]

    def __init__(self, usuario=None, razon_social=None):
        super().__init__(usuario)
        self.razon_social = razon_social

    def revisar(self, fila: dict, existente) -> None:
        self._comunes(fila)
        if fila["cliente"] is None:
            raise ValidationError({"cliente_texto": f"No encontré al cliente «{fila['cliente_texto']}»: impórtalo primero."})
        empresa = (fila.get("empresa") or "").strip()
        if empresa:
            razon = (RazonSocial.objects.filter(nombre_corto__iexact=empresa).first()
                     or RazonSocial.objects.filter(nombre__iexact=empresa).first())  # fmt: skip
            if razon is None:
                raise ValidationError({"empresa": f"No hay una razón social «{empresa}»: usa COEBSA, CDM Pumps o IFB."})
        else:
            razon = self.razon_social
            if razon is None:
                raise ValidationError({"empresa": "Indica la razón social (columna o empresa activa)."})
        fila["razon_social"] = razon
        fila["moneda"] = fila.get("moneda") or "MXN"
        # Un estado que el original no conocía entra como «enviada», igual que allá.
        clave = "".join(ch for ch in normalizar(fila.get("estado") or "").upper() if ch.isalpha())
        fila["estado"] = ESTADOS.get(clave, E.ENVIADA)


class ImportarOrdenesHistoricas(_ImportarHistorico):
    modelo = OrdenTrabajoHistorica
    columnas = [
        col.Texto("folio", "Folio", encabezados=["OT", "NUMERO", "ORDEN", *_con_y_sin_espacios("NO OT", "NUM OT", "NO ORDEN", "ORDEN DE TRABAJO", "ORDEN TRABAJO")], requerida=True),
        col.Fecha("fecha", "Fecha"),
        col.Texto("cliente_texto", "Cliente"),
        col.Texto("bomba", "Bomba", encabezados=_con_y_sin_espacios("MODELO BOMBA", "MODELO DE BOMBA")),
        col.Texto("motor", "Motor"),
        col.Texto("sello", "Sello", encabezados=_con_y_sin_espacios("SELLO MECANICO")),
        col.Texto("cople", "Cople"),
        col.Texto("recorte", "Recorte", encabezados=["DIAMETRO", *_con_y_sin_espacios("RECORTE IMPULSOR", "RECORTE DE IMPULSOR")]),
        col.Texto("vendedor_texto", "Vendedor", encabezados=["AGENTE"]),
        col.Texto("numero_serie", "Número de serie", encabezados=["SERIE", *_con_y_sin_espacios("NO SERIE", "NO DE SERIE", "NUM SERIE", "NUMERO SERIE", "SERIE BOMBA")]),
    ]

    def revisar(self, fila: dict, existente) -> None:
        self._comunes(fila)
        # numero_serie no lleva setdefault: un archivo sin esa columna no debe borrar la serie que trajo uno anterior.
        for campo in ("bomba", "motor", "sello", "cople", "recorte"):
            fila.setdefault(campo, "")


def plantilla(importacion) -> bytes:
    """Excel vacío con los encabezados de `importacion`, para descargar; las requeridas en negritas."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font

    libro = Workbook()
    hoja = libro.active
    hoja.title = "Datos"
    hoja.append([c.nombre for c in importacion.columnas])
    for i, c in enumerate(importacion.columnas, start=1):
        hoja.cell(1, i).font = Font(bold=c.requerida)
        hoja.column_dimensions[hoja.cell(1, i).column_letter].width = max(14, len(c.nombre) + 4)
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
