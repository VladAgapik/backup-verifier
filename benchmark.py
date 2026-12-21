"""Локальный замер verify_file. Синтетические ZIP не попадают в реестр."""
import csv
import hashlib
from pathlib import Path
import random
from statistics import median
import tempfile
from time import perf_counter_ns
from zipfile import ZipFile, ZIP_STORED

from verifier import BLOCK, verify_file


def measure():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bench.zip"
        for mib in (1, 8, 32, 64):
            rng = random.Random(17)
            with ZipFile(path, "w", ZIP_STORED) as z, z.open("part.bin", "w") as stream:
                for _ in range(mib):
                    stream.write(rng.randbytes(BLOCK))
            with path.open("rb") as f:
                reference = hashlib.file_digest(f, "sha256").hexdigest()
            assert verify_file(path, reference).status == "SUCCESS"
            elapsed = []
            for _ in range(7):
                start = perf_counter_ns()
                result = verify_file(path, reference)
                elapsed.append(round((perf_counter_ns() - start) / 1e6, 3))
                assert result.status == "SUCCESS"
            yield [mib, path.stat().st_size, *elapsed, median(elapsed),
                   round(mib * 1000 / median(elapsed), 1)]


if __name__ == "__main__":
    with Path("benchmark.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["MiB", "zip_bytes", *[f"t{i}_ms" for i in range(1,8)],
                         "median_ms", "MiB_per_second"])
        for row in measure():
            print(row)
            writer.writerow(row)
