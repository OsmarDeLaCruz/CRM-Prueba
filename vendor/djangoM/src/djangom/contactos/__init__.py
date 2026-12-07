"""Clientes y proveedores: empresa o persona, con datos fiscales de México, direcciones, personas de contacto,
etiquetas, detección de duplicados, fusión, importar y exportar, y su interfaz completa.

Estado: en incubación (docs/dominio.md). Toma reglas probadas de cimejal (Empresa: RFC y tipo de persona, posibles
duplicados por nombre sin sufijo societario, teléfono y correo), Creativo (Cliente y Telefono: duplicados solo entre
lo que el usuario ve, el teléfono solo no basta entre personas, «Es otra persona» que Enter no confirma) y gardenia
(Contacto: teléfono guardado con código de país). Sin uso real todavía con este esquema.

App de Django (`djangom.contactos`, label `djangom_contactos`). Depende de djangom.ui, djangom.permisos,
djangom.auditoria, djangom.web, djangom.exportar (extra `excel`) y djangom.importar; djangom.adjuntos es opcional.

    INSTALLED_APPS = [..., "djangom.permisos", "djangom.auditoria", "djangom.ui", "djangom.importar",
                      "djangom.exportar", "djangom.adjuntos", "djangom.contactos"]
    urlpatterns = [..., path("contactos/", include("djangom.contactos.urls"))]
    DJANGOM = {"ADJUNTOS_MODELOS": ["djangom_contactos.contacto"]}     # documentos en el detalle (opcional)

    from djangom.contactos import servicios as contactos
    c = contactos.crear(request.user, {"tipo": "empresa", "nombre": "Ejemplo", "rfc": "EJE010101AB1",
                                       "regimen_fiscal": "601", "cp_fiscal": "44100"}, etiquetas=["Mayoreo"])
    contactos.posibles_duplicados({"nombre": "Ejemplo, S.A. de C.V."}, usuario=request.user)
    contactos.fusionar(conservar=c, eliminar=duplicado, usuario=request.user)

Otro módulo que apunte a Contacto (ventas, pagos) cuelga su pestaña en el detalle con
`djangom.contactos.secciones.registrar_seccion(titulo, plantilla, ...)`; ver ese módulo.

Modelos: Contacto, Direccion, PersonaDeContacto y Etiqueta (models). Las reglas fiscales (RFC del SAT y de su tipo,
régimen del tipo de persona, uso del CFDI del régimen, CP de 5 dígitos, RFC genérico sin régimen) están en
`models.revisar_fiscales` y corren en full_clean.

Permisos: módulo «contactos» (ver, editar, administrar) registrado en ready(). Ajustes (`DJANGOM`):
CONTACTOS_ALCANCE_POR_RESPONSABLE (False; True: «solo mis contactos» para quien no administra contactos),
CONTACTOS_POR_PAGINA (50), CONTACTOS_NOMBRE («Contactos», en el menú y en el título del listado), PLANTILLA_BASE.
"""
