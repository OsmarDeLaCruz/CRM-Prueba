# Arquitectura de datos de COEBSA sobre djangoM

Fecha: 2026-10-29.
Fuente: la especificación del original en `docs/especificacion/` (1 a 4) y el contrato de dominio de djangoM (`../djangoM/docs/dominio.md`).

## Reglas que aplican a todo

- Reutilizar djangoM donde el concepto coincide; extender con `OneToOne` en la app del área o con `extra`; modelo propio solo donde djangoM no tiene equivalente.
- djangoM no se edita: lo que no alcanza queda en «Huecos de djangoM» al final.
- Toda escritura pasa por el `servicios.py` de la app dueña, dentro de `transaction.atomic`, con `djangom.auditoria.registrar`.
- Todo documento lleva FK a `nucleo.RazonSocial`.
- Folios por razón social con `djangom.folios` (`nucleo/folios.py`): `COE-OT-2026-0003`, `CDM-LV-2026-0001`, `IFB-REM-2026-0012`, `COE-EQ-…`, `COE-SC-…`; reinicio anual, únicos en toda la base porque el prefijo es de la razón social.
  La cotización lleva un número continuo sin prefijo (`38551`), compartido por las tres razones, y la versión le agrega `-V2`, `-V3`.
- Dinero `Decimal(14,2)`; precios, costos y cantidades a 4 decimales; moneda `CharField(3)`.
- Montos de un documento en una sola función por concepto (`nucleo/montos.py`), siempre con `djangom.impuestos`.
- Nada se borra si tiene historia: estado `cancelado`/`liberado` o `activo=False`.

## Dependencias entre apps

`nucleo` ← `comercial` ← `operacion` ← `almacen` ← `abasto` ← `finanzas`.
Las FK siguen ese sentido (nunca al revés), para que las migraciones no se crucen.
Cuando un servicio necesita el de otra área lo importa dentro de la función.

## Tabla por tabla

### Comercial (`comercial`)

| Tabla del original | Va a | Por qué |
|---|---|---|
| `oportunidades` | `djangom_embudo.Oportunidad` + `comercial.FichaOportunidad` (OneToOne) | El embudo trae etapas, probabilidad (propia o de la etapa), ponderado, motivo de pérdida y enlace al documento. La ficha agrega razón social, categoría de forecast, disponibilidad y próxima acción. |
| `etapas_embudo` | `djangom_embudo.Etapa` | Igual: nombre, orden, probabilidad, tipo abierta/ganada/perdida, activa. |
| motivos de pérdida (lista fija) | `djangom_embudo.MotivoPerdida` | Catálogo sembrado con los 7 motivos. |
| `seguimientos` | `djangom_actividades.Actividad` sobre la oportunidad | Tipo, notas, fecha, responsable, `resultado`; la próxima acción es la actividad pendiente encadenada (`anterior`). El resultado de catálogo va en `extra["resultado"]`. |
| `resultados_seguimiento` | `comercial.ResultadoSeguimiento` | Catálogo propio; actividades no tiene catálogo de resultados. |
| catálogo de próxima acción | `comercial.ProximaAccion` | Opciones del formulario; la ficha guarda el texto elegido, así lo capturado antes del catálogo se sigue leyendo. |
| cotización y oportunidad | `comercial.Cotizacion.oportunidad` + `Oportunidad.documento` | Versiones y copias pertenecen a la misma oportunidad; el documento dice cuál muestra el CRM. Reglas en `comercial/servicios_crm.py`. |
| `oportunidad_documentos` | `djangom_adjuntos.Adjunto` | Archivos sobre cualquier registro, con descarga protegida. |
| `vistas_crm` | — | Preferencia de pantalla, no dato de negocio: la decide el agente de pantallas (sesión o `extra` del usuario). |
| `cotizaciones` | `djangom_ventas.Venta` + `comercial.Cotizacion` (OneToOne) | Venta trae cliente, moneda, tipo de cambio, partidas con copia fiscal, totales por `impuestos`, enviar/aceptar/cancelar. La extensión agrega razón social, folio COEBSA, versión y padre, estado fino, términos, OC del cliente, levantamiento, conversión. |
| `cotizacion_partidas` | `djangom_ventas.PartidaVenta` + `comercial.PartidaCotizacion` (OneToOne) | La partida de ventas congela precio, costo y fiscal; la extensión agrega tipo (catálogo, libre, equipo), marca, tiempo de entrega, foto y nota interna. |
| `partida_componentes` | `comercial.Componente` | Propio: costo interno del acoplamiento, no se imprime. |
| `componente_sets`, `componente_set_items` | `comercial.PaqueteComponentes`, `comercial.ComponentePaquete` | Propio: acoplamientos frecuentes. |
| `terminos_condiciones` | `nucleo.TerminosCondiciones` | Ya existe en el esqueleto. |
| `levantamientos` | `comercial.Levantamiento` | Propio: solicitud técnica con token público de 30 días. |
| `levantamiento_archivos` | `djangom_adjuntos.Adjunto` con tipos (`TipoDocumento`) | Fotos y croquis sobre el levantamiento. |
| `clientes` (lo que no trae contactos) | `djangom_contactos.Contacto` + `comercial.FichaCliente` (OneToOne) | Contactos trae datos fiscales, direcciones, personas, etiquetas, responsable (vendedor). La ficha agrega código, condiciones y días de crédito, límite, moneda por defecto, cuenta clave y portal. |
| `cliente_contactos`, `cliente_direcciones` | `djangom_contactos.PersonaDeContacto`, `Direccion` | Igual. |
| `cliente_documentos` | `djangom_adjuntos.Adjunto` | Igual. |
| `cliente_productos_portal` | `comercial.PiezaPortal` | Propio: alias y equipo del cliente por producto. |
| usuarios del portal (`profiles.cliente_id`) | `comercial.CuentaPortal` | Propio: liga el usuario con rol `cliente_portal` a su cliente. |
| `portal_solicitudes` | `comercial.SolicitudPortal` | Propio. |

### Operación (`operacion`)

| Tabla del original | Va a | Por qué |
|---|---|---|
| `ordenes_trabajo` | `operacion.OrdenTrabajo` | Sin equivalente en djangoM. Un solo campo de trabajo solicitado; la cantidad se calcula de los equipos; cliente obligatorio. |
| `ot_equipos` | `operacion.EquipoOT` | Formato del taller con dimensiones y números de serie. |
| `ot_materiales` | `operacion.MaterialOT` | Lo que necesita la OT; su apartado vive en `almacen.Apartado` y su solicitud en `abasto.PartidaSolicitud` (FK hacia el material). |
| `ot_bitacora` | `djangom_auditoria.Registro` (notas y cambios de estado) + `djangom_adjuntos.Adjunto` (fotos) | Deletion test: una bitácora propia duplicaría la auditoría. Las notas son `Evento.NOTA`; las fotos, adjuntos de la OT. |
| `ordenes_trabajo_historicas` | — | No se migra nada (los datos del original eran de prueba). |
| `equipos` (acta de nacimiento) | `operacion.Equipo` | Propio: ficha técnica de entrega, firmas y validación. |
| `equipo_archivos` | `djangom_adjuntos.Adjunto` con tipos | Igual que levantamientos. |
| `equipo_servicios` | `operacion.ServicioEquipo` | Propio. |
| `remisiones` | `operacion.Remision` | No encaja en `ventas.Entrega`: hay préstamo, prueba y traslado, remisiones sin cotización, devoluciones, firma y pagaré. |
| `remision_partidas` | `operacion.PartidaRemision` | Propio, con cantidad devuelta. |

### Almacén (`almacen`)

| Tabla del original | Va a | Por qué |
|---|---|---|
| `productos` | `djangom_catalogo.Producto` + `almacen.FichaProducto` (OneToOne) | Catálogo trae código, precio, moneda, costo de referencia (pesos), fiscal, inventariable. La ficha agrega marca, línea, familia, ubicación, margen sugerido, último costo en su moneda, foto, equipo. El mínimo va en `Producto.extra["inventario_minimo"]`, que es donde djangom.inventario lo lee. |
| `marcas` | `almacen.Marca` | Catálogo propio (Goulds, Wilden…). |
| `producto_costos` | `djangom_inventario.Movimiento` (costo de cada entrada) | El libro ya guarda el costo de cada entrada y el promedio vive en `Existencia`. |
| `producto_equivalencias` | `almacen.Equivalencia` | Propio: clave alterna por fuente. |
| `v_existencias` | `djangom_inventario.Existencia` | Existencia, apartado (`reservado`), disponible, costo promedio. |
| `movimientos_inventario` | `djangom_inventario.Movimiento` | Libro que solo se inserta; el tipo del original (`entrada_compra`, `salida_ot`…) sale del documento de referencia. |
| `apartados` | `almacen.Apartado` + `djangom_inventario.Reserva` (la reserva apunta al apartado) | La reserva de djangoM no tiene cliente, etapa de preparación, fecha límite ni origen; el apartado sí, y su reserva baja lo disponible. |
| `tomas_inventario`, `toma_conteos` | `djangom_inventario.Conteo`, `ConteoPartida` | El conteo congela el sistema al empezar y aplica la diferencia; corrige el defecto del original. No hace falta modelo propio. |
| ubicación (texto libre) | `almacen.Ubicacion` | Catálogo por almacén. |
| `configuracion.dias_maximos_prestamo` | — | Queda pendiente en `nucleo.Parametros` (ver «Lo que falta»). |

### Abasto (`abasto`)

| Tabla del original | Va a | Por qué |
|---|---|---|
| `solicitudes_compra` | `abasto.SolicitudCompra` | Sin equivalente: origen (cotización, OT, mínimo, manual), urgencia, ciclo de estados con transiciones. |
| `solicitud_compra_partidas` | `abasto.PartidaSolicitud` | Con cantidad ordenada, material de OT o partida de cotización de origen y la partida de OC que la cubre. |
| `ordenes_compra` | `djangom_compras.OrdenCompra` + `abasto.FichaOrdenCompra` (OneToOne) | Compras trae proveedor, moneda, partidas, totales por `impuestos`, enviar, recibir, cancelar. La ficha agrega razón social, firmas de autorización, para qué cliente u OT, cotización del proveedor. |
| `oc_partidas` | `djangom_compras.PartidaCompra` | Igual. |
| `recepciones`, `recepcion_partidas` | `djangom_compras.Recepcion`, `PartidaRecepcion` + `abasto.FichaRecepcion` (OneToOne) | La ficha agrega factura, folio fiscal, guía y medio. |
| `autorizadores_compra` | `abasto.Autorizador` | Propio, con monto máximo opcional por autorizador. |
| `proveedores` (lo que no trae contactos) | `djangom_contactos.Contacto` (`es_proveedor`) + `abasto.FichaProveedor` (OneToOne) | La ficha agrega moneda, días de crédito, tiempo de entrega, descuento fijo y marcas. |

### Finanzas (`finanzas`)

| Tabla del original | Va a | Por qué |
|---|---|---|
| `costos_venta` | `finanzas.CostoVenta` | Propio. Una fila por venta: la llave es la cotización raíz (versión 1) o, sin cotización, la remisión de venta. |
| `costos_venta_partidas` | `finanzas.PartidaCosto` | Propio, con costo estimado al cierre y costo real. |
| `esquemas_comision` | `finanzas.EsquemaComision` | Propio. |
| `comisiones` | `finanzas.Comision` | Propio, una por venta y esquema. |
| cierre de periodo (RPC) | `finanzas.PeriodoComision` | Propio: deja constancia de quién y cuándo cerró un mes. |
| cobro de la venta | `djangom_pagos.Pago` (cuando exista factura) | La regla de Chamba: pagos en una sola tabla. `CostoVenta.cobrada_en` solo marca el momento que dispara la comisión. |

### Catálogos y configuración

| Tabla del original | Va a |
|---|---|
| `razones_sociales` | `nucleo.RazonSocial` |
| `configuracion` | `nucleo.Parametros` |
| `profiles` | `auth.User` + `djangom.permisos` (rol por grupo) |
| folios (`siguiente_folio`) | `djangom_folios.Serie` y `Consecutivo`, por `nucleo/folios.py` |

## Decisiones de producto

- **Cotización: folio COEBSA en la extensión.** `Venta.folio` es un número interno (`VTA-00001`) que la pantalla no muestra; el folio que ve el cliente es `Cotizacion.folio` (`38551`, `38551-V2`). Ventas no acepta un folio dado (hueco 1).
- **Estado fino en la extensión, el grueso en Venta.** `Cotizacion.estado` sigue las transiciones de `comercial.models.TRANSICIONES`; Venta queda borrador, enviada, aceptada o cancelada (perdida, rechazada y reemplazada cancelan la venta con su motivo).
- **Se edita solo en borrador.** Para corregir una enviada se regresa a borrador (queda en la bitácora) o se saca una versión nueva.
- **Nueva versión:** la anterior queda `reemplazada` (solo consulta) y sus apartados, remisiones abiertas sin salida, OT abiertas y solicitudes pendientes se cancelan al confirmar.
- **Ventas no toca inventario** (`VENTAS_INVENTARIO = False`): COEBSA aparta por partida según la acción de conversión, no la venta entera.
- **Costo de venta una sola vez:** nace al convertir la cotización aceptada; la remisión que viene de esa cotización no crea otro; una remisión de venta sin cotización crea el suyo al facturarse; préstamo, prueba y traslado no generan costo. Una versión nueva cancela el costo de la cadena y la versión aceptada lo reactiva con sus partidas: siempre una fila.
- **Sin existencias negativas:** apartar, surtir y remisionar exigen disponible; djangom.inventario ya lo bloquea (`INVENTARIO_PERMITIR_NEGATIVO = False`).
- **Remisión sin disponible no se guarda** (el original solo avisaba).
- **Mínimo 0 no es «bajo mínimo»:** el mínimo solo se guarda si es mayor que 0 y cuenta existencia < mínimo, igual que djangom.inventario.
- **OT:** transiciones explícitas, `cancelar` con motivo (libera apartados) y `cerrar` reales; terminar exige equipos, series y material apartado o surtido.
- **Forecast:** categorías Comprometido, Comprometido con riesgo, Potencial y Omitido; Omitido no suma al pipeline ni al ponderado; ponderado = monto en MXN × probabilidad / 100.
- **Autorización de OC:** doble firma como el original; un autorizador con `monto_maximo` no autoriza órdenes (en pesos) que lo rebasen.
- **Costo real en recepción:** se recibe al costo de la orden, y quien recibe lo corrige si la factura llegó con otro precio. Lo corregido entra a `PartidaRecepcion`, al movimiento de inventario (costo promedio) y al último costo del producto; la orden enviada conserva lo pactado y el cambio queda en su historial.

## Huecos de djangoM

1. `ventas` no acepta folio dado por el proyecto ni versiones de una cotización: COEBSA guarda su folio en la extensión.
2. `ventas` no tiene descuento global (monto o porcentaje del documento) ni «aplica IVA» por documento: el descuento global se aplica como porcentaje a cada partida; el IVA sale de la configuración fiscal de cada producto.
3. `compras` y `ventas` toman folio de una serie global; no hay serie por razón social (empresa emisora) en djangoM.
4. `compras.recibir` registra la entrada al costo de la orden; no admite el costo real de la factura por partida.
5. `inventario.Reserva` no tiene cliente, fecha límite ni etapa de preparación: COEBSA los pone en `almacen.Apartado`.
6. `inventario.liberar` libera todo lo de una referencia; liberar en parte exige liberar y volver a apartar.
7. `documentos.pdf.emisor()` es global (otro agente lo arregla en djangoM; mientras, `nucleo.emisor`).
8. `actividades` no tiene catálogo de resultados.

## Contrato para la fase de pantallas

Cada agente trabaja en su app y no toca modelos ajenos; si una pantalla necesita escribir en otra área, llama al servicio de esa área.
Toda escritura va por estos servicios (ValidationError con el texto para el usuario); las vistas solo leen modelos, filtran con `nucleo.empresa.filtrar_por_empresa` y revisan permisos con `nucleo.roles` (`puede_accion`, `bandera`).
Los PDF de djangoM salen con la razón social del documento: `DJANGOM["DOCUMENTOS_EMISOR_DE"] = "nucleo.emisor.emisor_de_documento"`.
Montos: `nucleo.montos` (documentos propios) y `djangom.ventas`/`djangom.compras` (los suyos); nunca en la plantilla.

### Comercial (`comercial/servicios.py`, `comercial/forecast.py`)

Hechos y probados:
- `guardar_cotizacion(cot|None, usuario, partidas=[…], datos={…}, razon_social=)`: alta y edición de borrador, con partidas COEBSA y componentes.
- `cambiar_estado(cot, usuario, destino, motivo=, competidor=)`: enviar, regresar a borrador, seguimiento, vencida, perdida, rechazada, cancelada.
- `nueva_version(cot, usuario, confirmar=False)`: sin confirmar devuelve `derivados(cot)` para el diálogo; confirmada crea `-V<n>`.
- `accion_sugerida(partida)` y `convertir(cot, usuario, oc_cliente=, acciones=[{partida, accion, cantidad}])`.
- `crear_oportunidad(usuario, razon_social=, datos=, ficha=)`; `forecast.resumen(oportunidades, umbral=)`, `monto_mxn`, `ponderado_mxn`.
- Levantamientos: `crear_levantamiento`, `generar_enlace`, `revocar_enlace`, `levantamiento_publico(token)`, `guardar_publico(token, datos, enviar=)`, `cambiar_estado_levantamiento`.

Quedan para el agente de pantallas:
- Edición de la ficha de oportunidad y movimiento en el kanban (usar `djangom.embudo.servicios.mover/ganar/perder`; perder con `MotivoPerdida`).
- Seguimientos con `djangom.actividades` (resultado en `extra["resultado"]` con `ResultadoSeguimiento`) y actualizar `FichaOportunidad.proxima_accion`.
- Duplicar cotización, ligar o desligar cotización y oportunidad (`djangom.embudo.servicios.enlazar_documento`), generar cotización desde levantamiento, «cotizar refacción idéntica» desde un acta.
- Portal: alta de `CuentaPortal` y `PiezaPortal`, `SolicitudPortal` (crear, atender, cotizar con conversión de moneda del precio).
- Paquetes de componentes (cargar y guardar como frecuente).
- Alcance «solo lo propio» de ventas (`permisos.registrar_alcance` por `venta__vendedor` y `responsable`).
- Umbral de forecast por marca (`marca_forecast_excepcion`): falta el parámetro en `nucleo.Parametros`.

### Operación (`operacion/servicios.py`)

Hechos y probados:
- OT: `crear_ot`, `cambiar_estado_ot` (iniciar, esperar material, volver a proceso, entregar, cerrar), `cerrar_ot`, `cancelar_ot` (motivo, libera apartados, cancela material y solicitudes sin orden), `nota_ot`.
- Material: `agregar_material`, `apartar_material`, `solicitar_compra_ot`, `surtir_material`, `cancelar_material`, `terminar_ot(ot, usuario, {equipo_pk: [series]})`.
- Actas: `acta_desde_ot(ot, equipo_ot, usuario)` (una por equipo), `cambiar_estado_acta` (validar, entregar sin faltantes).
- Remisiones: `guardar_remision` (alta y corrección con apartados), `montos_remision`, `confirmar_salida`, `facturar_remision`, `devolver_remision`, `cancelar_remision`, `marcar_vencidas`.

Quedan para el agente de pantallas:
- Edición de equipos de la OT (alta, duplicar, quitar) y de los campos de cabecera; fotos con `djangom.adjuntos.subir` sobre la OT.
- Remisión desde OT (una partida libre por equipo con su descripción multilínea) y desde cotización aceptada (las partidas pendientes).
- Firmas (acta y remisión), servicios de equipo (`ServicioEquipo`), revisión nueva de un acta entregada.
- Comando programado que llame `operacion.servicios.marcar_vencidas` y `almacen.servicios.marcar_vencidos`.

### Almacén (`almacen/servicios.py`)

Hechos y probados: `apartar`, `liberar` (motivo), `liberar_de(**filtro)`, `consumir`, `avanzar_etapa`, `marcar_vencidos`, `disponible`, `fijar_minimo`, `bajo_minimo()`.
Existencias, kardex, ajustes, traspasos y conteo físico: `djangom.inventario.servicios` (sin negativos).
Quedan: fichas de producto, marcas, ubicaciones y equivalencias (altas simples sobre sus modelos, con `registrar`), entrega desde la bandeja de apartados (`consumir`), reporte de existencias a una fecha (`djangom.inventario.servicios.kardex`).

### Abasto (`abasto/servicios.py`)

Hechos y probados: `crear_solicitud`, `cambiar_estado_solicitud` (autorizar, en cotización, rechazar con motivo, cancelar), `cancelar_pendientes`, `oc_desde_solicitudes`, `autorizar_oc` (doble firma y monto máximo), `enviar_oc`, `cancelar_oc`, `recibir_oc` (entrada a inventario, último costo, apartado para OT o cliente, avance de solicitudes).
Quedan: edición de la OC en borrador (`djangom.compras.servicios.guardar_borrador` y la `FichaOrdenCompra`), marcar urgente, solicitudes manuales y por mínimo (`almacen.servicios.bajo_minimo`), administración de `Autorizador` y `FichaProveedor`, factura del proveedor y pago (`djangom.compras` y `djangom.pagos`).

### Finanzas (`finanzas/servicios.py`)

Hechos y probados: `generar_costo_cotizacion` (idempotente por cadena de versiones), `costo_por_remision`, `cancelar_costo`, `confirmar_costos`, `registrar_cobro`, `costo_estimado_unitario`, `utilidad`, `monto_comision` (casos dorados), `esquema_de`, `calcular_comision`, `cerrar_periodo`, `marcar_pagada`.
Quedan: pantallas de costos (con compras registradas de cada pieza: `djangom.compras.models.PartidaRecepcion`), esquemas, comisiones por periodo con totales en pesos, y ligar el cobro real a `djangom.pagos` cuando haya facturación.
