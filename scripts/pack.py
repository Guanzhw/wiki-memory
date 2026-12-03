"""Pack committed runtime files with portable npm permissions. Prints the tarball path."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def pack(destination):
    destination.mkdir(parents=True, exist_ok=True)
    archive = subprocess.check_output(["git", "archive", "HEAD", "--", "package.json", "README.md",
                                       "bin", "docs", "plugin", "integrations"], cwd=ROOT)
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(fileobj=io.BytesIO(archive)) as source:
        stage = Path(tmp)
        source.extractall(stage, filter="data")
        for path in stage.rglob("*"):
            if path.is_file():
                path.chmod(0o755 if path.parent == stage / "bin" else 0o644)
        output = subprocess.check_output(["npm", "pack", "--offline", "--cache", str(stage/".npm-cache"),
                                          "--json", "--pack-destination",
                                          str(destination.resolve())], cwd=stage)
    result, = json.loads(output)
    return destination / result["filename"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    print(pack(parser.parse_args().destination))
