import argparse
from getpass import getpass

from app.auth.service import create_user, normalize_username
from app.db.database import get_connection


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crea el primer administrador sin mostrar su contraseña."
    )
    parser.add_argument("--username", required=True)
    args = parser.parse_args()
    name = normalize_username(args.username)
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS(SELECT 1 FROM auth_users WHERE role = 'admin')"
            )
            if cursor.fetchone()[0]:
                parser.error(
                    "Ya existe un administrador. Registra más usuarios desde /auth/users."
                )
    password = getpass("Contraseña nueva (12 a 128 caracteres): ")
    confirmation = getpass("Repite la contraseña: ")
    if password != confirmation:
        parser.error("Las contraseñas no coinciden.")
    try:
        user = create_user(name, password, role="admin")
    except ValueError as error:
        parser.error(str(error))
    print(f"Administrador creado: {user['username']}")


if __name__ == "__main__":
    main()
