"""Operator CLI. Bootstraps the first admin (public sign-up can never create one).
    python -m app.cli create-admin --email you@example.com --name "Your Name"
    python -m app.cli seed-demo-models     (offline demo: no real STT/TTS needed)
The password is read from a hidden prompt, never from argv (argv is visible in `ps` and shell history)."""
import argparse
import getpass
import sys

from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.db.enums import UserRole
from app.db.session import get_sessionmaker
from app.repositories import users as users_repo


def create_admin(email: str, name: str) -> int:
    password = getpass.getpass("Password (min 12 chars): ")
    if len(password) < 12 or password != getpass.getpass("Repeat password: "):
        print("Passwords must match and be at least 12 characters.", file=sys.stderr)
        return 1
    with get_sessionmaker()() as db:
        try:
            user = users_repo.add(db, email=email.strip().lower(), password_hash=hash_password(password),
                                  display_name=name.strip(), role=UserRole.ADMIN.value)
            db.commit()
        except IntegrityError:
            db.rollback()
            print("That email is already registered.", file=sys.stderr)
            return 1
    print(f"Admin created: {user.id}")
    return 0


def seed_demo() -> int:
    from app.services.models_service import seed_demo_models
    with get_sessionmaker()() as db:
        ids = seed_demo_models(db)
    print("Demo models registered and routed for ur/en:", {k: str(v) for k, v in ids.items()})
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create an admin user")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    sub.add_parser("seed-demo-models", help="register the offline fake STT/TTS/language-id models and route ur/en to them")
    args = parser.parse_args()
    if args.command == "seed-demo-models":
        return seed_demo()
    return create_admin(args.email, args.name)


if __name__ == "__main__":
    raise SystemExit(main())
