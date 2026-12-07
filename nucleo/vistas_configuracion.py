"""Configuración: razones sociales, parámetros, términos y condiciones, y usuarios.

Leer pide «configuracion.ver» (usuarios: «usuarios.ver»); guardar, «editar». Nada se borra: se desactiva. La única
excepción es una cuenta que nunca dejó rastro (nucleo.usuarios.eliminar): esa sí se elimina.
"""

import secrets
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.auditoria import historial
from djangom.permisos import requiere
from djangom.ui.registro import eventos_de_historial
from djangom.web.contrasena_temporal import marcar_contrasena_temporal

from . import ajustes, roles
from . import usuarios as cuentas
from .color import declaraciones
from .forms import (
    FamiliaForm,
    ParametrosForm,
    RazonSocialForm,
    TerminosForm,
    UmbralesMarcaFormSet,
    UsuarioForm,
)
from .models import (
    AjustePermisos,
    Familia,
    Parametros,
    RazonSocial,
    TerminosCondiciones,
    UmbralMarca,
)
from .roles import bandera

# Sin 0/O ni 1/l/I: la contraseña temporal se dicta o se copia a mano.
ALFABETO = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def solo_direccion(vista):
    """Razones sociales: solo Dirección (en el original, Administración no ve esa tarjeta)."""

    @wraps(vista)
    def envuelta(request, *args, **kwargs):
        if not bandera(request.user, "es_direccion"):
            return permisos.sin_permiso(request, modulo="configuracion")
        return vista(request, *args, **kwargs)

    return envuelta


def contrasena_temporal(largo: int = 16) -> str:
    return "".join(secrets.choice(ALFABETO) for _ in range(largo))


def _solicitudes_pendientes() -> int:
    from catalogos.models import EstadoSolicitudProducto, SolicitudProducto

    return SolicitudProducto.objects.filter(estado=EstadoSolicitudProducto.PENDIENTE).count()


@requiere("configuracion.ver")
def inicio(request):
    return render(
        request,
        "nucleo/configuracion/inicio.html",
        {
            "puede_usuarios": permisos.puede(request.user, "usuarios.ver"),
            "es_direccion": bandera(request.user, "es_direccion"),
            "puede_importar": bandera(request.user, "es_direccion") or bandera(request.user, "es_admin"),
            "puede_esquemas": bandera(request.user, "es_direccion") or bandera(request.user, "es_admin"),
            "solicitudes_pendientes": _solicitudes_pendientes(),
        },
    )


@requiere("configuracion.ver")
@solo_direccion
def razones(request):
    return render(request, "nucleo/configuracion/razones.html", {"razones": RazonSocial.objects.all()})


@requiere("configuracion.ver", editar="configuracion.editar")
@solo_direccion
def razon_form(request, pk=None):
    razon = get_object_or_404(RazonSocial, pk=pk) if pk else None
    form = RazonSocialForm(request.POST or None, request.FILES or None, instance=razon)
    if request.method == "POST" and form.is_valid():
        razon = form.save()
        messages.success(request, f"Se guardó {razon}.")
        return redirect("configuracion:razones")
    titulo = f"Editar {razon}" if razon else "Nueva razón social"
    muestra = declaraciones((form["color_primario"].value() or "").strip())
    return render(
        request,
        "nucleo/configuracion/razon_form.html",
        {"form": form, "razon": razon, "titulo": titulo, "muestra_color": muestra},
    )


@requiere("configuracion.ver", editar="configuracion.editar")
def parametros(request):
    form = ParametrosForm(request.POST or None, instance=Parametros.actuales())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Se guardaron los parámetros.")
        return redirect("configuracion:parametros")
    return render(
        request,
        "nucleo/configuracion/parametros.html",
        {
            "form": form,
            "es_direccion": bandera(request.user, "es_direccion"),
            "umbrales_marca": UmbralMarca.objects.all(),
        },
    )


@requiere("configuracion.ver", editar="configuracion.editar")
@solo_direccion
def umbrales_marca(request):
    """Umbral del forecast por marca: lo decide Dirección (sustituye la única marca de excepción del original)."""
    formset = UmbralesMarcaFormSet(request.POST or None, queryset=UmbralMarca.objects.all(), prefix="umbrales")
    if request.method == "POST" and formset.is_valid():
        formset.save()
        messages.success(request, "Se guardaron los umbrales por marca.")
        return redirect("configuracion:parametros")
    return render(
        request,
        "nucleo/configuracion/umbrales_marca.html",
        {"formset": formset},
        status=422 if request.method == "POST" else 200,
    )


@requiere("configuracion.ver")
def terminos(request):
    lista = TerminosCondiciones.objects.select_related("razon_social")
    return render(request, "nucleo/configuracion/terminos.html", {"terminos": lista})


@requiere("configuracion.ver", editar="configuracion.editar")
def terminos_form(request, pk=None):
    terminos = get_object_or_404(TerminosCondiciones, pk=pk) if pk else None
    form = TerminosForm(request.POST or None, instance=terminos)
    if request.method == "POST" and form.is_valid():
        terminos = form.save()
        messages.success(request, f"Se guardaron «{terminos}».")
        return redirect("configuracion:terminos")
    titulo = f"Editar «{terminos}»" if terminos else "Nuevos términos y condiciones"
    return render(request, "nucleo/configuracion/terminos_form.html", {"form": form, "titulo": titulo})


@requiere("configuracion.ver")
def familias(request):
    filas = [(f, *f.usos()) for f in Familia.objects.all()]
    return render(request, "nucleo/configuracion/familias.html", {"familias": Familia.objects.all(), "filas": filas,
                                                                  "opciones": Familia.objects.all()})


@require_POST
@requiere("configuracion.editar")
def familia_eliminar(request, pk):
    """Elimina una familia. Sin uso se borra; con productos o partidas que la llevan, hay que elegir a qué familia pasan
    (`destino`), para que no queden con una clave que ya no existe."""
    familia = get_object_or_404(Familia, pk=pk)
    productos, partidas = familia.usos()
    destino = Familia.objects.filter(clave=request.POST.get("destino", "")).exclude(pk=familia.pk).first()
    if (productos or partidas) and destino is None:
        messages.error(request, f"«{familia}» la usan {productos} producto(s) y {partidas} partida(s): elige a qué "
                                f"familia pasan para eliminarla.")  # fmt: skip
        return redirect("configuracion:familias")
    nombre = familia.nombre
    with transaction.atomic():
        if destino is not None:
            from almacen.models import FichaProducto
            from comercial.models import PartidaCotizacion

            FichaProducto.objects.filter(familia=familia.clave).update(familia=destino.clave)
            PartidaCotizacion.objects.filter(familia=familia.clave).update(familia=destino.clave)
        familia.delete()
    messages.success(request, f"Se eliminó la familia «{nombre}»" + (f" y sus productos pasaron a «{destino}»."
                                                                      if destino else "."))
    return redirect("configuracion:familias")


@requiere("configuracion.ver", editar="configuracion.editar")
def familia_form(request, pk=None):
    familia = get_object_or_404(Familia, pk=pk) if pk else None
    form = FamiliaForm(request.POST or None, instance=familia)
    if request.method == "POST" and form.is_valid():
        familia = form.save()
        messages.success(request, f"Se guardó la familia «{familia}».")
        return redirect("configuracion:familias")
    titulo = f"Editar «{familia}»" if familia else "Nueva familia de productos"
    return render(request, "nucleo/configuracion/familia_form.html", {"form": form, "titulo": titulo})


@requiere("usuarios.ver")
def usuarios(request):
    lista = (get_user_model().objects.prefetch_related("groups", "ficha_coebsa__razones")
             .order_by("-is_active", "first_name", "username"))  # fmt: skip
    filas = [(u, permisos.rol_de_cuenta(u), roles.puede_gestionar(request.user, u), cuentas.ficha_de(u))
             for u in lista]  # fmt: skip
    return render(request, "nucleo/configuracion/usuarios.html", {"filas": filas})


@requiere("usuarios.ver", editar="usuarios.editar")
def usuario_nuevo(request):
    form = UsuarioForm(request.POST or None, por=request.user)
    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        contrasena = contrasena_temporal()
        with transaction.atomic():
            usuario = get_user_model().objects.create_user(
                username=datos["correo"],
                email=datos["correo"],
                password=contrasena,
                first_name=datos["nombre"],
                last_name=datos["apellidos"],
            )
            permisos.asignar_rol(usuario, datos["rol"])
            cuentas.guardar_ficha(usuario, datos["telefono"], datos["razones"], request.user)
            marcar_contrasena_temporal(usuario, por=request.user)
        # Se muestra en esta respuesta y en ninguna otra: no se guarda en claro ni pasa por un redirect.
        return render(
            request, "nucleo/configuracion/usuario_listo.html", {"usuario": usuario, "contrasena": contrasena}
        )
    return render(request, "nucleo/configuracion/usuario_form.html", {"form": form, "titulo": "Nuevo usuario"})


@requiere("usuarios.ver", editar="usuarios.editar")
def usuario_editar(request, pk):
    usuario = get_object_or_404(get_user_model(), pk=pk)
    if not roles.puede_gestionar(request.user, usuario):
        return permisos.sin_permiso(request, modulo="usuarios")
    rol = permisos.rol_de_cuenta(usuario)
    inicial = {
        "nombre": usuario.first_name,
        "apellidos": usuario.last_name,
        "correo": usuario.username,
        "rol": rol.clave if rol else "",
    }
    ficha = cuentas.ficha_de(usuario)
    if ficha is not None:
        inicial.update(telefono=ficha.telefono, razones=[r.pk for r in ficha.razones.all()])
    inicial["rol_visto"] = inicial["rol"]
    form = UsuarioForm(request.POST or None, initial=inicial, usuario=usuario, por=request.user)
    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        cambia_rol = datos["rol"] != inicial["rol"]
        if usuario.pk == request.user.pk and cambia_rol:
            form.add_error("rol", "No puedes cambiar tu propio rol: pídeselo a otra persona de Dirección.")
        else:
            try:
                with transaction.atomic():
                    # Bajo el mismo candado que ajustes.guardar: un administrador que ajusta a la vez no queda pisado.
                    list(
                        get_user_model().objects.select_for_update().filter(is_active=True).values_list("pk", flat=True)
                    )
                    actual = permisos.rol_de_cuenta(usuario)
                    actual = actual.clave if actual else ""
                    visto = datos["rol_visto"] if "rol_visto" in form.data else inicial["rol"]
                    if actual != visto:
                        # Otra persona cambió el rol desde que se abrió el formulario: no se pisa ni se reasigna a ciegas.
                        raise ajustes.AjusteInvalido("Alguien cambió el rol de esta cuenta mientras editabas: recarga.")
                    cambia_rol = datos["rol"] != actual
                    con_ajustes = (AjustePermisos.objects.select_for_update().filter(usuario=usuario)
                                   .exclude(modulos={}, banderas={}).exists())  # fmt: skip
                    if cambia_rol and con_ajustes and not permisos.es_admin(request.user):
                        # Cambiar el rol borra los ajustes: sin esto, quien no es administrador quitaba así lo que
                        # Dirección recortó.
                        raise ajustes.AjusteInvalido(
                            "Esta cuenta tiene permisos ajustados: su rol lo cambia un administrador."
                        )
                    usuario.first_name, usuario.last_name = datos["nombre"], datos["apellidos"]
                    usuario.username = usuario.email = datos["correo"]
                    usuario.save(update_fields=["first_name", "last_name", "username", "email"])
                    cuentas.guardar_ficha(usuario, datos["telefono"], datos["razones"], request.user)
                    if cambia_rol:
                        permisos.asignar_rol(usuario, datos["rol"])
                        ajustes.borrar(usuario, request.user)
            except ajustes.AjusteInvalido as error:
                form.add_error("rol", str(error))
            else:
                messages.success(request, f"Se guardaron los cambios de {usuario.get_full_name() or usuario.username}.")
                return redirect("configuracion:usuarios")
    return render(
        request,
        "nucleo/configuracion/usuario_form.html",
        {
            "form": form,
            "titulo": f"Editar {usuario.get_full_name() or usuario.username}",
            "cuenta": usuario,
            **_contexto_permisos(usuario),
        },
    )


def _contexto_permisos(cuenta) -> dict:
    if not ajustes.ajustable(cuenta):
        return {"ajustable": False}
    ajuste = ajustes.AjustePermisos.objects.filter(usuario=cuenta).first()
    return {
        "ajustable": True,
        "filas_permisos": ajustes.filas(cuenta),
        "filas_banderas": ajustes.filas_banderas(cuenta),
        "permisos_por_rol": ajustes.permisos_por_rol(),
        "cambios_permisos": eventos_de_historial(historial(ajuste).select_related("usuario")[:10]) if ajuste else [],
    }


@require_POST
@requiere("usuarios.editar")
def usuario_permisos(request, pk):
    """Ajusta módulos y banderas de una cuenta encima de su rol (nucleo.ajustes). Queda en la bitácora."""
    cuenta = get_object_or_404(get_user_model(), pk=pk)
    modulos = {m: "".join(request.POST.getlist(f"m-{m}")) for m, _ in ajustes.MODULOS_AJUSTABLES}
    banderas = {b: request.POST.get(f"b-{b}") == "1" for b in roles.BANDERAS_AJUSTABLES}
    try:
        ajustes.guardar(cuenta, modulos, banderas, request.user)
    except ajustes.AjusteInvalido as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Se guardaron los permisos de {cuenta.get_full_name() or cuenta.username}.")
    return redirect("configuracion:usuario_editar", pk=cuenta.pk)


@require_POST
@requiere("usuarios.editar")
def usuario_activo(request, pk):
    """Desactiva o reactiva desde la lista. Nunca borra."""
    usuario = get_object_or_404(get_user_model(), pk=pk)
    if not roles.puede_gestionar(request.user, usuario):
        return permisos.sin_permiso(request, modulo="usuarios")
    if usuario.pk == request.user.pk:
        messages.error(request, "No puedes desactivar tu propia cuenta.")
        return redirect("configuracion:usuarios")
    usuario.is_active = request.POST.get("activo") == "1"
    usuario.save(update_fields=["is_active"])
    estado = "activa" if usuario.is_active else "desactivada"
    messages.success(request, f"La cuenta de {usuario.get_full_name() or usuario.username} quedó {estado}.")
    return redirect("configuracion:usuarios")


@require_POST
@requiere("usuarios.editar")
def usuario_eliminar(request, pk):
    """Elimina una cuenta que nunca dejó rastro (dada de alta por error). Con historia, se desactiva."""
    usuario = get_object_or_404(get_user_model(), pk=pk)
    if not roles.puede_gestionar(request.user, usuario):
        return permisos.sin_permiso(request, modulo="usuarios")
    nombre = usuario.get_full_name() or usuario.username
    try:
        cuentas.eliminar(usuario, request.user)
    except cuentas.NoSeElimina as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Se eliminó la cuenta de {nombre}.")
    return redirect("configuracion:usuarios")


@require_POST
@requiere("usuarios.editar")
def usuario_restablecer(request, pk):
    """Nueva contraseña temporal para quien olvidó la suya; se muestra una sola vez."""
    usuario = get_object_or_404(get_user_model(), pk=pk)
    if not roles.puede_gestionar(request.user, usuario):
        return permisos.sin_permiso(request, modulo="usuarios")
    contrasena = contrasena_temporal()
    with transaction.atomic():
        usuario.set_password(contrasena)
        usuario.save(update_fields=["password"])
        marcar_contrasena_temporal(usuario, por=request.user)
    return render(
        request,
        "nucleo/configuracion/usuario_listo.html",
        {"usuario": usuario, "contrasena": contrasena, "restablecida": True},
    )
