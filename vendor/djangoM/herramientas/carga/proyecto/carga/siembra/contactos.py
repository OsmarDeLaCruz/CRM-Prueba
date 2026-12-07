"""Contactos: 20 mil a escala 1 (85 % empresas), con personas, direcciones, etiquetas y su historia."""

from djangom.contactos.models import Contacto, Direccion, Etiqueta, PersonaDeContacto

from .base import GIROS, Contexto, bitacora

DEPENDE = ()


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    etiquetas = Etiqueta.objects.bulk_create([Etiqueta(nombre=g) for g in GIROS[:12]])
    contactos = []
    for i in range(ctx.n(20_000)):
        empresa = a.random() < 0.85
        nombre = ctx.empresa() if empresa else ctx.persona()
        contactos.append(
            Contacto(
                tipo="empresa" if empresa else "persona",
                nombre=nombre,
                nombre_comercial=nombre.split(" S.")[0] if empresa else "",
                es_cliente=a.random() < 0.9,
                es_proveedor=a.random() < 0.15,
                correo=f"contacto{i}@ejemplo.mx",
                telefono=f"33{a.randint(10_000_000, 99_999_999)}",
                responsable=a.choice(ctx.vendedores),
                activo=a.random() < 0.95,
            )
        )
    contactos = Contacto.objects.bulk_create(contactos, batch_size=5000)
    # auto_now_add pisa lo que traiga el objeto: el alta repartida en 3 años va después, para que los periodos midan.
    for c in contactos:
        c.creado = ctx.fecha()
    Contacto.objects.bulk_update(contactos, ["creado"], batch_size=5000)
    Contacto.etiquetas.through.objects.bulk_create(
        [Contacto.etiquetas.through(contacto_id=c.pk, etiqueta_id=a.choice(etiquetas).pk) for c in contactos if a.random() < 0.4],
        batch_size=5000,
    )  # fmt: skip
    personas, direcciones = [], []
    for c in contactos:
        if c.tipo == "empresa":
            for j in range(a.randint(0, 3)):
                personas.append(PersonaDeContacto(contacto=c, nombre=ctx.persona(), puesto="Compras",
                                                  correo=f"p{c.pk}.{j}@ejemplo.mx", principal=j == 0))  # fmt: skip
        if a.random() < 0.7:
            direcciones.append(Direccion(contacto=c, calle="Av. Juárez", numero_exterior=str(a.randint(1, 3000)),
                                         municipio="Guadalajara", estado="JAL", cp="44100", principal=True))  # fmt: skip
    PersonaDeContacto.objects.bulk_create(personas, batch_size=5000)
    Direccion.objects.bulk_create(direcciones, batch_size=5000)
    bitacora(ctx, contactos, por_objeto=2)
    activos = [c for c in contactos if c.activo]
    return {
        "pks": [c.pk for c in a.sample(activos, min(2000, len(activos)))],
        "palabras": ["perez", "industrial", "gomez sa", "logistica", "jose", "hernandez cruz", "quimica", "ana"],
        "prefijos": ["pe", "per", "pere", "in", "ind", "lo", "log", "go", "gom"],
    }
