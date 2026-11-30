"""Atomic replacement with bounded retries for transient Windows file locks."""

import os
from time import sleep


def replace_file(source, destination):
    for attempt in range(6):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 5:
                raise
            sleep(0.01 * 2 ** attempt)
