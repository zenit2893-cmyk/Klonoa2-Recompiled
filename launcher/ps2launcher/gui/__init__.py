"""Графический интерфейс PS2 Recomp Launcher."""

__all__ = ["main"]


def main(argv=None):
    from .app import main as _main
    return _main(argv)
