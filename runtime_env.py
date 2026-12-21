"""Load environment variables from this checkout folder.

The server reads `.env` and `.env.local` next to this file. It does not
fetch variables from Render. A non-empty process value still wins.
"""
from pathlib import Path
import os


def load_environment():
    try:
        from dotenv import dotenv_values
    except ImportError:
        return None
    root = Path(__file__).resolve().parent
    loaded = None
    # .env is the local file. .env.local fills keys that are still blank.
    for name in (".env", ".env.local"):
        path = root / name
        if not path.is_file():
            continue
        for key, value in dotenv_values(path).items():
            if not key or value is None or value == "":
                continue
            current = os.environ.get(key)
            if current is None or current == "":
                os.environ[key] = value
        if loaded is None:
            loaded = path
    return loaded
