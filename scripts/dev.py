#!/usr/bin/env python3
"""One-command local demo using an isolated Postgres cluster or DATABASE_URL.

Requires Python 3.12+ and local PostgreSQL binaries. Docker users can run
docker compose up --build instead. Never connects to a guessed existing database.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, cwd=ROOT, **kwargs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--database-port", type=int, default=55432)
    parser.add_argument("--real", action="store_true", help="Also download the pinned official PDF")
    args = parser.parse_args()
    if sys.version_info < (3, 12):  # noqa: UP036 - launcher may run before dependencies exist
        sys.exit("Use Python 3.12 or later.")
    env = dict(os.environ)
    python = ROOT / ".venv/bin/python"
    if not python.exists():
        run([sys.executable, "-m", "venv", ROOT / ".venv"])
    marker = ROOT / ".venv/.rulebook-deps"
    lock_digest = hashlib.sha256((ROOT / "requirements.lock").read_bytes()).hexdigest()
    if not marker.exists() or marker.read_text() != lock_digest:
        run([python, "-m", "pip", "install", "-r", ROOT / "requirements.lock"])
        marker.write_text(lock_digest)
    env["PYTHONPATH"] = str(ROOT / "src")
    if not env.get("DATABASE_URL"):
        for binary in ("initdb", "pg_ctl", "createdb"):
            if not shutil.which(binary):
                sys.exit(
                    "Install PostgreSQL and put its bin directory on PATH, "
                    "or run docker compose up --build."
                )
        if shutil.which("pg_config"):
            shared = subprocess.check_output(["pg_config", "--sharedir"], text=True).strip()
            if not (Path(shared) / "extension/vector.control").is_file():
                sys.exit(
                    "Install pgvector for this PostgreSQL version first, or use "
                    "docker compose up --build. See docs/semantic-retrieval.md."
                )
        cluster = ROOT / "data/postgres"
        cluster.parent.mkdir(exist_ok=True)
        if not (cluster / "PG_VERSION").exists():
            run(
                [
                    "initdb",
                    "-D",
                    cluster,
                    "-U",
                    "rulebook",
                    "-A",
                    "trust",
                    "--encoding=UTF8",
                    "--no-locale",
                ]
            )
        status = subprocess.run(["pg_ctl", "-D", str(cluster), "status"], capture_output=True)
        if status.returncode == 0:
            running_port = int((cluster / "postmaster.pid").read_text().splitlines()[3])
            if running_port != args.database_port:
                sys.exit(
                    f"This project's database is already running on port {running_port}. "
                    f"Use --database-port {running_port} or stop that cluster first."
                )
        if status.returncode:
            run(
                [
                    "pg_ctl",
                    "-D",
                    cluster,
                    "-l",
                    ROOT / "data/postgres.log",
                    "-o",
                    f"-h 127.0.0.1 -p {args.database_port} -k {ROOT / 'data'}",
                    "start",
                ]
            )
        env["DATABASE_URL"] = f"postgresql://rulebook@127.0.0.1:{args.database_port}/rulebook"
        # createdb is repeatable via an explicit existence check, not ignored errors.
        # The child uses installed dependencies; the launcher needs only stdlib.
        check = subprocess.run(
            [
                str(python),
                "-c",
                "import psycopg,sys; "
                "c=psycopg.connect(sys.argv[1]); "
                "sys.exit(0 if c.execute(\"SELECT 1 FROM pg_database WHERE datname='rulebook'\")"
                ".fetchone() else 1)",
                f"postgresql://rulebook@127.0.0.1:{args.database_port}/postgres",
            ],
            env=env,
        )
        if check.returncode == 1:
            run(
                [
                    "createdb",
                    "-h",
                    "127.0.0.1",
                    "-p",
                    args.database_port,
                    "-U",
                    "rulebook",
                    "rulebook",
                ]
            )
        elif check.returncode:
            sys.exit("Could not inspect local PostgreSQL. See the error above.")
    run([python, "-m", "regqa.cli", "migrate"], env=env)
    run([python, "-m", "regqa.cli", "download-model"], env=env)
    run([python, "-m", "regqa.cli", "demo"], env=env)
    run([python, "-m", "regqa.cli", "refresh-jobs", "examples/placements.json"], env=env)
    if args.real:
        run([python, "-m", "regqa.cli", "ingest", "examples/nit-rourkela.json"], env=env)
    print(f"\nOpen http://127.0.0.1:{args.port} — Ctrl+C stops the web server.\n", flush=True)
    try:
        run([python, "-m", "regqa.cli", "serve", "--port", args.port], env=env)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
