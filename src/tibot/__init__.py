"""TIBot package."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("tibot")
except PackageNotFoundError:
    __version__ = "unknown"
