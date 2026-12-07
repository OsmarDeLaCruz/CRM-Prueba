"""Matriz de roles: cada rol contra cada ruta GET del proyecto, con el código esperado y los textos que no debe ver.

Falla sola cuando un rol ve lo que no debe, o cuando aparece una ruta que nadie declaró. El recorrido corre una sola vez
por clase, en `setUpTestData`, y las pruebas solo comparan lo que guardó: por eso cabe en menos de un minuto.

Las cantidades centinela (COSTO, PRECIO, UTILIDAD, MARGEN, COMISION) son únicas y se siembran con cantidad 1, para que
aparezcan tal cual en HTML, PDF y Excel. Un PDF se revisa como el HTML que le llega a WeasyPrint.
"""

import re
from datetime import date
from decimal import Decimal as D
from io import BytesIO
from unittest import expectedFailure, mock
from zipfile import BadZipFile, ZipFile

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from django.urls.converters import IntConverter
from djangom import permisos
from djangom.adjuntos import servicios as adjuntos
from djangom.asistente.models import Conversacion
from djangom.catalogo import servicios as catalogo
from djangom.contactos.models import Direccion, PersonaDeContacto
from djangom.embudo.models import MotivoPerdida
from djangom.inventario import servicios as inventario
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from abasto import servicios as compras
from abasto import servicios_facturas
from abasto.models import Autorizador
from almacen import servicios_no_inventariado as noinv
from almacen.models import Equivalencia, FichaProducto, Marca, Origen, Ubicacion
from almacen.servicios import almacen_de, apartar
from catalogos import servicios as catalogos_servicios
from catalogos.models import CotizacionHistorica, OrdenTrabajoHistorica
from comercial import servicios as comercial
from comercial import servicios_crm as crm
from comercial import visitas_portal
from comercial.cuentas_portal import ligar_cuenta_portal
from comercial.models import Componente, ProximaAccion, ResultadoSeguimiento
from finanzas.models import Comision, CostoVenta, EsquemaComision, TipoEsquema
from nucleo import roles
from nucleo.models import Familia, TerminosCondiciones
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion
from operacion import servicios_equipos, servicios_faltantes
from operacion.models import EquipoInstalado
from reportes.catalogo import REPORTES

ROLES = ("direccion", "administracion", "ventas", "compras", "almacen", "taller", "cliente_portal")

COSTO = "77771.13"
PRECIO = "88882.17"
UTILIDAD = "11111.04"  # PRECIO - COSTO
MARGEN = "37.19"
INTERNO = "NOTA-INTERNA-CENTINELA"
CLIENTE_AJENO = "Cliente Centinela Ajeno"
PROVEEDOR = "Proveedor Centinela"
HISTORICA_AJENA = "H-COT-AJENA"
OPORTUNIDAD_AJENA = "Oportunidad Centinela Ajena"
# Dónde se llama a WeasyPrint: ahí se cambia por devolver el HTML, para leer el PDF como texto.
MODULOS_CON_PDF = ("djangom.exportar", "djangom.exportar.pdf", "almacen.vistas_reporte", "comercial.vistas_cotizaciones",
                   "abasto.vistas_ordenes", "operacion.vistas_ot")

# Código esperado de cada ruta, una columna por rol. Lo que aquí contradice a la aplicación y parece fuga no se ajusta:
# se aparta en SOSPECHAS_CODIGO. Cambiar una decisión de COEBSA es cambiar una línea.
TABLA = {
    #                                              dir adm ven com alm tal por
    # Entrada y cuenta
    "inicio":                                     "200 200 200 200 200 200 302",
    "buscar":                                     "200 200 200 200 200 200 403",
    "avisos":                                     "200 200 200 200 200 200 403",
    "cambiar_contrasena":                         "200 200 200 200 200 200 200",
    # Configuración. Razones y umbrales son solo de Dirección (@solo_direccion). DECISIÓN ABIERTA: Administración entra a Usuarios.
    "configuracion:inicio":                       "200 200 403 403 403 403 403",
    "configuracion:razones":                      "200 403 403 403 403 403 403",
    "configuracion:razon_nueva":                  "200 403 403 403 403 403 403",
    "configuracion:razon_editar":                 "200 403 403 403 403 403 403",
    "configuracion:parametros":                   "200 200 403 403 403 403 403",
    "configuracion:umbrales_marca":               "200 403 403 403 403 403 403",
    "configuracion:terminos":                     "200 200 403 403 403 403 403",
    "configuracion:terminos_nuevos":              "200 200 403 403 403 403 403",
    "configuracion:terminos_editar":              "200 200 403 403 403 403 403",
    "configuracion:solicitudes_producto":         "200 200 403 403 403 403 403",
    "configuracion:familias":                     "200 200 403 403 403 403 403",
    "configuracion:familia_nueva":                "200 200 403 403 403 403 403",
    "configuracion:familia_editar":               "200 200 403 403 403 403 403",
    "configuracion:usuarios":                     "200 200 403 403 403 403 403",
    "configuracion:usuario_nuevo":                "200 200 403 403 403 403 403",
    "configuracion:usuario_editar":               "200 200 403 403 403 403 403",
    # Portal. Dirección, por ser «todo», también lo abre.
    "portal:inicio":                              "200 403 403 403 403 403 200",
    "levantamiento_publico":                      "200 200 200 200 200 200 200",
    # Adjuntos: el módulo del dueño manda, también por /media/ (nucleo.adjuntos, nucleo.media).
    "djangom_adjuntos:objeto":                    "200 200 200 403 403 403 403",
    "djangom_adjuntos:zip":                       "200 200 200 403 403 403 403",
    "djangom_adjuntos:descargar":                 "200 200 200 403 403 403 403",
    "media":                                      "200 200 200 404 404 404 404",
    "djangom_adjuntos:objeto[proveedor]":         "200 200 403 200 403 403 403",
    "djangom_adjuntos:zip[proveedor]":            "200 200 403 200 403 403 403",
    "djangom_adjuntos:descargar[proveedor]":      "200 200 403 200 403 403 403",
    # Paleta: responde a todos y filtra por módulo; lo que devuelve lo cuidan los textos prohibidos.
    "djangom_paleta:buscar":                      "200 200 200 200 200 200 200",
    # Levantamientos. Ventas solo lo propio: lo ajeno da 404.
    "comercial:levantamientos":                   "200 200 200 403 403 200 403",
    "comercial:levantamiento_nuevo":              "200 200 200 403 403 403 403",
    "comercial:levantamiento_detalle":            "200 200 200 403 403 200 403",
    "comercial:levantamiento_archivo":            "200 200 200 403 403 200 403",
    "comercial:levantamiento_detalle[ajeno]":     "200 200 404 403 403 200 403",
    # Cotizaciones y solicitudes del portal. DECISIÓN ABIERTA: Compras ve cotizaciones. Quien solo ve y pide crear o editar
    # vuelve a la ficha con un aviso (302), no con 403. Ventas solo lo propio: lo ajeno da 404.
    "comercial:solicitudes_portal":               "200 200 200 200 403 403 403",
    "comercial:portal_cliente":                   "200 200 200 403 403 403 403",
    "comercial:cotizaciones":                     "200 200 200 200 403 403 403",
    "comercial:cotizaciones_exportar":            "200 200 200 200 403 403 403",
    "comercial:alertas_duplicadas":              "200 200 403 403 403 403 403",
    "comercial:cotizacion_nueva":                 "200 200 200 302 403 403 403",
    "comercial:cotizacion_productos":             "200 200 200 200 403 403 403",
    "comercial:cotizacion_producto_acoplamiento": "200 200 200 200 403 403 403",
    "comercial:cotizacion_detalle":               "200 200 200 200 403 403 403",
    "comercial:cotizacion_pdf":                   "200 200 200 200 403 403 403",
    "comercial:cotizacion_editar":                "200 200 200 302 403 403 403",
    "comercial:cotizacion_acoplamiento":          "200 200 200 200 403 403 403",
    "comercial:cotizacion_convertir":             "200 200 200 302 403 403 403",
    "comercial:cotizacion_detalle[ajena]":        "200 200 404 200 403 403 403",
    "comercial:cotizacion_pdf[ajena]":            "200 200 404 200 403 403 403",
    "comercial:cotizacion_editar[ajena]":         "200 200 404 302 403 403 403",
    "comercial:cotizacion_acoplamiento[ajena]":   "200 200 404 200 403 403 403",
    # CRM y embudo. Ventas solo lo propio.
    "comercial:crm":                              "200 200 200 403 403 403 403",
    "comercial:crm_exportar":                     "200 200 200 403 403 403 403",
    "comercial:crm_tablero":                      "200 200 200 403 403 403 403",
    "comercial:forecast":                         "200 200 200 403 403 403 403",
    "comercial:oportunidad_nueva":                "200 200 200 403 403 403 403",
    "comercial:oportunidad_detalle":              "200 200 200 403 403 403 403",
    "comercial:oportunidad_adjunto":              "200 200 200 403 403 403 403",
    "comercial:embudo":                           "200 200 403 403 403 403 403",
    "comercial:etapa_nueva":                      "200 200 403 403 403 403 403",
    "comercial:etapa_editar":                     "200 200 403 403 403 403 403",
    "comercial:resultado_nuevo":                  "200 200 403 403 403 403 403",
    "comercial:resultado_editar":                 "200 200 403 403 403 403 403",
    "comercial:motivo_perdida_nuevo":             "200 200 403 403 403 403 403",
    "comercial:motivo_perdida_editar":            "200 200 403 403 403 403 403",
    "comercial:proxima_accion_nueva":             "200 200 403 403 403 403 403",
    "comercial:proxima_accion_editar":            "200 200 403 403 403 403 403",
    "comercial:oportunidad_detalle[ajena]":       "200 200 404 403 403 403 403",
    # Órdenes de trabajo. Taller va a su bandeja (302). DECISIÓN ABIERTA: Ventas ve todas las OT, también las ajenas.
    "operacion:ordenes_trabajo":                  "200 200 200 200 200 302 403",
    "operacion:ot_nueva":                         "200 200 200 403 403 403 403",
    "operacion:ot_taller":                        "200 200 200 200 200 200 403",
    "operacion:ot_detalle":                       "200 200 200 200 200 200 403",
    "operacion:ot_editar":                        "200 200 403 403 403 200 403",
    "operacion:ot_pdf":                           "200 200 200 200 200 200 403",
    "operacion:ot_foto_ver":                      "200 200 200 200 200 200 403",
    "operacion:ot_detalle[ajena]":                "200 200 404 200 200 200 403",
    "operacion:ot_pdf[ajena]":                    "200 200 404 200 200 200 403",
    # Actas de equipo. Crear sin permiso da 404, no 403.
    "operacion:equipos":                          "200 200 200 200 200 200 403",
    "operacion:equipo_nuevo":                     "200 200 200 404 404 200 403",
    "operacion:equipo_serie":                     "302 302 302 302 302 302 403",  # sin ?numero= vuelve a Equipos
    "operacion:equipo_detalle":                   "200 200 200 200 200 200 403",
    "operacion:equipo_archivo_ver":               "200 200 200 200 200 200 403",
    "operacion:equipo_pdf":                       "200 200 200 200 200 200 403",
    # Remisiones. Ventas solo lo propio. Corregir sin «E» da 404.
    "operacion:remisiones":                       "200 200 200 403 200 403 403",
    "operacion:remisiones_exportar":              "200 200 200 403 200 403 403",
    "operacion:remision_nueva":                   "200 200 200 403 200 403 403",
    "operacion:remision_detalle":                 "200 200 200 403 200 403 403",
    "operacion:remision_editar":                  "200 200 404 403 404 403 403",
    "operacion:remision_pdf":                     "200 200 200 403 200 403 403",
    "operacion:remision_detalle[ajena]":          "200 200 404 403 200 403 403",
    "operacion:remision_pdf[ajena]":              "200 200 404 403 200 403 403",
    # Base instalada
    "operacion:instalado_nuevo":                  "200 200 200 403 403 403 403",
    "operacion:instalado_editar":                 "200 200 200 403 403 403 403",
    # Inventario. El kardex pide «inventario.ver», no «movimientos.ver»: Ventas y Taller lo abren aunque Movimientos les dé 403.
    "almacen:inventario":                         "200 200 200 200 200 200 403",
    "almacen:ajuste":                             "200 200 403 200 200 403 403",
    "almacen:traspaso":                           "200 200 403 200 200 403 403",
    "almacen:apartados":                          "200 200 200 200 200 200 403",
    "almacen:no_inventariado":                    "200 200 200 200 200 200 403",
    "almacen:no_inventariado_detalle":            "200 200 200 200 200 200 403",
    "almacen:apartado_liberar":                   "200 200 403 200 200 403 403",
    "almacen:conteos":                            "200 200 200 200 200 200 403",
    "almacen:conteo":                             "200 200 200 200 200 200 403",
    "almacen:reporte":                            "200 200 200 200 200 200 403",
    "almacen:marcas":                             "200 200 200 200 200 200 403",
    "almacen:marca":                              "200 200 200 200 200 200 403",
    "almacen:ubicaciones":                        "200 200 200 200 200 200 403",
    "almacen:ubicacion":                          "200 200 200 200 200 200 403",
    "almacen:producto_kardex":                    "200 200 200 200 200 200 403",
    "almacen:movimientos":                        "200 200 403 200 200 403 403",
    # Compras. DECISIÓN ABIERTA: Ventas ve todas las solicitudes; su «P» solo alcanza a las órdenes. Taller pide compras desde la OT,
    # no desde aquí (ver test_decisiones_abiertas). Quien no recibe vuelve a la ficha (302).
    "compras:solicitudes":                        "200 200 200 200 403 403 403",
    "compras:solicitud_nueva":                    "200 200 200 200 403 403 403",
    "compras:generar_oc":                         "200 200 403 200 403 403 403",
    "compras:solicitud_detalle":                  "200 200 200 200 403 403 403",
    "compras:ordenes":                            "200 200 200 200 403 403 403",
    "compras:ordenes_exportar":                   "200 200 200 200 403 403 403",
    "compras:orden_nueva":                        "200 200 403 200 403 403 403",
    "compras:orden_productos":                    "200 200 403 200 403 403 403",
    "compras:orden_detalle":                      "200 200 200 200 403 403 403",
    "compras:facturas":                           "200 200 403 200 403 403 403",
    "compras:factura_nueva":                      "200 200 403 200 403 403 403",
    "compras:historial_proveedor":                "200 200 403 200 403 403 403",
    "compras:factura":                            "200 200 403 200 403 403 403",
    "compras:orden_editar":                       "200 200 403 200 403 403 403",
    "compras:orden_recibir":                      "200 200 302 200 403 403 403",
    "compras:orden_pdf":                          "200 200 200 200 403 403 403",
    "compras:autorizadores":                      "200 200 403 403 403 403 403",
    "compras:autorizador_nuevo":                  "200 200 403 403 403 403 403",
    "compras:autorizador_editar":                 "200 200 403 403 403 403 403",
    "compras:orden_detalle[ajena]":               "200 200 404 200 403 403 403",
    "compras:orden_pdf[ajena]":                   "200 200 404 200 403 403 403",
    "compras:solicitud_detalle[ajena]":           "200 200 404 200 403 403 403",
    # Catálogos
    "catalogos:clientes":                         "200 200 200 403 403 403 403",
    "catalogos:cliente_nuevo":                    "200 200 200 403 403 403 403",
    "catalogos:cliente_detalle":                  "200 200 200 403 403 403 403",
    "catalogos:cliente_editar":                   "200 200 200 403 403 403 403",
    "catalogos:proveedores":                      "200 200 403 200 403 403 403",
    "catalogos:proveedor_nuevo":                  "200 200 403 200 403 403 403",
    "catalogos:proveedor_detalle":                "200 200 403 200 403 403 403",
    "catalogos:proveedor_editar":                 "200 200 403 200 403 403 403",
    "catalogos:productos":                        "200 200 200 200 200 200 403",
    "catalogos:producto_nuevo":                   "200 200 403 403 200 403 403",
    "catalogos:producto_detalle":                 "200 200 200 200 200 200 403",
    "catalogos:producto_editar":                  "200 200 403 403 200 403 403",
    "catalogos:importar":                         "200 200 403 403 403 403 403",
    "catalogos:importar_clientes":                "200 200 403 403 403 403 403",
    "catalogos:importar_proveedores":             "200 200 403 403 403 403 403",
    "catalogos:importar_productos":               "200 200 403 403 403 403 403",
    "catalogos:importar_fotos":                   "200 200 403 403 403 403 403",
    "catalogos:importar_cotizaciones_historicas": "200 200 403 403 403 403 403",
    "catalogos:importar_ot_historicas":           "200 200 403 403 403 403 403",
    "catalogos:importar_equipos":                 "200 200 403 403 403 403 403",
    "catalogos:importar_plantilla":               "200 200 403 403 403 403 403",
    "catalogos:historicos":                       "200 200 200 200 200 200 403",
    "catalogos:cliente_detalle[ajeno]":           "200 200 200 403 403 403 403",
    # Asistente: una conversación solo la abre su dueño (Dirección, en la siembra).
    "djangom_asistente:inicio":                   "200 200 200 200 200 403 403",
    "djangom_asistente:conversacion":             "200 404 404 404 404 403 403",
    # Reportes: una fila por clave. Existencias y cobranza piden costos; comisiones, comisiones.
    "reportes:inicio":                            "200 200 200 200 200 403 403",
    "reportes:reporte[ventas]":                   "200 200 200 200 403 403 403",
    "reportes:reporte[ventas-vendedor]":          "200 200 200 200 403 403 403",
    "reportes:reporte[ventas-producto]":          "200 200 200 200 403 403 403",
    "reportes:reporte[cotizado]":                 "200 200 200 200 403 403 403",
    "reportes:reporte[existencias]":              "200 200 403 200 403 403 403",
    "reportes:reporte[kardex]":                   "200 200 200 200 200 403 403",
    "reportes:reporte[vencidos]":                 "200 200 200 200 200 403 403",
    "reportes:reporte[ordenes-trabajo]":          "200 200 200 200 200 403 403",
    "reportes:reporte[equipos-entregados]":       "200 200 200 200 200 403 403",
    "reportes:reporte[compras-proveedor]":        "200 200 403 200 200 403 403",
    "reportes:reporte[cobranza]":                 "200 200 403 200 403 403 403",
    "reportes:reporte[comisiones]":               "200 200 200 403 403 403 403",
    # Finanzas. DECISIÓN ABIERTA: Compras ve Costos.
    "finanzas:costos":                            "200 200 403 403 403 403 403",
    "finanzas:costo_detalle":                     "200 200 403 403 403 403 403",
    "finanzas:comisiones":                        "200 200 200 403 403 403 403",
    "finanzas:esquemas":                          "200 200 403 403 403 403 403",
    "finanzas:esquema_nuevo":                     "200 200 403 403 403 403 403",
    "finanzas:esquema_editar":                    "200 200 403 403 403 403 403",
}  # fmt: skip

# Lo que cada rol no debe ver, en ninguna ruta, ni en HTML, PDF o Excel. Dirección y Administración no tienen lista: ven todo.
_AJENOS_DE_VENTAS = {"cot_ajena", "borrador_ajeno", "oc_ajena", "rem_ajena", "lev_ajeno", "oportunidad_ajena", "historica_ajena"}
PROHIBIDOS = {
    "taller": frozenset({"costo", "precio", "utilidad", "margen", "comision", "interno"}),
    "ventas": frozenset({"costo", "utilidad"} | _AJENOS_DE_VENTAS),
    "compras": frozenset({"comision"}),
    "almacen": frozenset({"costo", "utilidad", "comision"}),
    # Del portal solo lo suyo: ni sus documentos llevan montos hoy.
    "cliente_portal": frozenset({"costo", "precio", "utilidad", "margen", "comision", "interno", "cliente_ajeno", "proveedor",
                                 "ot_ajena", "solicitud_ajena", "oc_propia"} | _AJENOS_DE_VENTAS),
}  # fmt: skip

# Accesos que parecen fuga. NO son lo correcto: la prueba principal los aparta para seguir vigilando lo demás, y cada uno
# tiene su `expectedFailure` abajo, que avisa al arreglarlos. Resolverlos es decisión de COEBSA o un arreglo aparte.
SOSPECHAS_CODIGO = {}
SOSPECHAS_TEXTO = {
    # nucleo.alcance dice que quien vende no ve el costo «ni en lo suyo»; el CRM le pinta la columna «Venta y costo».
    "ventas_ve_costo_en_crm": [
        ("ventas", "comercial:crm", "costo"),
        ("ventas", "comercial:crm_exportar", "costo"),
        ("ventas", "comercial:oportunidad_detalle", "costo"),
    ],
    # El costo unitario de cada pieza del acoplamiento. Ventas lo captura (Almacén ya no ve cotizaciones).
    "acoplamiento_muestra_costo": [
        ("ventas", "comercial:cotizacion_acoplamiento", "costo"),
    ],
    # El kardex del producto y su reporte listan cada movimiento con su documento, de cualquier vendedor. Taller también
    # abre el kardex con esos folios, aunque no tiene cotizaciones ni remisiones.
    "kardex_muestra_documentos_ajenos": [
        ("ventas", "almacen:producto_kardex", "rem_ajena"),
        ("ventas", "almacen:producto_kardex?exportar=xlsx", "rem_ajena"),
        ("ventas", "reportes:reporte[kardex]", "rem_ajena"),
        ("ventas", "reportes:reporte[kardex]?formato=xlsx", "rem_ajena"),
        ("ventas", "reportes:reporte[kardex]?formato=pdf", "rem_ajena"),
    ],
}

# Fuera del recorrido. El admin son 230 rutas tras is_staff, y ningún rol lo es (test_ningun_rol_entra_al_admin); entrar,
# salir y salud no dependen del rol.
FUERA_DE_LA_MATRIZ = ("admin:", "login", "logout", "salud")

# Con esta cabecera un @require_POST responde 405 de verdad; sin ella, SoloPostAPantallaMiddleware lo vuelve un 302.
SOLO_POST = frozenset("""compras:factura_cancelar compras:factura_pagar almacen:apartado_avanzar almacen:apartado_entregar almacen:no_inventariado_avanzar almacen:no_inventariado_cancelar almacen:no_inventariado_convertir almacen:no_inventariado_entrada almacen:no_inventariado_salida almacen:conteo_aplicar almacen:conteo_cancelar almacen:conteo_capturar almacen:conteo_quitar almacen:material_compra almacen:material_surtir cambiar_barra cambiar_empresa cambiar_fondo cambiar_tema catalogos:cliente_activo catalogos:cliente_rapido catalogos:direccion_editar catalogos:direccion_nueva catalogos:direccion_quitar catalogos:equivalencia_nueva catalogos:equivalencia_quitar catalogos:persona_editar catalogos:persona_nueva catalogos:persona_quitar catalogos:producto_solicitar catalogos:proveedor_activo catalogos:proveedor_rapido comercial:alerta_duplicada_resolver comercial:cotizacion_borrador_eliminar comercial:cotizacion_calcular comercial:cotizacion_duplicar comercial:cotizacion_estado comercial:cotizacion_levantamiento comercial:cotizacion_version comercial:crm_tablero_mover comercial:etapa_eliminar comercial:levantamiento_archivo_quitar comercial:levantamiento_archivos comercial:levantamiento_enlace comercial:levantamiento_estado comercial:motivo_perdida_eliminar comercial:oportunidad_adjunto_quitar comercial:oportunidad_adjunto_subir comercial:oportunidad_desligar comercial:oportunidad_editar comercial:oportunidad_ganar comercial:oportunidad_ligar comercial:oportunidad_mover comercial:oportunidad_perder comercial:oportunidad_reabrir comercial:oportunidad_seguimiento comercial:proxima_accion_eliminar comercial:resultado_eliminar comercial:solicitud_portal_visita comercial:solicitudes_portal_accion compras:orden_autorizar compras:orden_calcular compras:orden_cancelar compras:orden_enviar compras:solicitar_minimos compras:solicitud_estado compras:solicitud_urgente configuracion:familia_eliminar configuracion:solicitud_aprobar configuracion:solicitud_eliminar configuracion:usuario_activo configuracion:usuario_eliminar configuracion:usuario_permisos configuracion:usuario_restablecer djangom_adjuntos:archivar djangom_adjuntos:reemplazar djangom_adjuntos:subir djangom_asistente:aprobar djangom_asistente:borrar djangom_asistente:enviar djangom_vistas:borrar djangom_vistas:editar djangom_vistas:guardar finanzas:comision_pagar finanzas:comisiones_cerrar finanzas:costo_cobro finanzas:costo_confirmar finanzas:costo_corregir operacion:equipo_archivo operacion:equipo_archivo_quitar operacion:equipo_estado operacion:equipo_firma operacion:equipo_firma_borrar operacion:equipo_revision operacion:equipo_servicio operacion:equipo_servicio_quitar operacion:ot_acta operacion:ot_cancelar operacion:ot_compra operacion:ot_equipo_duplicar operacion:ot_equipo_guardar operacion:ot_equipo_nuevo operacion:ot_equipo_quitar operacion:ot_estado operacion:ot_faltante operacion:ot_faltante_atender operacion:ot_faltante_comprar operacion:ot_foto operacion:ot_material operacion:ot_material_apartar operacion:ot_material_cancelar operacion:ot_material_surtir operacion:ot_nota operacion:ot_terminar operacion:remision_cancelar operacion:remision_devolver operacion:remision_facturar operacion:remision_firma_borrar operacion:remision_recibido operacion:remision_salida portal:solicitar""".split())

# Variantes de una ruta: heredan el código de su fila, pero sus textos se revisan aparte. Aquí viven el Excel y los tabs.
VARIANTES = {
    "buscar": ("q=Centinela", "q=COE-"),
    "djangom_paleta:buscar": ("q=Centinela", "q=COE-", "q=MZ-0001"),
    "comercial:cotizacion_pdf": ("fotos=1",),
    "catalogos:clientes": ("exportar=1",),
    "catalogos:proveedores": ("exportar=1",),
    "catalogos:productos": ("exportar=1",),
    "catalogos:cliente_detalle": tuple(f"pestana={p}" for p in ("cotizaciones", "ot", "remisiones", "equipos", "base", "historicos", "portal", "historial")),  # noqa: E501
    "catalogos:proveedor_detalle": ("pestana=ordenes", "pestana=historial"),
    "catalogos:producto_detalle": ("pestana=historial", "pestana=movimientos", "pestana=compras"),
    "catalogos:historicos": ("pestana=ot",),
    "almacen:inventario": ("exportar=xlsx", "pestana=material"),
    "almacen:movimientos": ("exportar=xlsx",),
    "almacen:producto_kardex": ("exportar=xlsx",),
    "almacen:conteo": ("exportar=xlsx",),
    "almacen:reporte": ("exportar=xlsx", "exportar=pdf"),
    "finanzas:comisiones": ("formato=xlsx",),
    "reportes:reporte": ("formato=xlsx", "formato=pdf"),
    "portal:inicio": tuple(f"pestana={p}" for p in ("equipos", "remisiones", "visita", "solicitudes")),
}

# Parámetros de cada ruta, resueltos a lo sembrado. Sin entrada aquí, una ruta con parámetros se reporta como nueva.
PARAMETROS = {
    "configuracion:razon_editar": lambda d: [d.coe.pk],
    "configuracion:terminos_editar": lambda d: [d.terminos.pk],
    "configuracion:usuario_editar": lambda d: [d.gestionado.pk],
    "configuracion:familia_editar": lambda d: [d.familia.pk],
    "levantamiento_publico": lambda d: [d.token],
    "djangom_adjuntos:objeto": lambda d: [d.ct_cliente, d.cliente.pk],
    "djangom_adjuntos:zip": lambda d: [d.ct_cliente, d.cliente.pk],
    "djangom_adjuntos:descargar": lambda d: [d.adjunto_cliente.pk],
    "media": lambda d: [d.adjunto_cliente.archivo.name],
    "comercial:levantamiento_detalle": lambda d: [d.lev.pk],
    "comercial:levantamiento_archivo": lambda d: [d.lev.pk, d.adjunto_lev.pk],
    "comercial:portal_cliente": lambda d: [d.cliente.pk],
    "comercial:cotizacion_detalle": lambda d: [d.cot.pk],
    "comercial:cotizacion_pdf": lambda d: [d.cot.pk],
    "comercial:cotizacion_editar": lambda d: [d.borrador.pk],
    "comercial:cotizacion_acoplamiento": lambda d: [d.borrador.pk, d.partida.pk],
    "comercial:cotizacion_producto_acoplamiento": lambda d: [d.producto.pk],
    "comercial:cotizacion_convertir": lambda d: [d.cot_por_aceptar.pk],
    "comercial:oportunidad_detalle": lambda d: [d.oportunidad.pk],
    "comercial:oportunidad_adjunto": lambda d: [d.oportunidad.pk, d.adjunto_oportunidad.pk],
    "comercial:etapa_editar": lambda d: [d.etapas["Primera llamada"].pk],
    "comercial:resultado_editar": lambda d: [d.resultado.pk],
    "comercial:motivo_perdida_editar": lambda d: [d.motivo.pk],
    "comercial:proxima_accion_editar": lambda d: [d.proxima.pk],
    "operacion:ot_detalle": lambda d: [d.ot.pk],
    "operacion:ot_editar": lambda d: [d.ot.pk],
    "operacion:ot_pdf": lambda d: [d.ot.pk],
    "operacion:ot_foto_ver": lambda d: [d.ot.pk, d.foto_ot.pk],
    "operacion:equipo_detalle": lambda d: [d.acta.pk],
    "operacion:equipo_archivo_ver": lambda d: [d.acta.pk, d.adjunto_acta.pk],
    "operacion:equipo_pdf": lambda d: [d.acta.pk],
    "operacion:remision_detalle": lambda d: [d.rem.pk],
    "operacion:remision_editar": lambda d: [d.rem_borrador.pk],
    "operacion:remision_pdf": lambda d: [d.rem.pk],
    "operacion:instalado_nuevo": lambda d: [d.cliente.pk],
    "operacion:instalado_editar": lambda d: [d.instalado.pk],
    "almacen:apartado_liberar": lambda d: [d.apartado.pk],
    "almacen:conteo": lambda d: [d.conteo.pk],
    "almacen:marca": lambda d: [d.marca.pk],
    "almacen:ubicacion": lambda d: [d.ubicacion.pk],
    "almacen:producto_kardex": lambda d: [d.producto.pk],
    "almacen:no_inventariado_detalle": lambda d: [d.especial.pk],
    "compras:solicitud_detalle": lambda d: [d.solicitud.pk],
    "compras:orden_detalle": lambda d: [d.oc_recibida.pk],
    "compras:factura": lambda d: [d.factura_prov.pk],
    "compras:orden_editar": lambda d: [d.oc.pk],
    "compras:orden_recibir": lambda d: [d.oc_por_recibir.pk],
    "compras:orden_pdf": lambda d: [d.oc_recibida.pk],
    "compras:autorizador_editar": lambda d: [d.autorizador.pk],
    "catalogos:cliente_detalle": lambda d: [d.cliente.pk],
    "catalogos:cliente_editar": lambda d: [d.cliente.pk],
    "catalogos:proveedor_detalle": lambda d: [d.proveedor.pk],
    "catalogos:proveedor_editar": lambda d: [d.proveedor.pk],
    "catalogos:producto_detalle": lambda d: [d.producto.pk],
    "catalogos:producto_editar": lambda d: [d.producto.pk],
    "catalogos:importar_plantilla": lambda d: ["cotizaciones"],
    "djangom_asistente:conversacion": lambda d: [d.conversacion.pk],
    "reportes:reporte": lambda d: ["ventas"],
    "finanzas:costo_detalle": lambda d: [d.costo.pk],
    "finanzas:esquema_editar": lambda d: [d.esquema.pk],
}

# La misma ruta sobre otro objeto, como fila propia: lo del vendedor ajeno y los documentos de un proveedor.
FILAS_EXTRA = {
    "comercial:cotizacion_detalle[ajena]": ("comercial:cotizacion_detalle", lambda d: [d.cot_ajena.pk]),
    "comercial:cotizacion_pdf[ajena]": ("comercial:cotizacion_pdf", lambda d: [d.cot_ajena.pk]),
    "comercial:cotizacion_editar[ajena]": ("comercial:cotizacion_editar", lambda d: [d.borrador_ajeno.pk]),
    "comercial:cotizacion_acoplamiento[ajena]": ("comercial:cotizacion_acoplamiento", lambda d: [d.borrador_ajeno.pk, d.partida_ajena.pk]),  # noqa: E501
    "comercial:oportunidad_detalle[ajena]": ("comercial:oportunidad_detalle", lambda d: [d.oportunidad_ajena.pk]),
    "comercial:levantamiento_detalle[ajeno]": ("comercial:levantamiento_detalle", lambda d: [d.lev_ajeno.pk]),
    "operacion:remision_detalle[ajena]": ("operacion:remision_detalle", lambda d: [d.rem_ajena.pk]),
    "operacion:remision_pdf[ajena]": ("operacion:remision_pdf", lambda d: [d.rem_ajena.pk]),
    "compras:orden_detalle[ajena]": ("compras:orden_detalle", lambda d: [d.oc_ajena.pk]),
    "compras:orden_pdf[ajena]": ("compras:orden_pdf", lambda d: [d.oc_ajena.pk]),
    "operacion:ot_detalle[ajena]": ("operacion:ot_detalle", lambda d: [d.ot_ajena.pk]),
    "operacion:ot_pdf[ajena]": ("operacion:ot_pdf", lambda d: [d.ot_ajena.pk]),
    "compras:solicitud_detalle[ajena]": ("compras:solicitud_detalle", lambda d: [d.solicitud_ajena.pk]),
    "catalogos:cliente_detalle[ajeno]": ("catalogos:cliente_detalle", lambda d: [d.cliente_ajeno.pk]),
    "djangom_adjuntos:objeto[proveedor]": ("djangom_adjuntos:objeto", lambda d: [d.ct_proveedor, d.proveedor.pk]),
    "djangom_adjuntos:zip[proveedor]": ("djangom_adjuntos:zip", lambda d: [d.ct_proveedor, d.proveedor.pk]),
    "djangom_adjuntos:descargar[proveedor]": ("djangom_adjuntos:descargar", lambda d: [d.adjunto_proveedor.pk]),
}



def _archivo(nombre="centinela.txt"):
    return SimpleUploadedFile(nombre, b"contenido", content_type="text/plain")


def _cuenta(rol, correo):
    cuenta = get_user_model().objects.create_user(username=correo, email=correo, password="x-no-importa-123")
    permisos.asignar_rol(cuenta, rol)
    return cuenta


def _con_miles(valor: str) -> str:
    return f"{D(valor):,.2f}"


class Siembra:
    """Dos juegos de documentos, uno del vendedor que recorre y otro de un vendedor ajeno. Las rutas con parámetro se
    resuelven siempre al juego propio; el ajeno sirve para el alcance y para los textos prohibidos."""

    def __init__(self):
        self.coe = fabrica.razon("COE")
        self.etapas = fabrica.etapas()
        self.usuarios = {rol: _cuenta(rol, f"{rol}@matriz.mx") for rol in ROLES}
        self.dir = self.usuarios["direccion"]
        self.vendedor = self.usuarios["ventas"]
        self.ajeno = _cuenta("ventas", "ajeno@matriz.mx")
        self.gestionado = _cuenta("taller", "gestionado@matriz.mx")
        self._catalogos()
        self._comercial()
        self._operacion()
        self._compras()
        self._finanzas()
        self._portal()
        self._varios()

    def _catalogos(self):
        self.cliente = fabrica.cliente("Cliente Centinela Propio")
        self.cliente_ajeno = fabrica.cliente(CLIENTE_AJENO)
        self.proveedor = fabrica.proveedor(PROVEEDOR)
        # Precio y costo cambian tras el alta para que también queden en el historial del producto.
        self.producto = fabrica.producto("MZ-0001-01", precio="1", costo="1")
        catalogo.actualizar_producto(self.producto, {"precio": PRECIO, "costo": COSTO}, self.dir)
        self.producto.refresh_from_db()
        FichaProducto.objects.update_or_create(producto=self.producto, defaults={"margen_sugerido": D(MARGEN)})
        fabrica.existencia(self.producto, self.coe, "20", COSTO)
        self.equivalencia = Equivalencia.objects.create(producto=self.producto, clave_alterna="ALT-1")
        self.marca = Marca.objects.create(nombre="Marca Centinela")
        self.ubicacion = Ubicacion.objects.create(almacen=almacen_de(self.coe), clave="U-1")
        self.persona = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Persona Centinela")
        self.direccion = Direccion.objects.create(contacto=self.cliente, calle="Calle Centinela", cp="44100")
        self.terminos = TerminosCondiciones.objects.create(nombre="Términos", texto="Texto de términos")
        self.familia = Familia.objects.create(nombre="Familia Centinela")
        self.instalado = EquipoInstalado.objects.create(cliente=self.cliente, marca="Goulds", numero_serie="MZ-SN-1")
        self.conteo = inventario.crear_conteo(almacen_de(self.coe), usuario=self.dir)
        # Material no inventariado: una pieza especial con existencia y una salida reservada; otra sin movimientos.
        self.especial = fabrica.producto("MZ-ESP-01", inventariable=False)
        self.especial_libre = fabrica.producto("MZ-ESP-02", inventariable=False)
        noinv.registrar_entrada(self.especial, self.coe, self.dir, cantidad=5, motivo="Matriz")
        self.salida_noinv = noinv.registrar_salida(self.especial, self.coe, self.dir, cantidad=1, motivo="Matriz")
        # Un producto pedido desde una cotización, por aprobar.
        self.solicitud = catalogos_servicios.solicitar_producto(self.vendedor, nombre="Producto Solicitado Centinela")

    def _cotizacion(self, vendedor, cliente, *, aceptar=True):
        partida = {"producto": self.producto, "cantidad": 1, "notas_internas": INTERNO}
        cot = comercial.guardar_cotizacion(None, vendedor, razon_social=self.coe, partidas=[partida],
                                           datos={"cliente": cliente, "vendedor": vendedor})  # fmt: skip
        if aceptar:
            cot = comercial.cambiar_estado(cot, vendedor, "enviada")
            comercial.convertir(cot, vendedor, oc_cliente="OC-MZ", acciones=[])
            cot.refresh_from_db()
        return cot

    def _oportunidad(self, vendedor, cliente, titulo):
        return crm.crear_oportunidad(vendedor, razon_social=self.coe, ficha={}, datos={
            "titulo": titulo, "contacto": cliente, "monto": D(PRECIO), "moneda": "MXN",
            "etapa": self.etapas["Primera llamada"]})  # fmt: skip

    def _comercial(self):
        EsquemaComision.objects.create(nombre="General", tipo=TipoEsquema.VENTA, porcentaje=D("2"))
        self.cot = self._cotizacion(self.vendedor, self.cliente)
        self.cot_ajena = self._cotizacion(self.ajeno, self.cliente_ajeno)
        self.borrador = self._cotizacion(self.vendedor, self.cliente, aceptar=False)
        self.borrador_ajeno = self._cotizacion(self.ajeno, self.cliente_ajeno, aceptar=False)
        self.partida = self.borrador.venta.partidas.get()
        self.partida_ajena = self.borrador_ajeno.venta.partidas.get()
        Componente.objects.create(partida=self.partida, descripcion="Motor", costo_unitario=D(COSTO))
        self.cot_por_aceptar = comercial.cambiar_estado(self._cotizacion(self.vendedor, self.cliente, aceptar=False),
                                                        self.vendedor, "enviada")  # fmt: skip
        # La que nació de la cotización aceptada: es la que trae venta y costo a la ficha del CRM.
        self.oportunidad = crm.oportunidad_de(self.cot)
        self.oportunidad_ajena = self._oportunidad(self.ajeno, self.cliente_ajeno, OPORTUNIDAD_AJENA)
        self.adjunto_oportunidad = adjuntos.subir(self.oportunidad, _archivo(), self.vendedor)
        self.lev = comercial.crear_levantamiento(self.vendedor, razon_social=self.coe,
                                                 datos={"cliente": self.cliente, "empresa": "Lev Centinela"})  # fmt: skip
        self.lev_ajeno = comercial.crear_levantamiento(self.ajeno, razon_social=self.coe,
                                                       datos={"cliente": self.cliente_ajeno})  # fmt: skip
        self.adjunto_lev = adjuntos.subir(self.lev, _archivo(), self.vendedor)
        self.token = comercial.generar_enlace(self.lev, self.vendedor)
        self.resultado = ResultadoSeguimiento.objects.create(nombre="Resultado Centinela")
        self.proxima = ProximaAccion.objects.create(nombre="Próxima Centinela")
        self.motivo = MotivoPerdida.objects.create(nombre="Motivo Centinela")
        self.historica = CotizacionHistorica.objects.create(folio="H-COT-1", cliente=self.cliente, razon_social=self.coe,
                                                            total=D(PRECIO))  # fmt: skip
        CotizacionHistorica.objects.create(folio=HISTORICA_AJENA, cliente=self.cliente_ajeno, vendedor=self.ajeno,
                                           razon_social=self.coe, total=D(PRECIO))  # fmt: skip
        OrdenTrabajoHistorica.objects.create(folio="H-OT-1", cliente=self.cliente, bomba="Bomba histórica")

    def _ot(self, vendedor, cliente, cotizacion):
        ot = operacion.crear_ot(vendedor, razon_social=self.coe, datos={
            "cliente": cliente, "cotizacion": cotizacion, "vendedor": vendedor, "descripcion": "Ensamble"})  # fmt: skip
        operacion.guardar_equipo(ot, self.dir, {"bomba": "Bomba Centinela"})
        operacion.agregar_material(ot, self.dir, cantidad=1, producto=self.producto)
        return ot

    def _remision(self, vendedor, cliente, *, salida=True):
        rem = operacion.guardar_remision(None, vendedor, razon_social=self.coe,
                                         datos={"cliente": cliente, "tipo": "venta"},
                                         partidas=[{"producto": self.producto, "cantidad": 1,
                                                    "precio_unitario": PRECIO}])  # fmt: skip
        if salida:
            operacion.confirmar_salida(rem, self.dir)
        return rem

    def _operacion(self):
        self.ot = self._ot(self.vendedor, self.cliente, self.cot)
        self.ot_ajena = self._ot(self.ajeno, self.cliente_ajeno, self.cot_ajena)
        self.foto_ot = adjuntos.subir(self.ot, _archivo("foto.txt"), self.dir)
        servicios_faltantes.reportar_faltante(self.ot, self.dir, [{"tipo": "otro", "descripcion": "Base", "cantidad": 1}])
        self.rem = self._remision(self.vendedor, self.cliente)
        self.rem_ajena = self._remision(self.ajeno, self.cliente_ajeno)
        self.rem_borrador = self._remision(self.vendedor, self.cliente, salida=False)
        self.acta = servicios_equipos.crear_acta(self.dir, razon_social=self.coe,
                                                 datos={"cliente": self.cliente})  # fmt: skip
        self.adjunto_acta = adjuntos.subir(self.acta, _archivo(), self.dir)

    def _oc(self, ot, cotizacion):
        solicitud = compras.crear_solicitud(self.dir, razon_social=self.coe, orden_trabajo=ot, cotizacion=cotizacion,
                                            partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        compras.cambiar_estado_solicitud(solicitud, self.dir, "autorizada")
        orden = compras.oc_desde_solicitudes(self.dir, razon_social=self.coe, proveedor=self.proveedor,
                                             solicitudes=[solicitud])  # fmt: skip
        partida = orden.partidas.get()
        partida.costo_unitario = D(COSTO)
        partida.save(update_fields=["costo_unitario"])
        return solicitud, orden

    def _compras(self):
        self.autorizador = Autorizador.objects.create(usuario=self.dir)
        self.solicitud, self.oc = self._oc(self.ot, self.cot)
        self.solicitud_ajena, self.oc_ajena = self._oc(self.ot_ajena, self.cot_ajena)
        # Una segunda orden propia, ya recibida: la recepción deja costo en la ficha y en la bitácora.
        _, self.oc_recibida = self._oc(self.ot, self.cot)
        compras.autorizar_oc(self.oc_recibida, self.dir)
        compras.enviar_oc(self.oc_recibida, self.dir)
        _, self.oc_por_recibir = self._oc(self.ot, self.cot)
        compras.autorizar_oc(self.oc_por_recibir, self.dir)
        compras.enviar_oc(self.oc_por_recibir, self.dir)
        compras.recibir_oc(self.oc_recibida, self.dir, {p.pk: D("1") for p in self.oc_recibida.partidas.all()},
                           factura="F-MZ")  # fmt: skip
        # Una factura del proveedor sin orden, con su partida al costo centinela (Compras › Facturas).
        self.factura_prov = servicios_facturas.registrar(
            self.dir, self.coe, {"proveedor": self.oc_recibida.proveedor, "folio": "F-MZ", "fecha": date.today(),
                                 "subtotal": "100", "total": "100", "moneda": self.oc_recibida.moneda},
            partidas=[{"producto": self.producto, "cantidad": 1, "costo_unitario": COSTO}],
        )  # fmt: skip

    def _finanzas(self):
        self.costo = CostoVenta.objects.get(cotizacion_raiz=self.cot.raiz)
        self.costo_ajeno = CostoVenta.objects.get(cotizacion_raiz=self.cot_ajena.raiz)
        self.esquema = EsquemaComision.objects.get(nombre="General")
        self.comision = Comision.objects.filter(costo_venta=self.costo).first()

    def _portal(self):
        comercial.activar_portal(self.cliente, self.dir)
        comercial.guardar_pieza_portal(self.cliente, self.dir, producto=self.producto)
        ligar_cuenta_portal(self.cliente, self.dir, self.usuarios["cliente_portal"].email)
        self.visita = visitas_portal.solicitar_visita(self.usuarios["cliente_portal"], tipo="revision_tecnica",
                                                      prioridad="urgente", descripcion="Visita", contacto_telefono="3312345678")  # fmt: skip

    def _varios(self):
        self.conversacion = Conversacion.objects.create(usuario=self.dir, titulo="Conversación")
        self.ct_cliente = ContentType.objects.get_for_model(self.cliente).pk
        self.adjunto_cliente = adjuntos.subir(self.cliente, _archivo(), self.dir)
        self.ct_proveedor = self.ct_cliente  # clientes y proveedores son el mismo modelo: Contacto
        self.adjunto_proveedor = adjuntos.subir(self.proveedor, _archivo(), self.dir)
        self.apartado = apartar(self.producto, 1, origen=Origen.COTIZACION, razon_social=self.coe, usuario=self.dir,
                                cliente=self.cliente, cotizacion=self.cot)  # fmt: skip


def _nombres(patrones, ns=""):
    """(nombre, patrón) de las rutas con nombre, en el orden del URLconf."""
    for patron in patrones:
        if isinstance(patron, URLResolver):
            yield from _nombres(patron.url_patterns, f"{ns}{patron.namespace}:" if patron.namespace else ns)
        elif isinstance(patron, URLPattern) and patron.name:
            yield f"{ns}{patron.name}", patron


def rutas_del_proyecto() -> dict[str, URLPattern]:
    """{nombre: patrón}. Un nombre repetido es un «en construcción» sombreado: gana el primero, como al resolver."""
    rutas = {}
    for nombre, patron in _nombres(get_resolver().url_patterns):
        if not nombre.startswith(FUERA_DE_LA_MATRIZ):
            rutas.setdefault(nombre, patron)
    return rutas


def _sin_objeto(patron: URLPattern) -> list:
    """Parámetros de relleno: una ruta de solo POST responde 405 antes de buscar el objeto."""
    return [1 if isinstance(c, IntConverter) else "x" for c in patron.pattern.converters.values()]


def _texto(respuesta) -> str:
    """Todo lo legible de la respuesta: HTML, el HTML de un PDF, o las celdas de un Excel."""
    contenido = b"".join(respuesta.streaming_content) if respuesta.streaming else respuesta.content
    if contenido[:2] == b"PK":
        try:
            libro = load_workbook(BytesIO(contenido), read_only=True, data_only=True)
        except (BadZipFile, InvalidFileException, KeyError):
            # Una descarga .zip de adjuntos no es Excel: se revisa lo que lleva, para no dar por limpio lo no leído.
            with ZipFile(BytesIO(contenido)) as archivo:
                return "\n".join(archivo.read(n).decode(errors="ignore") for n in archivo.namelist())
        return "\n".join(str(c) for hoja in libro for fila in hoja.iter_rows(values_only=True) for c in fila if c is not None)
    return contenido.decode(errors="ignore")


def _html_en_vez_de_pdf(html):
    return html.encode()


def _filas(d) -> list[tuple[str, str, list, str]]:
    """(fila de la tabla, ruta, parámetros, consulta fija). Un reporte es una fila por clave: cada uno trae su permiso."""
    filas = []
    for nombre, patron in rutas_del_proyecto().items():
        if nombre in SOLO_POST or (patron.pattern.converters and nombre not in PARAMETROS):
            continue
        if nombre == "reportes:reporte":
            filas += [(f"{nombre}[{r.clave}]", nombre, [r.clave], "clave=MZ-0001-01" if r.clave == "kardex" else "")
                      for r in REPORTES]  # fmt: skip
        else:
            filas.append((nombre, nombre, PARAMETROS[nombre](d) if nombre in PARAMETROS else [], ""))
    filas += [(fila, nombre, args(d), "") for fila, (nombre, args) in FILAS_EXTRA.items()]
    return filas


class Recorrido(Base):
    """Recorre una sola vez y guarda, por rol y etiqueta (fila más variante), el código y los centinelas hallados."""

    @classmethod
    def setUpTestData(cls):
        cls.d = Siembra()
        cls.centinelas = cls._centinelas()
        cls.plan = [
            (fila, f"{fila}?{variante}" if variante else fila,
             reverse(nombre, args=args) + "?" + "&".join(filter(None, (consulta, variante))))
            for fila, nombre, args, consulta in _filas(cls.d) for variante in ("", *VARIANTES.get(nombre, ()))
        ]  # fmt: skip
        cls.visto = cls._recorrer()

    @classmethod
    def _centinelas(cls):
        d = cls.d
        por_folio = {"cot_propia": d.cot, "oc_propia": d.oc_recibida, "rem_propia": d.rem, "cot_ajena": d.cot_ajena,
                     "borrador_ajeno": d.borrador_ajeno, "ot_ajena": d.ot_ajena, "oc_ajena": d.oc_ajena,
                     "rem_ajena": d.rem_ajena, "solicitud_ajena": d.solicitud_ajena, "lev_ajeno": d.lev_ajeno}  # fmt: skip
        comision = d.comision.monto_comision
        return {
            "costo": (COSTO, _con_miles(COSTO)),
            "precio": (PRECIO, _con_miles(PRECIO)),
            "utilidad": (UTILIDAD, _con_miles(UTILIDAD)),
            "margen": (MARGEN,),
            "comision": (f"{comision:.2f}", f"{comision:,.2f}"),
            "interno": (INTERNO,),
            "cliente_ajeno": (CLIENTE_AJENO,),
            "proveedor": (PROVEEDOR,),
            "oportunidad_ajena": (OPORTUNIDAD_AJENA,),
            "historica_ajena": (HISTORICA_AJENA,),
            # Un folio cuenta si sale entero, no dentro de otro código: la cotización «00002» no es el movimiento de
            # inventario «INV-000002» que la remisión propia enseña con su liga al kárdex.
            **{clave: (re.compile(rf"(?<![0-9A-Za-z]){re.escape(doc.folio)}(?![0-9A-Za-z])"),)
               for clave, doc in por_folio.items()},
        }

    @classmethod
    def _recorrer(cls) -> dict[tuple[str, str], tuple[int, frozenset[str]]]:
        visto = {}
        parches = [mock.patch(f"{modulo}.html_a_pdf", _html_en_vez_de_pdf) for modulo in MODULOS_CON_PDF]
        parches.append(mock.patch("reportes.urls_asistente.configurado", return_value=True))
        for parche in parches:
            parche.start()
        try:
            for rol in ROLES:
                cliente = Client(raise_request_exception=False)
                cliente.force_login(cls.d.usuarios[rol])
                for _fila, etiqueta, url in cls.plan:
                    r = cliente.get(url)
                    texto = _texto(r) if r.status_code == 200 else ""
                    hallados = {c for c, formas in cls.centinelas.items() if any(_aparece(f, texto) for f in formas)}
                    visto[rol, etiqueta] = (r.status_code, frozenset(hallados))
        finally:
            for parche in parches:
                parche.stop()
        return visto


def _aparece(forma, texto: str) -> bool:
    """Un centinela es un texto que se busca tal cual o un patrón compilado (los folios, enteros)."""
    return bool(forma.search(texto)) if isinstance(forma, re.Pattern) else forma in texto


def _sin_declarar(rutas, filas, tabla, solo_post) -> list[str]:
    """Lo que falta declarar: rutas sin fila ni SOLO_POST, y filas del recorrido (como un reporte nuevo) sin código."""
    con_fila = {fila.split("[")[0] for fila in tabla}
    faltan = [f"Ruta nueva sin declarar: «{nombre}». Agrégala a TABLA con su código por rol (y a PARAMETROS si lleva "
              f"parámetros), o a SOLO_POST si solo acepta POST."
              for nombre in rutas if nombre not in con_fila and nombre not in solo_post]  # fmt: skip
    faltan += [f"Fila sin código: «{fila}». Agrégala a TABLA." for fila in filas if fila not in tabla]
    return faltan


class MatrizDeRoles(Recorrido):
    def _codigo(self, rol, fila) -> int:
        return int(TABLA[fila].split()[ROLES.index(rol)])

    def test_toda_ruta_esta_declarada(self):
        faltan = _sin_declarar(rutas_del_proyecto(), {fila for fila, _, _ in self.plan}, TABLA, SOLO_POST)
        self.assertEqual(faltan, [], "\n" + "\n".join(faltan))

    def test_la_tabla_no_declara_rutas_que_ya_no_existen(self):
        rutas, filas = rutas_del_proyecto(), {fila for fila, _, _ in self.plan}
        self.assertEqual([f for f in TABLA if f not in filas], [])
        self.assertEqual(sorted(SOLO_POST - set(rutas)), [])

    def test_una_ruta_sin_declarar_se_reporta_con_su_nombre(self):
        faltan = _sin_declarar(["comercial:nueva"], ["reportes:reporte[nuevo]"], {}, frozenset())
        self.assertIn("«comercial:nueva»", faltan[0])
        self.assertIn("«reportes:reporte[nuevo]»", faltan[1])

    def test_solo_post_sigue_siendo_solo_post(self):
        """Con la cabecera de htmx, SoloPostAPantallaMiddleware deja pasar el 405: un GET nuevo se vería aquí."""
        rutas = rutas_del_proyecto()
        self.client.force_login(self.d.dir)
        with mock.patch("reportes.urls_asistente.configurado", return_value=True):
            codigos = {n: self.client.get(reverse(n, args=_sin_objeto(rutas[n])), headers={"hx-request": "true"}).status_code
                       for n in SOLO_POST}  # fmt: skip
        self.assertEqual({n: c for n, c in codigos.items() if c != 405}, {})

    def test_cada_rol_recibe_el_codigo_de_la_tabla(self):
        apartados = {(rol, fila): codigo for lista in SOSPECHAS_CODIGO.values() for rol, fila, codigo in lista}
        errores = []
        for fila, etiqueta, _ in self.plan:
            if fila not in TABLA:
                continue
            for rol in ROLES:
                visto, esperado = self.visto[rol, etiqueta][0], self._codigo(rol, fila)
                if visto != esperado and apartados.get((rol, fila)) != visto:
                    errores.append(f"{rol} en {etiqueta}: dio {visto}, la tabla dice {esperado}")
        self.assertEqual(errores, [], "\n" + "\n".join(errores))

    def test_ningun_rol_ve_sus_textos_prohibidos(self):
        apartados = {(rol, etiqueta, texto) for lista in SOSPECHAS_TEXTO.values() for rol, etiqueta, texto in lista}
        errores = []
        for (rol, etiqueta), (_, hallados) in self.visto.items():
            for texto in sorted(hallados & PROHIBIDOS.get(rol, frozenset())):
                if (rol, etiqueta, texto) not in apartados:
                    errores.append(f"{rol} ve «{texto}» en {etiqueta}")
        self.assertEqual(errores, [], "\n" + "\n".join(errores))

    def test_ningun_pdf_lleva_notas_internas(self):
        errores = [e for e, (_, hallados) in self.visto.items() if "pdf" in e[1] and "interno" in hallados]
        self.assertEqual(errores, [])

    def test_los_centinelas_si_salen_donde_deben(self):
        """Sin esto, un centinela mal sembrado o un formato distinto harían pasar todo sin revisar nada."""
        casos = [
            ("direccion", "catalogos:producto_detalle", {"precio", "costo", "margen"}),
            ("direccion", "catalogos:productos?exportar=1", {"precio", "costo"}),
            ("direccion", "comercial:cotizacion_pdf", {"precio", "cot_propia"}),
            ("direccion", "compras:orden_pdf", {"costo", "oc_propia", "proveedor"}),
            ("direccion", "compras:ordenes_exportar", {"costo", "oc_ajena"}),
            ("direccion", "operacion:remision_pdf", {"precio", "rem_propia"}),
            ("direccion", "reportes:reporte[ventas-vendedor]?formato=pdf", {"precio"}),
            ("direccion", "finanzas:costo_detalle", {"utilidad", "comision", "costo"}),
            ("direccion", "comercial:cotizacion_detalle", {"interno"}),
            ("ventas", "comercial:cotizacion_pdf", {"precio", "cot_propia"}),
            ("ventas", "compras:ordenes_exportar", {"oc_propia"}),
            ("ventas", "operacion:remisiones_exportar", {"rem_propia"}),
            ("taller", "operacion:ot_detalle", {"cot_propia"}),
            ("cliente_portal", "portal:inicio?pestana=remisiones", {"rem_propia"}),
        ]
        faltan = [(rol, etiqueta, sorted(textos - self.visto[rol, etiqueta][1])) for rol, etiqueta, textos in casos
                  if textos - self.visto[rol, etiqueta][1]]  # fmt: skip
        self.assertEqual(faltan, [])

    def test_lo_ajeno_da_404_a_ventas_y_no_a_quien_si_lo_ve(self):
        fichas = ("comercial:cotizacion_detalle[ajena]", "comercial:cotizacion_pdf[ajena]",
                  "comercial:cotizacion_editar[ajena]", "comercial:cotizacion_acoplamiento[ajena]",
                  "comercial:oportunidad_detalle[ajena]", "comercial:levantamiento_detalle[ajeno]",
                  "operacion:remision_detalle[ajena]", "operacion:remision_pdf[ajena]",
                  "compras:orden_detalle[ajena]", "compras:orden_pdf[ajena]")  # fmt: skip
        for fila in fichas:
            with self.subTest(fila):
                self.assertEqual(self.visto["ventas", fila][0], 404)
                self.assertEqual(self.visto["direccion", fila][0], 200)
                self.assertEqual(self.visto["ventas", fila.split("[")[0]][0], 200)

    def test_el_excel_de_ventas_no_trae_lo_ajeno(self):
        for etiqueta, ajeno, propio in (("comercial:cotizaciones_exportar", "cot_ajena", "cot_propia"),
                                        ("operacion:remisiones_exportar", "rem_ajena", "rem_propia"),
                                        ("compras:ordenes_exportar", "oc_ajena", "oc_propia"),
                                        ("reportes:reporte[ventas]?formato=xlsx", "cot_ajena", None)):  # fmt: skip
            with self.subTest(etiqueta):
                codigo, hallados = self.visto["ventas", etiqueta]
                self.assertEqual(codigo, 200)
                self.assertNotIn(ajeno, hallados)
                if propio:
                    self.assertIn(propio, hallados)

    def test_ningun_rol_entra_al_admin(self):
        for rol in ROLES:
            with self.subTest(rol):
                self.client.force_login(self.d.usuarios[rol])
                self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    def test_decisiones_abiertas(self):
        """Taller pide compras desde la OT: la ruta es de solo POST y no entra al recorrido de GET. Hoy es así."""
        self.assertTrue(roles.bandera(self.d.usuarios["taller"], "solicitar_compra"))

    def _sin_sospecha(self, clave):
        for rol, fila, _ in SOSPECHAS_CODIGO.get(clave, ()):
            self.assertEqual(self.visto[rol, fila][0], self._codigo(rol, fila), f"{rol} en {fila}")
        for rol, etiqueta, texto in SOSPECHAS_TEXTO.get(clave, ()):
            self.assertNotIn(texto, self.visto[rol, etiqueta][1], f"{rol} en {etiqueta}")

    def test_cada_sospecha_sigue_viva(self):
        """Un arreglo parcial no voltea el `expectedFailure`: aquí se ve la entrada que ya sobra."""
        codigos = [(r, f, c) for lista in SOSPECHAS_CODIGO.values() for r, f, c in lista if self.visto[r, f][0] != c]
        textos = [e for lista in SOSPECHAS_TEXTO.values() for e in lista if e[2] not in self.visto[e[0], e[1]][1]]
        self.assertEqual(codigos + textos, [], "Ya no pasa: borra esa entrada de SOSPECHAS.")

    # Una por sospecha: al arreglar la aplicación pasa a «unexpected success» y hay que borrar su entrada y su prueba.
    @expectedFailure
    def test_sospecha_ventas_ve_costo_en_crm(self):
        self._sin_sospecha("ventas_ve_costo_en_crm")

    @expectedFailure
    def test_sospecha_acoplamiento_muestra_costo(self):
        self._sin_sospecha("acoplamiento_muestra_costo")

    @expectedFailure
    def test_sospecha_kardex_muestra_documentos_ajenos(self):
        self._sin_sospecha("kardex_muestra_documentos_ajenos")

