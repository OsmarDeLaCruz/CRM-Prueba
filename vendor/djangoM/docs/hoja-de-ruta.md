# Hoja de ruta de djangoM

Fecha: 2026-10-16.
Sale de dos fuentes: los módulos de los ERP más usados y lo que ya existe probado en los tres CRM Django de Hatch (cimejal, Creativo, gardenia).

## Cómo se consume

djangoM es un paquete instalable (`djangom`), no una plantilla que se copia.
Copiar y adaptar ya hizo divergir hasta `escala_eje` entre cimejal y Creativo ([reporte de stack](file:///Users/v01/Chamba/reports/Stack%20para%20CRM%20y%20ERP%20a%20medida.md)), así que cada arreglo tiene que vivir en un solo lugar.

- Cada módulo es un subpaquete: `djangom.periodo`, `djangom.graficas`, `djangom.web`...
- Los que traen plantillas, estáticos o modelos son apps de Django y van en `INSTALLED_APPS`.
- Ajustes del proyecto en un solo diccionario `DJANGOM` de los settings (`djangom.conf.ajuste`).
- Dependencias pesadas como extras: `djangom[excel,pdf]`.
- Un CRM lo fija por etiqueta de git (`@v0.1.0`); en local se usa `uv add --editable ../djangoM`.
- Nada de marca, datos ni textos de giro de un cliente: paleta, íconos extra y límites se configuran desde el proyecto.

## Qué traen los ERP

Revisados: Odoo (Community y Enterprise), ERPNext, SAP Business One, NetSuite, Dynamics 365 Business Central, Zoho, y los mexicanos CONTPAQi, Aspel y Bind.
S = lo trae, P = parcial o add-on, N = no, ? = sin confirmar.

| Módulo | Odoo CE | Odoo EE | ERPNext | SAP B1 | NetSuite | BC | Zoho | CONTPAQi | Aspel | Bind |
|---|---|---|---|---|---|---|---|---|---|---|
| Contactos | S | S | S | S | S | S | S | S | S | S |
| CRM/embudo | S | S | S | S | S | P | S | N | N | N |
| Ventas: cotización y pedido | S | S | S | S | S | S | S | S | S | S |
| Compras | S | S | S | S | S | S | S | S | S | S |
| Inventario | S | S | S | S | S | S | S | S | S | S |
| Manufactura/BOM | S | S | S | S | P | S | P | N | S | S |
| Facturación/CxC | S | S | S | S | S | S | S | S | S | S |
| CxP | S | S | S | S | S | S | S | S | S | S |
| Contabilidad general | P | S | S | S | S | S | S | S | S | S |
| Bancos/conciliación | P | S | S | S | S | S | S | S | S | S |
| Gastos | S | S | S | P | S | P | S | N | N | P |
| Proyectos/tareas | S | S | S | S | S | S | S | N | N | P |
| Hojas de horas | S | S | S | P | S | S | S | N | N | N |
| RRHH | S | S | S | P | S | P | S | S | P | N |
| Nómina timbrada MX | N | P | P | N | P | N | N | S | S | P |
| Punto de venta | S | S | S | P | P | N | P | P | S | P |
| Servicio/tickets | P | S | S | S | S | S | S | N | N | N |
| Documentos/firma | P | S | P | P | S | P | S | P | N | P |
| Reportes/BI | P | S | S | S | S | S | S | P | P | S |
| CFDI 4.0, complemento de pago y cancelación | N | S | P | P | S | P | S | S | S | S |
| Contabilidad electrónica y DIOT | N | S | P | ? | ? | ? | ? | S | S | S |

Lo que un mexicano conoce (Bind, CONTPAQi Comercial, Aspel SAE) cubre justo ventas, compras, inventario, facturación, CxC y CxP, y deja contabilidad y nómina en productos aparte.

**Transversales que todos implementan como infraestructura, no por módulo:** permisos por rol y por fila, folios y series sin huecos, adjuntos a cualquier registro, bitácora de actividad y de cambios, actividades con fecha y responsable sobre cualquier registro, aprobaciones por monto, importar y exportar con validación previa, plantillas PDF, correo con el documento, multiempresa, multimoneda, impuestos por línea, campos personalizados.

**Capa fiscal MX:** CFDI 4.0 (Ingreso, Egreso, Traslado, Pago) con catálogos SAT, PUE contra PPD con complemento de pago (REP 2.0) a más tardar el día 5 del mes siguiente al cobro, cancelación con motivo 01-04, factura global para público en general, PAC por API.

Fuentes principales: [ediciones de Odoo](https://www.odoo.com/page/editions), [addons de Odoo 18](https://github.com/odoo/odoo/tree/18.0/addons), [Odoo México](https://www.odoo.com/documentation/18.0/applications/finance/fiscal_localizations/mexico.html), [ERPNext](https://docs.frappe.io/erpnext/introduction), [Business Central](https://learn.microsoft.com/en-us/dynamics365/business-central/), [BC CFDI](https://learn.microsoft.com/en-us/dynamics365/business-central/localfunctionality/mexico/electronic-invoicing), [NetSuite](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1542706311.html), [Zoho Books MX](https://www.zoho.com/es-mx/books/), [CONTPAQi](https://www.contpaqi.com/), [Bind](https://www.bind.com.mx/), [esquema de cancelación SAT](https://www.sat.gob.mx/minisitio/Factura/documentos/EsquemaCancelacionCFDI.pdf), [Anexo 24](https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2024/rmf/anexos/Anexo_24_RMF2024-22012024.pdf).
Lo de SAP B1 y Aspel viene en parte de distribuidores; las celdas `?`, el complemento de pago en BC y Carta Porte en los mexicanos quedan por confirmar.

## Qué ya tenemos probado

| Proyecto | Pruebas | Lo reciclable |
|---|---|---|
| cimejal | ~1,180 | Periodo con trimestre y barra, búsqueda sin acentos, vistas base JSON, middleware, motor de reportes, Excel y PDF, importador, `app.js` con borradores, agenda y tareas, archivos por registro, caché |
| Creativo | ~790 | Periodo con prefijo y aviso, gráficas SVG con H169, permisos por rol, vistas htmx, teléfonos MX, kanban con SortableJS, folios (`Consecutivo`), bitácoras de estado y de pago, indicadores |
| gardenia | 32 | Hoja editable tipo Excel con htmx, filtros con exportación, etapas de embudo, conector con token |

## Capas y orden

Cada fila es un módulo de djangoM.
**Origen** dice de dónde sale el código probado; «nuevo» significa que no hay código probado y se construye cuando un cliente lo pague.

### Capa 0: núcleo transversal

| Módulo | Contenido | Origen | Lote |
|---|---|---|---|
| `fechas` + `periodo` | Mes, trimestre, año, rango y atajos de calendario; barra con navegación; comparación con días cerrados | cimejal + Creativo | 1 |
| `graficas` | Escala modular del eje y SVG del servidor con paleta configurable | Creativo (H169) + cimejal | 1 |
| `texto` + `iconos` | Normalizar, búsqueda sin acentos, teléfonos MX, resaltado; `{% icon %}` | cimejal + Creativo + gardenia | 1 |
| `web` | Vistas base para JSON y htmx, errores por campo, middleware de sesión, seguridad, salud, páginas de error | cimejal + Creativo | 1 |
| `auditoria` | Bitácora genérica de cambios y de estados sobre cualquier modelo | cimejal + Creativo (hoy cada modelo trae la suya) | 2 |
| `folios` | Series y consecutivos sin huecos por tipo de documento | Creativo (`Consecutivo`) | 2 |
| `permisos` | Roles por módulo y reglas por fila («solo lo mío») | Creativo | 2 |
| `exportar` | Excel (openpyxl) y PDF (WeasyPrint) desde una definición de tabla | cimejal + Creativo + gardenia | 2 |
| `importar` | Excel con mapeo de columnas, vista previa y errores por fila | cimejal + Creativo (hoy solo por consola) | 2 |
| `ui` | Marco de página, componentes CSS y el JS de diálogos, errores por campo, borrador de sesión vencida y doble clic | cimejal + Creativo | 3 |
| `hoja` | Tabla editable en línea y edición masiva (isla de JS) | gardenia + pedido de Creativo | 3 |
| `tablero` | Kanban con arrastrar | Creativo (SortableJS) | 3 |
| `actividades` | Tareas y recordatorios con fecha y responsable sobre cualquier registro | cimejal (agenda, tareas, recordatorios) | 3 |
| `adjuntos` | Archivos sobre cualquier registro, con tipo de documento y almacenamiento S3 | cimejal (expediente) | 3 |
| `despliegue` | Dockerfile para Coolify, settings de producción, pool de conexiones, respaldo | cimejal + Creativo | 3 |

### Capa 1: dominio ERP núcleo

Lo que casi toda PyME usa.
Ninguno existe hoy como código genérico; cimejal y Creativo traen versiones de giro de los primeros cuatro.

| Módulo | Entidades | Flujo | Origen |
|---|---|---|---|
| `contactos` | Empresa o persona, contacto, dirección, datos fiscales (RFC, régimen, CP, uso CFDI) | activo → archivado | cimejal (`Empresa`), Creativo (`Cliente`), gardenia |
| `embudo` | Oportunidad, etapa, motivo de pérdida | nuevo → calificado → propuesta → ganado/perdido | gardenia (`Etapa`), cimejal (etapas) |
| `catalogo` | Producto o servicio, variante, lista de precios, impuesto por línea | | Creativo (`Producto`) |
| `ventas` | Cotización, pedido, partida, condición de pago | borrador → enviada → confirmada → entregada → facturada | Creativo (`Pedido`, `PartidaPedido`) |
| `cobranza` | Pago (una sola tabla: anticipo, abono, liquidación, devolución), saldo, antigüedad | | Creativo (`CambioPago`), regla de Chamba de pagos |
| `inventario` | Almacén, existencia, movimiento, ajuste, traspaso | borrador → hecho | nuevo |
| `compras` | Orden de compra, recepción, factura de proveedor | solicitada → recibida → por pagar → pagada | nuevo |

### Capa 2: fiscal MX

| Módulo | Contenido | Origen |
|---|---|---|
| `cfdi` | Timbrado por PAC, complemento de pago, cancelación con motivo, factura global, catálogos SAT | nuevo; primer cliente que lo pague, que elige su PAC (2026-11-04) |

### Capa 3: según el giro

`proyectos` y horas (agencias), `produccion` con lista de materiales (fábricas y mueblerías sobre pedido), `pos`, `gastos`, `servicio` con tickets.
En código e incubación desde el 2026-11-04, junto con `organizacion`, `comisiones`, `portal`, `reportes` y `campos`.
La factura global de `pos` espera a `cfdi`.

### Capa 4: plataforma (canales, agente de IA, automatizaciones)

Planeada el 2026-10-29; contratos, horas y fases en [plataforma.md](plataforma.md).
Después de ella sigue el ERP (fase 6 de ese plan): `cfdi`, la capa 3 y los candidatos de «Fuera de alcance», todos con acciones desde el primer día.

| Módulo | Contenido | Origen |
|---|---|---|
| `acciones` | Registro de acciones con permiso, alcance, confirmación y bitácora; de él salen MCP, REST, CLI y el asistente interno | nuevo |
| `bandeja` | Bandeja multi-canal: conversación, mensaje, identidad por canal, asignación, tiempo real | nuevo; conector de gardenia como semilla |
| `meta` + `canal_whatsapp`, `canal_instagram`, `canal_messenger` | Canales de Meta con una sola app y un webhook | nuevo |
| `canal_correo`, `canal_telegram` (y opcionales `canal_web`, `canal_sms`) | Un módulo por canal sobre la interfaz `Canal` | nuevo |
| `automatizaciones` | Reglas por evento, cron o mensaje, con acciones del registro y paso de IA; sin canvas | nuevo |

### Fuera de alcance

Contabilidad general, contabilidad electrónica, nómina timbrada y Carta Porte.
La PyME ya tiene contador con CONTPAQi o Aspel: se exportan pólizas o se integra, no se construye.
