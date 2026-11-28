"""Allow `python -m whispr`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
