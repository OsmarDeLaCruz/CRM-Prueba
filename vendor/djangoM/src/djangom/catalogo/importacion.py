"""Cargar el catálogo desde Excel con djangom.importar: las mismas columnas que salen al exportar el listado.

Con llave `codigo`: una fila cuyo código ya existe (sin acentos ni mayúsculas) actualiza ese producto; una celda vacía
no borra lo capturado. La categoría se escribe por su ruta («Papelería › Tarjetas») o por su nombre si no se repite;
una que no existe es error de la fila (no se crea: una errata dejaría categorías basura). Las tasas van en por ciento,
como en la pantalla. Cada alta y cada cambio pasa por `servicios`, con su registro en la bitácora (origen
«importacion»).
"""

from decimal import Decimal

from djangom.conf import ajuste
from djangom.importar import ErrorDeFila, Importacion
from djangom.importar import columnas as col
from djangom.sat import validar_clave_prod_serv, validar_clave_unidad
from djangom.texto import normalizar

from . import servicios
from .forms import rutas
from .models import Categoria, Producto, Tipo

SEIS = Decimal("0.000001")
TASAS = {"ieps_pct": "ieps_tasa", "retiene_iva_pct": "retiene_iva", "retiene_isr_pct": "retiene_isr"}


def _clave_prod_serv(valor: str) -> str:
    """Excel guarda 01010101 como el número 1010101: se le devuelven los ceros de la izquierda."""
    valor = valor.strip()
    return validar_clave_prod_serv(valor.zfill(8) if valor.isdigit() and len(valor) < 8 else valor)


def _tasa(campo: str, etiqueta: str, *encabezados: str):
    return col.Decimal(campo, etiqueta, encabezados=encabezados, decimales=4, minimo=0, maximo=Decimal("99.9999"))


class ImportarProductos(Importacion):
    modelo = Producto
    permiso = f"{ajuste('CATALOGO_MODULO', 'catalogo')}.editar"  # al cargar, como adjuntos: es de settings
    llave = "codigo"
    columnas = [
        col.Texto("codigo", "Código", encabezados=["SKU", "Clave"]),
        col.Texto("nombre", "Nombre", encabezados=["Concepto", "Producto"], requerida=True),
        col.Opcion("tipo", "Tipo"),
        col.Texto("categoria_nombre", "Categoría", encabezados=["Categoria"], max_largo=400),
        col.Texto("clave_unidad", "Clave de unidad SAT", encabezados=["Unidad SAT", "ClaveUnidad"], max_largo=3,
                  validar=validar_clave_unidad),
        col.Texto("unidad_texto", "Unidad", encabezados=["Unidad de medida"]),
        col.Texto("clave_prod_serv", "Clave SAT", encabezados=["ClaveProdServ", "Clave de producto o servicio SAT"],
                  validar=_clave_prod_serv),
        col.Decimal("precio", "Precio", encabezados=["Precio base", "Precio sin IVA"], minimo=0),
        col.Opcion("moneda", "Moneda"),
        col.Decimal("costo", "Costo", encabezados=["Costo de referencia"], minimo=0),
        col.Opcion("objeto_impuesto", "Objeto de impuesto", encabezados=["ObjetoImp"]),
        col.Opcion("iva", "IVA"),
        _tasa("ieps_pct", "IEPS %", "IEPS"),
        _tasa("retiene_iva_pct", "Retención de IVA %", "Ret. IVA %"),
        _tasa("retiene_isr_pct", "Retención de ISR %", "Ret. ISR %"),
        col.Booleano("inventariable", "Inventariable"),
        col.Booleano("activo", "Activo"),
        col.Texto("descripcion", "Descripción"),
    ]  # fmt: skip

    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario
        self._categorias: dict | None = None

    def _categoria(self, texto: str):
        """La categoría por su ruta o por su nombre (si ninguna otra se llama igual)."""
        if self._categorias is None:
            objetos = Categoria.objects.in_bulk()
            por_ruta, por_nombre = {}, {}
            for pk, ruta in rutas().items():
                por_ruta[normalizar(ruta)] = objetos[pk]
                por_nombre.setdefault(normalizar(ruta.rsplit(" › ", 1)[-1]), []).append(objetos[pk])
            self._categorias = {"ruta": por_ruta, "nombre": por_nombre}
        buscado = normalizar(" › ".join(p.strip() for p in texto.replace(">", "›").split("›")))
        if buscado in self._categorias["ruta"]:
            return self._categorias["ruta"][buscado]
        varias = self._categorias["nombre"].get(buscado, [])
        if len(varias) == 1:
            return varias[0]
        if len(varias) > 1:
            raise ErrorDeFila(f"Hay {len(varias)} categorías «{texto}»: escribe la ruta completa («Padre › {texto}»).")
        raise ErrorDeFila(f"No hay una categoría «{texto}»: créala antes en el catálogo o deja la celda vacía.")

    def revisar(self, fila: dict, existente) -> None:
        """Convierte lo que la hoja escribe distinto del modelo: la categoría por nombre, las tasas en por ciento y la
        clave de unidad (su columna no se llama «unidad»: ese encabezado es el del texto, «pieza»)."""
        if "clave_unidad" in fila:
            fila["unidad"] = fila["clave_unidad"]
        if fila.get("categoria_nombre"):
            fila["categoria"] = self._categoria(fila["categoria_nombre"])
        for columna, campo in TASAS.items():
            if columna in fila:
                fila[campo] = (fila[columna] / 100).quantize(SEIS)
        tipo = fila.get("tipo", existente.tipo if existente is not None else Tipo.PRODUCTO)
        if tipo == Tipo.SERVICIO:
            fila["inventariable"] = False

    def guardar(self, fila: dict, existente):
        datos = {c: fila[c] for c in servicios.CAMPOS_PRODUCTO if c in fila}
        if existente is None:
            return servicios.crear_producto(datos, self.usuario, origen="importacion")
        cambian = {c: datos[c] for c in self.cambios(fila, existente)}
        return servicios.actualizar_producto(existente, cambian, self.usuario, origen="importacion")
