"""Las cuentas con las que COEBSA arranca en producción: correo de la empresa, nombre y rol.

Sin contraseñas: las genera `crear_cuentas_coebsa` al crearlas (temporales, se cambian al primer ingreso). Las empresas
de cada cuenta las asigna Dirección después, en Configuración › Usuarios; mientras no tenga ninguna, la cuenta ve todas.
"""

# (correo, nombre, apellidos, rol)
CUENTAS: tuple[tuple[str, str, str, str], ...] = (
    ("admin@coebsa.com", "Administrador", "TI", "direccion"),  # cuenta compartida del departamento de TI
    ("direccion@coebsa.com", "Juan Carlos", "Fraga", "direccion"),
    ("aplicaciones@coebsa.com", "Carlos Eduardo", "Fraga", "ventas"),
    ("ventas1@coebsa.com", "Mauricio", "Fraga", "ventas"),
    ("ggodinez@coebsa.com", "Gustavo", "Godinez", "ventas"),
    ("jpalomino@coebsa.com", "José", "Palomino", "ventas"),
    ("egutierrez@coebsa.com", "Erika", "Gutierrez", "administracion"),
    ("isabelp@coebsa.com", "Isabel", "Peña", "compras"),
    ("compras@coebsa.mx", "Elizabeth", "", "administracion"),
)
