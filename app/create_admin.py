import getpass
import sys

from pydantic import ValidationError

from app import repository
from app.db import pool
from app.models import UserCreate
from app.security import hash_password


def main() -> None:
    if len(sys.argv) != 2:
        print("Usage: python -m app.create_admin <email>")
        sys.exit(1)
    email = sys.argv[1].strip().lower()

    pool.open(wait=True)
    try:
        if repository.promote_to_admin(email):
            print(f"{email} already existed and is now an admin.")
            return

        password = getpass.getpass("Password for the new admin: ")
        if getpass.getpass("Repeat the password: ") != password:
            print("Passwords do not match.")
            sys.exit(1)

        try:
            UserCreate(email=email, password=password)
        except ValidationError as error:
            for problem in error.errors():
                print(f"{problem['loc'][-1]}: {problem['msg']}")
            sys.exit(1)

        repository.create_user(email, hash_password(password), role="admin")
        print(f"Created admin {email}.")
    finally:
        pool.close()


if __name__ == "__main__":
    main()