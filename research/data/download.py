"""Download the research datasets into research/data/raw/ and verify their SHA-256 digests.

Usage::

    python research/data/download.py [--raw-dir DIR]

Each dataset is one zip archive, pinned by its SHA-256 digest (VN1 and VN2 by an exact commit of their
GitHub repositories). The archive is streamed to disk (with retries), verified, kept as ``raw/<name>.zip``
and extracted into ``raw/<name>/``. Re-running is cheap: an archive whose digest matches is not downloaded
again, and an extraction whose files match the archive (size and CRC-32) is not redone. Standard library
only.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import shutil
import urllib.request
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ATTEMPTS = 4
CHUNK_BYTES = 1 << 20
TIMEOUT_SECONDS = 120
USER_AGENT = "almanac-research-data/1.0"
VN1_COMMIT = "281dccfa449442774690e9ad639a7d9405e6620c"
VN2_COMMIT = "41058c56e6e981f97f2a584a563f51ae8434d6a3"


@dataclass(frozen=True, slots=True)
class Dataset:
    """A zip archive to fetch, its digest, and how to lay out its files."""

    name: str
    url: str
    sha256: str
    strip_prefix: str = ""
    file_digests: Mapping[str, str] = field(default_factory=dict)


DATASETS = (
    Dataset(
        name="online_retail_ii",
        url="https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip",
        sha256="572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb",
        file_digests={
            "online_retail_II.xlsx": "bcbe73b35f5b7babf197fb0cb983a11f5d9ff929078d4aa53d171b1f2df2e980",
        },
    ),
    Dataset(
        name="vn1",
        url=f"https://codeload.github.com/SupChains/VN1/zip/{VN1_COMMIT}",
        sha256="4c6b9620a3c3e3ee9ca6ac954c2b3744aa33ee8c93a555e0224a3d114bc0695a",
        strip_prefix=f"VN1-{VN1_COMMIT}/",
    ),
    Dataset(
        name="vn2",
        url=f"https://codeload.github.com/SupChains/VN2/zip/{VN2_COMMIT}",
        sha256="6ea66b4da3a50f836c563e413885e30ca2654ebab36d1551375f27d010c778b5",
        strip_prefix=f"VN2-{VN2_COMMIT}/",
    ),
)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(dataset: Dataset, archive: Path) -> None:
    """Download the archive unless a verified copy exists. A digest mismatch leaves nothing behind.

    A dropped connection is retried from the start: none of the sources honours range requests.
    """
    if archive.exists() and sha256_of(archive) == dataset.sha256:
        print(f"{dataset.name}: archive verified, not downloaded again")
        return
    if not dataset.url.startswith("https://"):
        raise ValueError(f"{dataset.name}: refusing a non-HTTPS URL")
    partial = archive.with_name(archive.name + ".part")
    for attempt in range(1, ATTEMPTS + 1):
        try:
            download(dataset.url, partial)
            break
        except (OSError, http.client.HTTPException) as error:
            if attempt == ATTEMPTS:
                partial.unlink(missing_ok=True)
                raise
            print(f"{dataset.name}: attempt {attempt} of {ATTEMPTS} failed ({error!r}), retrying")
    digest = sha256_of(partial)
    if digest != dataset.sha256:
        partial.unlink()
        raise ValueError(f"{dataset.name}: SHA-256 {digest} does not match {dataset.sha256}")
    partial.replace(archive)
    print(f"{dataset.name}: downloaded {archive.stat().st_size / 1e6:.1f} MB, SHA-256 verified")


def download(url: str, partial: Path) -> None:
    # fetch() admits HTTPS URLs only.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response, partial.open("wb") as out:  # noqa: S310
        shutil.copyfileobj(response, out, CHUNK_BYTES)


def members(bundle: zipfile.ZipFile, strip_prefix: str) -> Iterator[tuple[zipfile.ZipInfo, PurePosixPath]]:
    """File entries of the archive with their path below ``strip_prefix``, rejecting unsafe paths."""
    for info in bundle.infolist():
        if info.is_dir():
            continue
        if not info.filename.startswith(strip_prefix):
            raise ValueError(f"unexpected archive entry outside {strip_prefix!r}: {info.filename}")
        relative = PurePosixPath(info.filename.removeprefix(strip_prefix))
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"unsafe archive entry: {info.filename}")
        yield info, relative


def crc32_of(path: Path) -> int:
    crc = 0
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            crc = zlib.crc32(chunk, crc)
    return crc


def is_extracted(bundle: zipfile.ZipFile, target: Path, strip_prefix: str) -> bool:
    for info, relative in members(bundle, strip_prefix):
        path = target / relative
        if not path.is_file() or path.stat().st_size != info.file_size or crc32_of(path) != info.CRC:
            return False
    return True


def extract(dataset: Dataset, archive: Path, target: Path) -> None:
    """Extract into ``target`` through a temporary folder, so a failed run never leaves a partial copy."""
    with zipfile.ZipFile(archive) as bundle:
        if target.exists() and is_extracted(bundle, target, dataset.strip_prefix):
            print(f"{dataset.name}: files verified in {target}")
        else:
            staging = target.with_name(target.name + ".tmp")
            if staging.exists():
                shutil.rmtree(staging)
            count = 0
            for info, relative in members(bundle, dataset.strip_prefix):
                path = staging / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, path.open("wb") as out:
                    shutil.copyfileobj(source, out, CHUNK_BYTES)
                count += 1
            if target.exists():
                shutil.rmtree(target)
            staging.replace(target)
            print(f"{dataset.name}: extracted {count} files into {target}")
    for name, expected in dataset.file_digests.items():
        if sha256_of(target / name) != expected:
            raise ValueError(f"{dataset.name}: SHA-256 of {name} does not match {expected}")
        print(f"{dataset.name}: {name} SHA-256 verified")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--raw-dir", type=Path, default=Path(__file__).resolve().parent / "raw")
    raw_dir: Path = parser.parse_args().raw_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    for dataset in DATASETS:
        archive = raw_dir / f"{dataset.name}.zip"
        fetch(dataset, archive)
        extract(dataset, archive, raw_dir / dataset.name)


if __name__ == "__main__":
    main()
