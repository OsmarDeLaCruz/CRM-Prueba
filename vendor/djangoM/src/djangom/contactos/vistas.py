"""Vistas de contactos: listado (página, htmx y JSON), búsqueda JSON para autocompletar, exportar, detalle, alta y edición, archivar, direcciones y
personas en diálogos, y fusionar duplicados.

Permisos del módulo «contactos»: ver (listado, detalle, exportar), editar (alta, edición, direcciones, personas,
archivar) y administrar (fusionar, importar). Cada registro sale de `permisos.obtener`: uno ajeno responde 404.

Toda escritura va por el ejecutor (`acciones.ejecutar("contactos.…")`, ver acciones.py), el mismo camino que usa un
agente; los formularios siguen pintando y validando. Un ErrorDeAccion se muestra con el ValidationError del servicio
que lo causó, así los mensajes y los errores por campo no cambian.
"""

import json
from urllib.parse import urlencode

from django.apps import apps
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.exportar import CHUNK_EXPORTE, Columna, Metadatos, Tabla, respuesta_excel
from djangom.permisos import requiere
from djangom.ui.pestanas import elegir
from djangom.web.vistas import errores_de, es_htmx, id_entero, paginar, quiere_json, responder

from . import consultas, secciones, servicios
from .consultas import ESTADOS, ROLES
from .forms import ContactoForm, DireccionForm, PersonaForm, nombre_de_usuario
from .models import Contacto, Direccion, Etiqueta, PersonaDeContacto, Tipo

HISTORIAL_MAX = 100


def _visibles(request):
    return consultas.visibles(request.user)


def _ejecutar(request, nombre: str, datos: dict):
    """La acción como el usuario de la pantalla; lo que el ejecutor no encuentra (ajeno o borrado) es 404, como antes."""
    try:
        return acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404("Contacto no encontrado") from None


def _validacion(error: acciones.ErrorDeAccion) -> ValidationError:
    """El ValidationError del servicio tal cual (con su campo y su código, como rfc_duplicado) para el formulario."""
    return error.validacion if error.validacion is not None else ValidationError(error.mensaje)


def _url_detalle(contacto, pestana: str = "") -> str:
    """El detalle; con `pestana`, abierto en ella (?pestana=datos tras guardar una dirección)."""
    url = reverse("djangom_contactos:detalle", args=[contacto.pk])
    return f"{url}?{urlencode({'pestana': pestana})}" if pestana else url


def _destino(request, contacto) -> str:
    """El detalle si el usuario lo sigue viendo; si se lo pasó a otro responsable con «solo mis contactos», el
    listado (el detalle le daría 404)."""
    if _visibles(request).filter(pk=contacto.pk).exists():
        return _url_detalle(contacto)
    return reverse("djangom_contactos:listado")


def filtrar(request):
    """(queryset, filtros elegidos) del listado según ?q=, tipo, rol, etiqueta, responsable y estado."""
    g = request.GET
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "tipo": g.get("tipo") if g.get("tipo") in Tipo.values else "",
        "rol": g.get("rol") if g.get("rol") in ROLES else "",
        "etiqueta": id_entero(g.get("etiqueta") or ""),
        "responsable": g.get("responsable")
        if g.get("responsable") in ("yo", "sin")
        else id_entero(g.get("responsable") or ""),
        "estado": g.get("estado") if g.get("estado") in ESTADOS else "activos",
    }
    return consultas.listar(request.user, f), f


def _consulta_sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k != "pagina" and v])


@requiere("contactos.ver")
def listado(request):
    qs, filtros = filtrar(request)
    pagina = paginar(request, qs, ajuste("CONTACTOS_POR_PAGINA", 50))
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "pagina": pagina.number, "paginas": pagina.paginator.num_pages,
            "resultados": [
                {
                    "id": c.pk, "nombre": c.nombre, "nombre_comercial": c.nombre_comercial, "tipo": c.tipo,
                    "rfc": c.rfc, "telefono": c.telefono_legible, "correo": c.correo, "activo": c.activo,
                    "url": _url_detalle(c),
                }
                for c in pagina
            ],
        })  # fmt: skip
    contexto = {
        "nombre_listado": ajuste("CONTACTOS_NOMBRE", "Contactos"),
        "pagina": pagina,
        "contactos": pagina.object_list,
        "filtros": filtros,
        "consulta": _consulta_sin_pagina(request),
        "hay_filtros": any(v for k, v in filtros.items() if k != "estado") or filtros["estado"] != "activos",
        "tipos": Tipo.choices,
        "roles": ROLES,
        "estados": ESTADOS,
        "etiquetas": Etiqueta.objects.all(),
        "responsables": consultas.responsables_en_uso(request.user),
        "puede_editar": permisos.puede(request.user, "contactos.editar"),
        "puede_administrar": permisos.puede(request.user, "contactos.administrar"),
    }
    if es_htmx(request):
        return render(request, "djangom/contactos/_resultados.html", contexto)
    return render(request, "djangom/contactos/listado.html", contexto)


@require_safe
@requiere("contactos.ver")
def buscar_json(request):
    """`?q=` → {"resultados": [{id, nombre, detalle}], "mas"}, para autocompletar un contacto (el widget
    djangom.ui.widgets.Autocompletar). Solo activos y con el alcance del usuario: lo que no ve no se ofrece. Busca
    como el listado (nombre, razón social, RFC, correo, personas y teléfonos) y ordena por nombre. `?tipo=cliente` o
    `?tipo=proveedor` ofrece solo esos (compras pide proveedores); otro valor se ignora."""
    q = (request.GET.get("q") or "").strip()[:120]
    if not q:
        return JsonResponse({"resultados": [], "mas": False})
    encontrados, mas = consultas.buscar_activos(request.user, q, request.GET.get("tipo") or "")
    resultados = [
        {"id": c.pk, "nombre": c.nombre, "detalle": " · ".join(filter(None, [c.nombre_comercial, c.rfc]))}
        for c in encontrados
    ]
    return JsonResponse({"resultados": resultados, "mas": mas})


@requiere("contactos.ver")
def exportar(request):
    qs, filtros = filtrar(request)
    columnas = [
        Columna("nombre", "Nombre", ancho=36),
        Columna("nombre_comercial", "Nombre comercial", ancho=28),
        Columna("tipo", "Tipo"),
        Columna("cliente", "Cliente"),
        Columna("proveedor", "Proveedor"),
        Columna("rfc", "RFC"),
        Columna("razon_social", "Razón social", ancho=32),
        Columna("regimen", "Régimen fiscal"),
        Columna("cp_fiscal", "CP fiscal"),
        Columna("uso_cfdi", "Uso del CFDI"),
        Columna("correo", "Correo", ancho=28),
        Columna("telefono", "Teléfono"),
        Columna("responsable", "Responsable"),
        Columna("etiquetas", "Etiquetas", ancho=24),
        Columna("activo", "Activo"),
        Columna("creado", "Alta", "fecha"),
    ]
    filas = [
        {
            "nombre": c.nombre, "nombre_comercial": c.nombre_comercial,
            "tipo": "Empresa" if c.es_empresa else "Persona", "cliente": c.es_cliente, "proveedor": c.es_proveedor,
            "rfc": c.rfc, "razon_social": c.razon_social, "regimen": c.regimen_fiscal, "cp_fiscal": c.cp_fiscal,
            "uso_cfdi": c.uso_cfdi, "correo": c.correo, "telefono": c.telefono_legible,
            "responsable": nombre_de_usuario(c.responsable) if c.responsable else "",
            "etiquetas": ", ".join(e.nombre for e in c.etiquetas.all()), "activo": c.activo, "creado": c.creado,
        }
        for c in qs.iterator(chunk_size=CHUNK_EXPORTE)
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", ESTADOS[filtros["estado"]])]
    if filtros["rol"]:
        elegidos.append(("Rol", ROLES[filtros["rol"]]))
    if filtros["tipo"]:
        elegidos.append(("Tipo", Tipo(filtros["tipo"]).label))
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Contactos", columnas, filas), "Contactos", metadatos=metadatos)


def _con_adjuntos() -> bool:
    """djangom.adjuntos instalado y con Contacto entre sus modelos (DJANGOM["ADJUNTOS_MODELOS"])."""
    if not apps.is_installed("djangom.adjuntos"):
        return False
    return "djangom_contactos.contacto" in {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}


def _llenar(action: str, titulo: str, prefijo: str = "", objeto=None, campos=()) -> str:
    """data-dm-llenar del botón que abre un diálogo: a dónde se envía, su título y, al editar, los valores."""
    valores = {"action": action, "titulo": titulo}
    for campo in campos if objeto is not None else ():
        valor = objeto.telefono_legible if campo == "telefono" else getattr(objeto, campo)
        valores[f"{prefijo}-{campo}"] = "" if valor is None else valor
    return json.dumps(valores, ensure_ascii=False)


def _pestanas(request, contacto) -> tuple[list[tuple[str, str]], dict]:
    """Opciones de pestañas del detalle (clave, título) y las secciones visibles por clave, sin pintar nada."""
    visibles = {s.clave: s for s in secciones.visibles(request, contacto)}
    opciones = [("datos", "Datos"), *((s.clave, s.titulo) for s in visibles.values())]
    if apps.is_installed("djangom.actividades"):
        opciones.append(("actividades", "Actividades"))
    if _con_adjuntos():
        opciones.append(("documentos", "Documentos"))
    opciones.append(("historial", "Historial"))
    return opciones, visibles


def _contexto_datos(contacto) -> dict:
    direcciones = [
        (d, _llenar(reverse("djangom_contactos:direccion_editar", args=[d.pk]), "Editar dirección",
                    DireccionForm.prefijo, d, servicios.CAMPOS_DIRECCION))
        for d in contacto.direcciones.all()
    ]  # fmt: skip
    personas = [
        (p, _llenar(reverse("djangom_contactos:persona_editar", args=[p.pk]), "Editar persona de contacto",
                    PersonaForm.prefijo, p, servicios.CAMPOS_PERSONA))
        for p in contacto.personas.all()
    ]  # fmt: skip
    return {
        "direcciones": direcciones,
        "personas": personas,
        "form_direccion": DireccionForm(),
        "form_persona": PersonaForm(),
        "llenar_direccion_nueva": _llenar(
            reverse("djangom_contactos:direccion_nueva", args=[contacto.pk]), "Nueva dirección"
        ),
        "llenar_persona_nueva": _llenar(
            reverse("djangom_contactos:persona_nueva", args=[contacto.pk]), "Nueva persona de contacto"
        ),
    }


@requiere("contactos.ver")
def detalle(request, pk):
    """Cabecera fija y una pestaña a la vez (?pestana=): solo se consulta y se pinta la activa."""
    contacto = permisos.obtener(request.user, Contacto.objects.select_related("responsable"), pk=pk)
    opciones, visibles = _pestanas(request, contacto)
    actual, pestanas = elegir(request, opciones)
    contexto = {
        "contacto": contacto,
        "etiquetas": contacto.etiquetas.all(),
        "pestanas": pestanas,
        "pestana": actual,
        "puede_editar": permisos.puede(request.user, "contactos.editar"),
        "puede_administrar": permisos.puede(request.user, "contactos.administrar"),
    }
    if actual == "datos":
        contexto.update(_contexto_datos(contacto))
    elif actual == "historial":
        contexto["registros"] = historial(contacto)[:HISTORIAL_MAX]
    elif actual in visibles:
        contexto["seccion"] = secciones.pintar(visibles[actual], request, contacto)
    return render(request, "djangom/contactos/detalle.html", contexto)


def _pagina_form(contacto=None) -> dict:
    return {"contacto": contacto, "titulo": f"Editar {contacto}" if contacto else "Nuevo contacto"}


def _guardar(request, form, contacto=None):
    """Valida y guarda por servicios; con error, la página del formulario (422) o el JSON de `responder`."""
    plantilla = "djangom/contactos/form.html"
    defecto = _url_detalle(contacto) if contacto else reverse("djangom_contactos:listado")
    if form.is_valid():
        datos = form.datos()
        datos["responsable"] = datos["responsable"].pk if datos["responsable"] else None
        datos["etiquetas"] = [e.nombre if isinstance(e, Etiqueta) else e for e in form.etiquetas_elegidas()]
        datos["es_otro"] = True  # el formulario ya avisó de los posibles duplicados (o el usuario confirmó)
        try:
            if contacto is None:
                guardado = _ejecutar(request, "contactos.crear", datos).valor
                mensaje = f"Se dio de alta «{guardado}»."
            else:
                guardado = _ejecutar(request, "contactos.actualizar", {"id": contacto.pk, **datos}).valor
                mensaje = "Se guardaron los cambios."
        except acciones.ErrorDeAccion as error:  # carrera: otro guardó el mismo RFC entre validar y guardar
            form.add_error(None, _validacion(error))
        else:
            return responder(
                request, _destino(request, guardado), mensaje, datos={"id": guardado.pk, "url": _url_detalle(guardado)}
            )
    return responder(
        request, defecto, errores_de(form), ok=False, form=form, plantilla=plantilla,
        contexto=_pagina_form(contacto),
    )  # fmt: skip


@requiere("contactos.editar")
def nuevo(request):
    if request.method == "POST":
        return _guardar(request, ContactoForm(request.POST, usuario=request.user))
    inicial = {"responsable": request.user.pk, "nombre": (request.GET.get("nombre") or "")[:200]}
    if request.GET.get("rol") == "proveedor":
        inicial.update(es_cliente=False, es_proveedor=True)
    form = ContactoForm(initial=inicial, usuario=request.user)
    return render(request, "djangom/contactos/form.html", {"form": form, **_pagina_form()})


@requiere("contactos.editar")
def editar(request, pk):
    contacto = permisos.obtener(request.user, Contacto, pk=pk)
    if request.method == "POST":
        return _guardar(request, ContactoForm(request.POST, instance=contacto, usuario=request.user), contacto)
    form = ContactoForm(instance=contacto, usuario=request.user, initial={"etiquetas": contacto.etiquetas.all()})
    return render(request, "djangom/contactos/form.html", {"form": form, **_pagina_form(contacto)})


@require_POST
@requiere("contactos.editar")
def archivar(request, pk):
    datos = {"id": pk, "nota": (request.POST.get("nota") or "")[:500]}
    contacto = _ejecutar(request, "contactos.archivar", datos).valor
    return responder(request, _url_detalle(contacto, "datos"), f"Se archivó «{contacto}».")


@require_POST
@requiere("contactos.editar")
def reactivar(request, pk):
    contacto = _ejecutar(request, "contactos.reactivar", {"id": pk}).valor
    return responder(request, _url_detalle(contacto, "datos"), f"«{contacto}» está activo otra vez.")


def _del_contacto(request, modelo, pk):
    """Una dirección o persona de un contacto que el usuario ve; si no, 404."""
    return get_object_or_404(modelo.objects.select_related("contacto").filter(contacto__in=_visibles(request)), pk=pk)


def _guardar_relacionado(request, form, contacto, campos, accion: str, ids: dict, mensaje: str, ancla: str):
    """Dirección o persona desde su diálogo (form[data-dm-form]): `accion` la escribe con `ids` y lo del form."""
    defecto = _url_detalle(contacto, "datos")
    if form.is_valid():
        try:
            _ejecutar(request, accion, {**ids, **{c: form.cleaned_data[c] for c in campos}})
        except acciones.ErrorDeAccion as error:
            form.add_error(None, _validacion(error))
        else:
            return responder(request, defecto, mensaje, ancla=ancla)
    return responder(request, defecto, errores_de(form), ok=False, form=form, ancla=ancla)


def _quitar(request, objeto, accion: str, mensaje: str, ancla: str):
    defecto = _url_detalle(objeto.contacto, "datos")
    try:
        _ejecutar(request, accion, {"id": objeto.pk})
    except acciones.ErrorDeAccion as error:
        return responder(request, defecto, _validacion(error).messages[0], ok=False, ancla=ancla)
    return responder(request, defecto, mensaje, ancla=ancla)


@require_POST
@requiere("contactos.editar")
def direccion_nueva(request, pk):
    contacto = permisos.obtener(request.user, Contacto, pk=pk)
    return _guardar_relacionado(
        request, DireccionForm(request.POST), contacto, servicios.CAMPOS_DIRECCION,
        "contactos.agregar_direccion", {"contacto": contacto.pk}, "Se agregó la dirección.", "direcciones",
    )  # fmt: skip


@require_POST
@requiere("contactos.editar")
def direccion_editar(request, pk):
    direccion = _del_contacto(request, Direccion, pk)
    return _guardar_relacionado(
        request, DireccionForm(request.POST, instance=direccion), direccion.contacto, servicios.CAMPOS_DIRECCION,
        "contactos.actualizar_direccion", {"id": direccion.pk}, "Se guardó la dirección.", "direcciones",
    )  # fmt: skip


@require_POST
@requiere("contactos.editar")
def direccion_quitar(request, pk):
    direccion = _del_contacto(request, Direccion, pk)
    return _quitar(request, direccion, "contactos.quitar_direccion", "Se quitó la dirección.", "direcciones")


@require_POST
@requiere("contactos.editar")
def persona_nueva(request, pk):
    contacto = permisos.obtener(request.user, Contacto, pk=pk)
    return _guardar_relacionado(
        request, PersonaForm(request.POST, instance=PersonaDeContacto(contacto=contacto)), contacto,
        servicios.CAMPOS_PERSONA, "contactos.agregar_persona", {"contacto": contacto.pk},
        "Se agregó la persona de contacto.", "personas",
    )  # fmt: skip


@require_POST
@requiere("contactos.editar")
def persona_editar(request, pk):
    persona = _del_contacto(request, PersonaDeContacto, pk)
    return _guardar_relacionado(
        request, PersonaForm(request.POST, instance=persona), persona.contacto, servicios.CAMPOS_PERSONA,
        "contactos.actualizar_persona", {"id": persona.pk}, "Se guardó la persona de contacto.", "personas",
    )  # fmt: skip


@require_POST
@requiere("contactos.editar")
def persona_quitar(request, pk):
    persona = _del_contacto(request, PersonaDeContacto, pk)
    return _quitar(request, persona, "contactos.quitar_persona", "Se quitó la persona de contacto.", "personas")


@requiere("contactos.administrar")
def fusionar(request, pk):
    """Junta otro contacto (el duplicado) en este: este se conserva y el otro se borra (servicios.fusionar)."""
    contacto = permisos.obtener(request.user, Contacto, pk=pk)
    url = reverse("djangom_contactos:fusionar", args=[contacto.pk])
    if request.method == "POST":
        datos = {"id": contacto.pk, "eliminar": id_entero(request.POST.get("eliminar") or "") or 0}
        try:
            resultado = _ejecutar(request, "contactos.fusionar", datos).valor
        except acciones.ErrorDeAccion as error:
            return responder(request, url, _validacion(error).messages[0], ok=False)
        movidos = resultado["total"]
        detalle_movidos = f" Se pasaron {movidos} registro{'s' if movidos != 1 else ''}." if movidos else ""
        duplicado = resultado["eliminado"]["texto"]
        return responder(request, _url_detalle(contacto), f"Se juntó «{duplicado}» en «{contacto}».{detalle_movidos}")
    q = (request.GET.get("q") or "").strip()[:120]
    contexto = {"contacto": contacto, "q": q, "candidatos": consultas.candidatos(request.user, contacto, q)}
    return render(request, "djangom/contactos/fusionar.html", contexto)
