from tibot import __version__


def test_version_constant() -> None:
    assert __version__ == "1.1.0beta0"
