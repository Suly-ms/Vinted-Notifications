"""Set a new password for an account, from the command line (e.g. a forgotten admin password).

Usage (Docker Compose):
    docker compose exec deal-watcher python -m scripts.reset_password <username>

The new password is read from the terminal, never from the command line (it would end up in the shell history).
"""

import getpass
import sys

import accounts
import db


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    user = db.get_user_by_username(argv[1])
    if user is None:
        print(f"No account named {argv[1]!r}.")
        return 1
    password = getpass.getpass("New password: ")
    error = accounts.validate_password(password, getpass.getpass("Repeat: "))
    if error:
        print(error)
        return 1
    db.set_password_hash(user[0], accounts.hash_password(password))
    print(f"Password of {user[1]!r} changed. Its open sessions are logged out.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    finally:
        db.close_pool()
