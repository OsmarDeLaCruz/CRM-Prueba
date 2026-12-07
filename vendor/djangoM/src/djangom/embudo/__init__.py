"""Embudo de ventas: oportunidades por etapas configurables, con tablero kanban, lista, detalle, pronóstico
ponderado, motivos de pérdida, tasa de conversión, tiempo en cada etapa y su interfaz.

Estado: en incubación (docs/dominio.md). Sin uso real todavía con este esquema. Toma reglas de tres giros:
gardenia (`Etapa` configurable con nombre, orden, color y «cuenta como venta», sembrada de forma idempotente),
cimejal (prospectos por etapa: `CambioEtapa` con la etapa inicial del alta, el embudo como foto de hoy y los flujos
aparte —hallazgo 1 de sus indicadores—, el diálogo de «No interesado» que pide el motivo antes de cerrar) y
Creativo (el cierre cuenta en el periodo de su último paso, no del primero; la gráfica de embudo por pasos).

App de Django (`djangom.embudo`, label `djangom_embudo`). Depende de djangom.contactos, djangom.tablero,
djangom.auditoria, djangom.permisos, djangom.ui, djangom.periodo, djangom.graficas, djangom.exportar (extra `excel`)
y djangom.importar; djangom.actividades y djangom.adjuntos son opcionales.

    INSTALLED_APPS = [..., "djangom.contactos", "djangom.tablero", "djangom.embudo"]
    urlpatterns = [..., path("oportunidades/", include("djangom.embudo.urls"))]
    DJANGOM = {"ADJUNTOS_MODELOS": ["djangom_embudo.oportunidad"]}     # documentos en el detalle (opcional)

    from djangom.embudo import servicios as embudo
    o = embudo.crear(request.user, {"titulo": "Equipo para planta", "contacto": cliente, "monto": Decimal("85000")})
    embudo.mover(o, etapa, request.user)                         # lo usa también el tablero
    embudo.perder(o, request.user, motivo, nota="Eligió otra opción")
    embudo.ganar(o, request.user)
    embudo.reabrir(o, request.user)

    from djangom.embudo.senales import oportunidad_ganada  # al ganar por cualquier ruta, en on_commit (senales)

    from djangom.embudo import indicadores
    indicadores.pronostico(qs, periodo)       # por mes de cierre: ganado + Σ monto × probabilidad de las abiertas

Modelos: Etapa (orden, probabilidad por defecto, tipo abierta|ganada|perdida, tono, activa), MotivoPerdida y
Oportunidad (models). La migración 0002 siembra etapas y motivos neutros si las tablas están vacías.

Enlace con la cotización: `Oportunidad.documento` es una referencia genérica (GenericFK con object_id de texto).
Con `DJANGOM["EMBUDO_CREAR_DOCUMENTO"] = "djangom.ventas.integraciones.cotizacion_de"` (una función
`(oportunidad, usuario) -> objeto`), el detalle muestra «Crear cotización»: llama a la función dentro de la
transacción, enlaza el objeto que devuelve y lleva a su `get_absolute_url()` si lo tiene. Con documento ya
enlazado no crea otro: se quita primero con «Quitar documento» (o `embudo.enlazar_documento` con documento null).
El botón y la acción piden además el permiso de EMBUDO_PERMISO_DOCUMENTO (la de ventas corre `ventas.crear`, que pide
`ventas.editar`). Lo que devuelve la función se enlaza sin pasar por EMBUDO_DOCUMENTOS_MODELOS: es código del CRM.

Permisos: módulo «embudo» (ver, editar, administrar) registrado en ready(). Ajustes (`DJANGOM`):
EMBUDO_ALCANCE_POR_RESPONSABLE (False; True: «solo mis oportunidades» para quien no administra el embudo),
EMBUDO_ORIGENES ([(valor, etiqueta)]: de dónde llegó la oportunidad), EMBUDO_MONEDAS (["MXN", "USD"]),
EMBUDO_CREAR_DOCUMENTO (None), EMBUDO_DOCUMENTOS_MODELOS (["djangom_ventas.venta"] si djangom.ventas está
instalado, si no []: los «app_label.modelo» que se pueden enlazar a mano como documento; lo que crea
EMBUDO_CREAR_DOCUMENTO no pasa por la lista), EMBUDO_PERMISO_DOCUMENTO («ventas.editar» si djangom.ventas está
instalado, si no "": el permiso «modulo.nivel» que piden «Crear cotización» y embudo.crear_documento además de
embudo.editar; vacío, sin revisión extra), EMBUDO_TEXTO_DOCUMENTO («Crear cotización»), EMBUDO_POR_PAGINA (50),
EMBUDO_TABLERO_LIMITE (20), EMBUDO_NOMBRE («Oportunidades», en el menú), EMBUDO_SECCION_CONTACTO (True: la sección
«Oportunidades» en el detalle del contacto), PLANTILLA_BASE.
"""
