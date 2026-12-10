
"""Hash-checked acquisition of the two documented research sources."""

from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


RETAIL_URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
RETAIL_SHA = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
TRIGEIRO_URL = "https://www.suerie.de/testsets/clspl/data.tar.bz2"
TRIGEIRO_SHA = "ea1d692c97065ff84dd54ba4769c83f058e4afc0bc2f9a92203da04fcf3d492b"


def file_hash(path):
    with Path(path).open("rb") as stream:
        checksum = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
        return checksum.hexdigest()


def acquire(path, url, expected):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if file_hash(path) != expected:
            raise ValueError(f"source checksum mismatch: {path}")
        return path
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            with urlopen(url, timeout=60) as response:
                copyfileobj(response, stream)
        if file_hash(temporary) != expected:
            raise ValueError("downloaded archive checksum differs from the frozen source")
        temporary.replace(path)
        return path
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
