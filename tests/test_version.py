from importlib.metadata import version

from tibot import __version__


def test_version_constant() -> None:
    assert __version__ == version("tibot")
