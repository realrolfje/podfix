from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import re
from tempfile import TemporaryDirectory


@contextmanager
def artwork_replacement(destination: Path, staging_dir: Path) -> Iterator[Path]:
    with TemporaryDirectory(prefix=".artwork-", dir=staging_dir) as temporary_dir:
        staged = Path(temporary_dir) / destination.name
        yield staged
        staged.replace(destination)


def sanitize_filename(value: str, fallback: str = "episode") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("._-")
    return cleaned or fallback


def sha1_text(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()
