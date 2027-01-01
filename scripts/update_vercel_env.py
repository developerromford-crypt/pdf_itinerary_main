"""Copy the database addresses from .env to the live Vercel site (values are never printed).

First sign in with the account that owns the project:  vercel login
Then run:                                               .venv/Scripts/python.exe scripts/update_vercel_env.py
Add --check to test the .env values without sending anything. Redeploy afterwards: Vercel only
uses new values in a new deployment.
"""
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
# Name on Vercel -> name in .env
NAMES = {
    "DATABASE_URL": "DATABASE_URL",
    "DATABASE_URL_UNPOOLED": "DATABASE_URL_UNPOOLED",
}


def main() -> int:
    env = dotenv_values(ROOT / ".env")
    values = {name: (env.get(source) or "").strip() for name, source in NAMES.items()}
    for name, value in values.items():
        if not value:
            print(f"STOPPED: {NAMES[name]} is empty in .env. Nothing was sent.")
            return 1
        if name.startswith("DATABASE_URL") and not value.startswith(("postgresql://", "postgres://")):
            print(f"STOPPED: {name} in .env is not a Neon connection string. Nothing was sent.")
            return 1
    if "--check" in sys.argv:
        print("OK: all values are present in .env. Nothing was sent.")
        return 0

    vercel = shutil.which("vercel")
    if not vercel:
        print("STOPPED: the vercel command is not installed.")
        return 1
    for name, value in values.items():
        # The value goes through stdin, so it never appears in the command line or on screen
        result = subprocess.run(
            [vercel, "env", "add", name, "--environment", "production", "--sensitive", "--force", "--yes"],
            input=value.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT,
        )
        if result.returncode != 0:
            output = result.stdout.decode("utf-8", "replace")
            for secret in values.values():
                output = output.replace(secret, "<hidden>")
            print(f"FAILED: {name}\n{output}")
            return 1
        print(f"Saved on Vercel: {name}")
    print("All saved. Now redeploy the site.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
