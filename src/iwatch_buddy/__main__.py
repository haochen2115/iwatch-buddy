"""Allow `python -m iwatch_buddy ...` to work identically to the `iwatch-buddy` entrypoint."""

from iwatch_buddy.cli import main

if __name__ == "__main__":
    main()
