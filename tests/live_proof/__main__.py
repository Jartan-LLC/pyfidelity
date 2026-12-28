"""Starts the live proof suite: `python -m tests.live_proof`."""

import sys

from tests.live_proof.runner import main

if __name__ == "__main__":
    sys.exit(main())
