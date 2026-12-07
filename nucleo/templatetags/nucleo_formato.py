from django import template

register = template.Library()


@register.filter
def telefono_legible(valor) -> str:
    """«523312345678» -> «+52 33 1234 5678»; a 10 dígitos, «33 1234 5678». Cualquier otra forma se deja tal cual."""
    texto = str(valor or "")
    digitos = "".join(c for c in texto if c.isdigit())
    prefijo = ""
    if len(digitos) == 12 and digitos.startswith("52"):
        prefijo, digitos = "+52 ", digitos[2:]
    if len(digitos) != 10:
        return texto
    return f"{prefijo}{digitos[:2]} {digitos[2:6]} {digitos[6:]}"
