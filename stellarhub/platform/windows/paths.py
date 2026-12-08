"""Windows: where an installed copy keeps things (base.paths). The same folders stellarhub/paths.py and the engine use
today. Owner: WP-A."""
import os


def data_dir():
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "StellarHub")


def local_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA") or data_dir(), "StellarHub")


def log_dir():
    return data_dir()


def machine_dir():
    return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "StellarHub")
