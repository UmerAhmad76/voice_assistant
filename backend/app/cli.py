"""Operator CLI. Bootstraps the first admin (public sign-up can never create one).
    python -m app.cli create-admin --email you@example.com --name "Your Name"
    python -m app.cli seed-demo-models     (offline demo: no real STT/TTS needed)
The password is read from a hidden prompt, never from argv (argv is visible in `ps` and shell history)."""
import argparse
import getpass
import os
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


def check_speech(model_size: str, device: str, compute_type: str) -> None:
    """Load real weights and exercise both configured voices before seeding routes."""
    from app.ml.providers.espeak import EspeakTts
    from app.ml.providers.faster_whisper import FasterWhisperStt
    tts = EspeakTts()
    stt = FasterWhisperStt({"model_size": model_size, "device": device, "compute_type": compute_type})
    for lang, phrase in (
        ("en", "I need an appointment tomorrow morning."),
        ("ur", "مجھے ڈاکٹر سے ملاقات کرنی ہے۔"),
    ):
        audio = tts.synthesize(phrase, language=lang)
        result = stt.transcribe(audio.audio_wav, language_hint=lang)
        print(f"{lang}: synthesized {audio.duration_ms} ms; recognized {len(result.transcript)} characters", flush=True)
    print("Real speech preflight passed (synthetic audio, not an accuracy benchmark).", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create an admin user")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    sub.add_parser("seed-demo-models", help="register the offline fake STT/TTS/language-id models and route ur/en to them")
    real = sub.add_parser("seed-real-models", help="route ur/en to local Whisper and eSpeak NG")
    preflight = sub.add_parser("prepare-speech", help="verify real model and synthesizer, then seed routes")
    verify = sub.add_parser("check-speech", help="exercise real providers without changing the database")
    for command in (real, preflight, verify):
        command.add_argument("--model-size", default=os.getenv("WHISPER_MODEL", "small"))
        command.add_argument("--device", choices=["cpu", "cuda"], default=os.getenv("WHISPER_DEVICE", "cpu"))
        command.add_argument("--compute-type", default=os.getenv("WHISPER_COMPUTE_TYPE", "int8"))
    args = parser.parse_args()
    if args.command == "seed-demo-models":
        return seed_demo()
    if args.command in {"prepare-speech", "check-speech"}:
        try:
            check_speech(args.model_size, args.device, args.compute_type)
        except Exception as exc:
            print(f"Real speech startup failed: {exc}", file=sys.stderr)
            return 1
        if args.command == "check-speech":
            return 0
    if args.command in {"seed-real-models", "prepare-speech"}:
        from app.services.models_service import seed_real_models
        with get_sessionmaker()() as db:
            ids = seed_real_models(db, model_size=args.model_size, device=args.device, compute_type=args.compute_type)
        print("Real speech routes configured:", {k: str(v) for k, v in ids.items()})
        return 0
    return create_admin(args.email, args.name)


if __name__ == "__main__":
    raise SystemExit(main())
