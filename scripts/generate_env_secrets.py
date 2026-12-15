"""Fill the secrets of .env and create secrets/htpasswd, for a new deployment or a rotation.

Usage:
    python scripts/generate_env_secrets.py              # add the missing secrets only
    python scripts/generate_env_secrets.py --rotate     # replace every generated secret
    python scripts/generate_env_secrets.py --web-user alice

Values already present are kept unless --rotate is given. Secrets are printed nowhere but the
web user's password, shown once. After a rotation, `docker compose up -d` applies them: the
db-roles service resets the Postgres passwords, minio-init the MinIO ones. The MLflow admin
password is set at the first start only (change it in MLflow afterwards).
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GENERATED = (
    "POSTGRES_PASSWORD", "API_DB_PASSWORD", "AIRFLOW_DB_PASSWORD", "AIRFLOW_ADMIN_PASSWORD",
    "AIRFLOW_JWT_SECRET", "AIRFLOW_SECRET_KEY", "REDIS_PASSWORD", "KAFKA_PASSWORD",
    "MINIO_ROOT_PASSWORD", "MINIO_PIPELINE_PASSWORD", "MINIO_BRONZE_PASSWORD",
    "MINIO_READER_PASSWORD", "MLFLOW_ADMIN_PASSWORD", "MLFLOW_SECRET_KEY", "GRAFANA_ADMIN_PASSWORD",
    "WEB_API_TOKEN",
)  # fmt: skip


def secret(name: str) -> str:
    """A fresh random value for ``name`` (URL- and shell-safe).

    Args:
        name: Variable name.

    Returns:
        The value: a Fernet key for AIRFLOW_FERNET_KEY, else 32 random bytes in hex.
    """
    if name == "AIRFLOW_FERNET_KEY":
        return base64.urlsafe_b64encode(os.urandom(32)).decode()
    return secrets.token_hex(32)


def read_env(path: Path) -> dict[str, str]:
    """The variables of a .env file (comments and blank lines skipped).

    Args:
        path: The file.

    Returns:
        Name to value, empty if the file does not exist.
    """
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return {k.strip(): v.strip() for k, v in pairs if not k.lstrip().startswith("#")}


def update_env(path: Path, values: dict[str, str]) -> None:
    """Set ``values`` in the .env file, in place, keeping its other lines; mode 600.

    Args:
        path: The file.
        values: Variables to set.
    """
    lines = path.read_text().splitlines() if path.exists() else []
    pending = dict(values)
    out = []
    for line in lines:
        name = line.split("=", 1)[0].strip()
        out.append(f"{name}={pending.pop(name)}" if name in pending and "=" in line else line)
    out += [f"{k}={v}" for k, v in pending.items()]
    path.write_text("\n".join(out) + "\n")
    path.chmod(0o600)


def write_htpasswd(path: Path, user: str) -> str:
    """Create the web proxy's password file with one user (SHA-512 crypt, via openssl).

    Args:
        path: secrets/htpasswd.
        user: Login.

    Returns:
        The generated password, to hand to the user.
    """
    password = secrets.token_urlsafe(18)
    hashed = subprocess.run(  # noqa: S603 (fixed command, password on stdin)
        ["openssl", "passwd", "-6", "-stdin"],  # noqa: S607
        input=password, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.write_text(f"{user}:{hashed}\n")
    path.chmod(0o644)  # read by the unprivileged nginx of the web container
    return password


def main() -> None:
    """Generate the missing (or, with --rotate, all) secrets."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", type=Path, default=ROOT / ".env")
    parser.add_argument("--rotate", action="store_true")
    parser.add_argument("--web-user", help="(re)create secrets/htpasswd with this user")
    args = parser.parse_args()
    current = read_env(args.env)
    names = (*GENERATED, "AIRFLOW_FERNET_KEY")
    fresh = {n: secret(n) for n in names if args.rotate or not current.get(n)}
    if not current.get("MINIO_ROOT_USER"):
        fresh["MINIO_ROOT_USER"] = "ais-admin"
    update_env(args.env, fresh)
    print(f"{len(fresh)} value(s) written to {args.env}")
    htpasswd = ROOT / "secrets" / "htpasswd"
    if args.web_user:
        print(f"web user {args.web_user}, password: {write_htpasswd(htpasswd, args.web_user)}")
    elif not htpasswd.exists():
        htpasswd.parent.mkdir(mode=0o700, exist_ok=True)
        htpasswd.write_text("")  # no user yet: set WEB_AUTH_REALM=off or run --web-user
        htpasswd.chmod(0o644)


if __name__ == "__main__":
    main()
