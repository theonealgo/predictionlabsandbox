"""Load this checkout's environment file; explicit process settings win."""
from pathlib import Path


def load_environment():
    try:
        from dotenv import load_dotenv
    except ImportError:
        return None
    root = Path(__file__).resolve().parent
    loaded = None
    # .env is the file owners paste Render variables into.
    # .env.local can add local-only overrides for keys .env left blank.
    # Existing process environment variables still win.
    for name in (".env", ".env.local"):
        path = root / name
        if path.is_file():
            load_dotenv(path, override=False)
            if loaded is None:
                loaded = path
    return loaded
