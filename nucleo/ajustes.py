"""Permisos por cuenta encima del rol: quitar o dar un módulo, una acción o una bandera a una persona.

djangom.permisos (v0.8.1) suma a una cuenta los permisos sueltos y los de grupos que no son de rol, pero no tiene cómo
quitarle uno que su rol le da, ni un punto de extensión para hacerlo (`puede` lee el rol de `usuario._djangom_rol`).
`aplicar` deja en ese atributo un rol con los niveles ajustados y quita de los permisos sueltos los de los módulos
ajustados; el middleware lo hace con `request.user`, así que `permisos.puede`, `requiere`, el menú, la paleta y las
listas respetan el ajuste sin tocarlos. `puede_accion` y `bandera` (nucleo.roles) leen el ajuste por su cuenta.
Para otra cuenta que no sea la de la petición, llamar `aplicar(cuenta)` antes de preguntarle a `permisos.puede`.

Caché: la de djangoM guarda grupos y permisos, no los ajustes; estos se leen de la base en cada petición (una
consulta por el OneToOne), así que un cambio vale desde la siguiente petición sin invalidar nada.
"""

from types import MappingProxyType

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.functional import SimpleLazyObject, empty
from djangom import permisos
from djangom.auditoria import Evento, registrar

from . import roles
from .models import AjustePermisos

# Lo que se ajusta en pantalla: los módulos internos de la matriz, en su orden.
MODULOS_AJUSTABLES = [(c, n) for c, n in roles.MODULOS if c not in roles.MODULOS_EXTERNOS]
NOMBRE_MODULO = dict(MODULOS_AJUSTABLES)
TEXTO_LETRAS = {"": "Ninguno", "V": "Ver", "VC": "Ver y crear", "VE": "Ver y editar", "VCE": "Ver, crear y editar"}


def ajustable(cuenta) -> bool:
    """Dirección (todo) y el superusuario ven todo por definición, y el portal no entra al marco interno: a esos se
    les cambia el rol, no los permisos. Una cuenta desactivada no tiene permisos que ajustar."""
    rol = permisos.rol_de_cuenta(cuenta)
    return (
        cuenta.is_active
        and rol is not None
        and not rol.todo
        and not cuenta.is_superuser
        and rol.clave != "cliente_portal"
    )


def aplicar(usuario):
    """Deja en el objeto `usuario` su rol con los niveles ajustados. Devuelve el mismo objeto."""
    rol = permisos.rol_de(usuario)
    if rol is None or rol.todo or usuario.is_superuser:
        return usuario
    modulos, _ = roles.ajustes_de(usuario)
    modulos = {m: letras for m, letras in modulos.items() if m in permisos.registro.modulos}
    if not modulos:
        return usuario
    niveles = {m: rol.nivel(m) for m in permisos.registro.modulos} | {m: roles.nivel(x) for m, x in modulos.items()}
    usuario._djangom_rol = permisos.Rol(rol.clave, rol.nombre, MappingProxyType(niveles), False, rol.antes, rol.combina)
    # Un permiso suelto del admin («editar_cotizaciones») no debe devolver lo que el ajuste quitó.
    usuario._djangom_codigos = frozenset(c for c in usuario._djangom_codigos if c.partition("_")[2] not in modulos)
    return usuario


class AjustesMiddleware:
    """Después de AuthenticationMiddleware: `request.user` sigue perezoso y, al usarse, ya trae sus ajustes."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        original = getattr(request, "user", None)
        if original is not None:
            request.user = SimpleLazyObject(lambda: aplicar(_real(original)))
        return self.get_response(request)


def _real(usuario):
    if isinstance(usuario, SimpleLazyObject):
        if usuario._wrapped is empty:
            usuario._setup()
        return usuario._wrapped
    return usuario


def normalizar(letras: str) -> str:
    """Crear o editar sin ver no existe: con C o E va también V. Orden fijo «VCE»."""
    elegidas = set(letras) & set("VCE")
    if elegidas & set("CE"):
        elegidas.add("V")
    return "".join(letra for letra in "VCE" if letra in elegidas)


def puede_administrar(cuenta) -> bool:
    """Editar usuarios sin poder entrar a Configuración no sirve: cuentan las dos."""
    cuenta = aplicar(cuenta)
    return permisos.puede(cuenta, "usuarios.editar") and permisos.puede(cuenta, "configuracion.ver")


def quedan_administradores() -> bool:
    """¿Queda al menos una cuenta activa que pueda editar usuarios? Se cuenta con los ajustes ya guardados."""
    for cuenta in get_user_model().objects.filter(is_active=True).order_by("pk"):
        if puede_administrar(cuenta):
            return True
    return False


class AjusteInvalido(Exception):
    pass


def guardar(cuenta, modulos: dict[str, str], banderas: dict[str, bool], por) -> AjustePermisos:
    """Guarda lo que difiere del rol y lo deja en la bitácora. `modulos` y `banderas` traen lo elegido en pantalla
    para cada módulo y bandera ajustable.

    Reglas: quien no es administrador no da lo que él mismo no tiene ni toca el módulo Usuarios (no se escala por aquí,
    ni delegándolo de ida y vuelta); nadie ajusta sus propios permisos salvo un administrador, y nadie se quita a sí
    mismo Configuración › Usuarios; siempre queda alguien que pueda administrar usuarios. Todo corre dentro del candado:
    lo vigente se lee después de bloquear, así un guardado concurrente de un administrador no se pisa."""
    if not ajustable(cuenta):
        raise AjusteInvalido("A esta cuenta se le cambia el rol, no los permisos.")
    admin = permisos.es_admin(por)
    if not admin and cuenta.pk == por.pk:
        # Consejo 2026-11-03: sin esto, quien edita usuarios se devolvía lo que un administrador le había quitado.
        raise AjusteInvalido("Tus propios permisos los ajusta un administrador.")
    try:
        with transaction.atomic():
            # Serializa los guardados (quitarle Usuarios a los dos últimos administradores a la vez, o pisar el ajuste
            # que un administrador acaba de guardar).
            list(get_user_model().objects.select_for_update().filter(is_active=True).values_list("pk", flat=True))
            ajuste, _ = AjustePermisos.objects.select_for_update().get_or_create(usuario=cuenta)
            if por.pk != cuenta.pk:
                # Lo de quien guarda también se relee bajo el candado: un administrador pudo quitárselo hace un momento.
                roles.olvidar_ajustes(por)
                permisos.olvidar(por)
                if not admin and not permisos.puede(aplicar(por), "usuarios.editar"):
                    raise AjusteInvalido("Ya no tienes permiso para editar usuarios.")
            # El acceso de quien guarda se lee ANTES de olvidar cachés: si es la misma instancia, después ya no se distingue.
            accesos_de_por = {
                (m, n): permisos.puede(por, m, n) for m, n in (("usuarios", "editar"), ("configuracion", "ver"))
            }
            roles.olvidar_ajustes(cuenta)
            permisos.olvidar(cuenta)
            vigentes = {modulo: normalizar(roles.letras_de(cuenta, modulo)) for modulo, _ in MODULOS_AJUSTABLES}
            banderas_vigentes = {nombre: roles.bandera(cuenta, nombre) for nombre in roles.BANDERAS_AJUSTABLES}
            elegidos = {modulo: normalizar(modulos.get(modulo, "")) for modulo, _ in MODULOS_AJUSTABLES}
            elegidas = {nombre: bool(banderas.get(nombre)) for nombre in roles.BANDERAS_AJUSTABLES}
            if not admin:
                _validar_sin_escalar(cuenta, por, elegidos, elegidas, vigentes, banderas_vigentes)
            nuevos_modulos = {m: e for m, e in elegidos.items() if e != normalizar(roles.letras_de_rol(cuenta, m))}
            nuevas_banderas = {n: e for n, e in elegidas.items() if e != roles.bandera_de_rol(cuenta, n)}
            antes_m, antes_b = dict(ajuste.modulos), dict(ajuste.banderas)
            ajuste.modulos, ajuste.banderas = nuevos_modulos, nuevas_banderas
            ajuste.save()
            roles.olvidar_ajustes(cuenta)
            permisos.olvidar(cuenta)
            if cuenta.pk == por.pk:
                for modulo, nivel in (("usuarios", "editar"), ("configuracion", "ver")):
                    if accesos_de_por[(modulo, nivel)] and not permisos.puede(aplicar(cuenta), modulo, nivel):
                        raise AjusteInvalido("No puedes quitarte a ti mismo el acceso a Configuración › Usuarios.")
            if not quedan_administradores():
                raise AjusteInvalido("Nadie más podría administrar usuarios: deja ese permiso a alguien.")
            registrar(ajuste, por, Evento.CAMPO, _cambios(cuenta, antes_m, antes_b, nuevos_modulos, nuevas_banderas))
    except AjusteInvalido:
        # La transacción se revirtió: lo cacheado en `cuenta` durante el intento no debe sobrevivir.
        roles.olvidar_ajustes(cuenta)
        permisos.olvidar(cuenta)
        raise
    return ajuste


def _validar_sin_escalar(cuenta, por, elegidos, elegidas, vigentes, banderas_vigentes) -> None:
    """Quien no es administrador: lo que suma se mide contra lo que la cuenta tiene HOY (rol + ajuste) en TODOS los
    módulos y banderas (devolver uno al valor de su rol también es dar lo que un administrador quitó), y el módulo
    Usuarios no lo toca (consejo 2026-11-03)."""
    if elegidos.get("usuarios", vigentes.get("usuarios")) != vigentes.get("usuarios"):
        raise AjusteInvalido("El acceso a Usuarios solo lo cambia un administrador.")
    for modulo, letras in elegidos.items():
        for letra in set(letras) - set(vigentes[modulo]):
            accion = {"V": "ver", "C": "crear", "E": "editar"}[letra]
            if not roles.puede_accion(por, modulo, accion):
                raise AjusteInvalido(f"No puedes dar «{accion}» en {NOMBRE_MODULO[modulo]}: tú no lo tienes.")
    for nombre, valor in elegidas.items():
        if valor and not banderas_vigentes[nombre] and not roles.bandera(por, nombre):
            raise AjusteInvalido(f"No puedes dar «{roles.BANDERAS_AJUSTABLES[nombre]}»: tú no la tienes.")


def _cambios(cuenta, antes_m, antes_b, despues_m, despues_b) -> dict:
    """{«Cotizaciones»: [antes, después]} en palabras, contando lo que da el rol cuando no hay ajuste."""
    cambios = {}
    for modulo in sorted(set(antes_m) | set(despues_m)):
        if modulo not in NOMBRE_MODULO:
            continue
        de_rol = normalizar(roles.letras_de_rol(cuenta, modulo))
        antes, despues = antes_m.get(modulo, de_rol), despues_m.get(modulo, de_rol)
        if antes != despues:
            cambios[NOMBRE_MODULO[modulo]] = [TEXTO_LETRAS.get(antes, antes), TEXTO_LETRAS.get(despues, despues)]
    for nombre in sorted(set(antes_b) | set(despues_b)):
        if nombre not in roles.BANDERAS_AJUSTABLES:
            continue
        de_rol = roles.bandera_de_rol(cuenta, nombre)
        antes, despues = antes_b.get(nombre, de_rol), despues_b.get(nombre, de_rol)
        if antes != despues:
            cambios[roles.BANDERAS_AJUSTABLES[nombre]] = ["Sí" if antes else "No", "Sí" if despues else "No"]
    return cambios


def borrar(cuenta, por) -> None:
    """Al cambiar el rol, los ajustes del anterior dejan de tener sentido: se borran y queda en la bitácora."""
    ajuste = AjustePermisos.objects.filter(usuario=cuenta).first()
    if ajuste is None or not (ajuste.modulos or ajuste.banderas):
        return
    ajuste.modulos, ajuste.banderas = {}, {}
    ajuste.save()
    registrar(ajuste, por, Evento.CAMPO, nota="Se cambió el rol: los permisos vuelven a ser los del rol.")
    roles.olvidar_ajustes(cuenta)


def filas(cuenta) -> list[dict]:
    """Para la pantalla: por módulo, lo que da el rol y lo vigente."""
    salida = []
    for modulo, nombre in MODULOS_AJUSTABLES:
        de_rol = normalizar(roles.letras_de_rol(cuenta, modulo))
        vigente = normalizar(roles.letras_de(cuenta, modulo))
        salida.append(
            {
                "clave": modulo,
                "nombre": nombre,
                "rol": TEXTO_LETRAS.get(de_rol, de_rol),
                "rol_letras": de_rol,
                "nivel": TEXTO_LETRAS.get(vigente, vigente),
                "vigente": vigente,
                "ajustado": vigente != de_rol,
                "ver": "V" in vigente,
                "crear": "C" in vigente,
                "editar": "E" in vigente,
            }
        )
    return salida


def permisos_por_rol() -> dict:
    """Lo que da cada rol, para que la pantalla muestre al instante el rol elegido (sin guardar nada):
    {rol: {"m": {módulo: texto, letras}, "b": {bandera: «Sí» o «No»}}}."""
    salida = {}
    for clave, _ in permisos.opciones_de_rol():
        letras = {m: normalizar(roles.letras(clave, m)) for m, _ in MODULOS_AJUSTABLES}
        banderas = {b: b in roles.BANDERAS_DE.get(clave, frozenset()) for b in roles.BANDERAS_AJUSTABLES}
        salida[clave] = {"m": {m: [TEXTO_LETRAS.get(v, v), v] for m, v in letras.items()}, "b": banderas}
    return salida


def filas_banderas(cuenta) -> list[dict]:
    salida = []
    for nombre, texto in roles.BANDERAS_AJUSTABLES.items():
        de_rol, vigente = roles.bandera_de_rol(cuenta, nombre), roles.bandera(cuenta, nombre)
        salida.append(
            {
                "clave": nombre,
                "nombre": texto,
                "rol": "Sí" if de_rol else "No",
                "rol_letras": "1" if de_rol else "0",
                "nivel": "Sí" if vigente else "No",
                "activa": vigente,
                "ajustado": vigente != de_rol,
            }
        )
    return salida
