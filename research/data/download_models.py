"""Download the pretrained forecasting models into research/.cache/models/ and verify their SHA-256 digests.

Usage::

    python research/data/download_models.py [--models-dir DIR] [--only NAME ...]

huggingface.co is not reachable from the research machines, so the weights come from the ModelScope
mirror of the official Amazon repositories. Every file is pinned twice: by the ModelScope commit it is read
from and by its SHA-256 digest, as published by ModelScope's file API
(``GET https://modelscope.cn/api/v1/models/<id>/repo/files?Recursive=true`` lists ``Path``, ``Size`` and
``Sha256``). A file is streamed to ``<name>.part``, verified, then moved into place, so an interrupted or
corrupted download never leaves a file that looks complete. Files that already verify are not downloaded
again. Standard library only.

The model cards declare the Apache-2.0 licence (see research/data/LICENSES.md); ``README.md`` is kept next
to the weights as the record of that card.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import shutil
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ATTEMPTS = 4
CHUNK_BYTES = 1 << 20
TIMEOUT_SECONDS = 120
USER_AGENT = "almanac-research-data/1.0"
MIRROR = "https://modelscope.cn/models"
MODELS_DIR = Path(__file__).resolve().parents[1] / ".cache" / "models"


@dataclass(frozen=True, slots=True)
class ModelFile:
    """One file of a model repository, pinned by the commit it is read from and its digest."""

    path: str
    revision: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Model:
    """A model repository on the mirror and the files the chronos-forecasting loader needs."""

    name: str
    repo: str
    files: tuple[ModelFile, ...]


MODELS = (
    Model(
        name="chronos-bolt-small",
        repo="amazon/chronos-bolt-small",
        files=(
            ModelFile(
                "config.json",
                "170926c82a620f787203191d1eda5204375e0f68",
                1121,
                "9ca0ebbe049ccebacb0546361e8aa728f0cf104cd18d1838d78d296aa317bd21",
            ),
            ModelFile(
                "model.safetensors",
                "170926c82a620f787203191d1eda5204375e0f68",
                190888824,
                "06a6a19bbe74bc10a9cd193bd4bf2bf638ae07f7e0d51653ae7ab8ea968a21dd",
            ),
            ModelFile(
                "README.md",
                "f9d5a9d92757c3260d0559ec8a75073d407e9a89",
                8662,
                "e7a41f030a7250d67a01200512dd9fb8619d3c708f9e68ef18bc620521979219",
            ),
        ),
    ),
    Model(
        name="chronos-2",
        repo="amazon/chronos-2",
        files=(
            ModelFile(
                "config.json",
                "b34f25ec7af3f5ad34da93645c703c1a013aef2c",
                1067,
                "ef1143bfdc9c0376d9a056eefca46cb4b1ec3d0ffacd541ff56feb40fb708031",
            ),
            ModelFile(
                "model.safetensors",
                "b34f25ec7af3f5ad34da93645c703c1a013aef2c",
                477930472,
                "ddcda3c7508bf2528087723e98a20707cc04b7f370ae275a9fd88078ddba4f42",
            ),
            ModelFile(
                "README.md",
                "d2f96c6a0767cae8e7cf5e92e3178443992b565c",
                7773,
                "c7b29bc88f5bc3ebc6e7213b6353be80090d671fefa4aa74ed20498838c16558",
            ),
        ),
    ),
)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def is_verified(path: Path, file: ModelFile) -> bool:
    return path.is_file() and path.stat().st_size == file.size and sha256_of(path) == file.sha256


def url_of(model: Model, file: ModelFile) -> str:
    return f"{MIRROR}/{model.repo}/resolve/{file.revision}/{file.path}"


def download(url: str, partial: Path) -> None:
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-HTTPS URL: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response, partial.open("wb") as out:  # noqa: S310
        shutil.copyfileobj(response, out, CHUNK_BYTES)


def fetch(model: Model, file: ModelFile, target: Path) -> None:
    """Download one file unless a verified copy exists; a digest mismatch leaves nothing behind."""
    label = f"{model.name}/{file.path}"
    if is_verified(target, file):
        print(f"{label}: verified, not downloaded again")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    for attempt in range(1, ATTEMPTS + 1):
        try:
            download(url_of(model, file), partial)
            break
        except (OSError, http.client.HTTPException) as error:
            if attempt == ATTEMPTS:
                partial.unlink(missing_ok=True)
                raise
            print(f"{label}: attempt {attempt} of {ATTEMPTS} failed ({error!r}), retrying")
    if not is_verified(partial, file):
        partial.unlink()
        raise ValueError(f"{label}: size or SHA-256 does not match the pinned {file.sha256}")
    partial.replace(target)
    print(f"{label}: downloaded {file.size / 1e6:.1f} MB, SHA-256 verified")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--models-dir", type=Path, default=MODELS_DIR)
    parser.add_argument("--only", nargs="*", choices=[m.name for m in MODELS], help="models to fetch")
    args = parser.parse_args()
    for model in MODELS:
        if args.only and model.name not in args.only:
            continue
        for file in model.files:
            fetch(model, file, args.models_dir / model.name / file.path)


if __name__ == "__main__":
    main()
