"""Download the fixed public source snapshot and verify every file before accepting it."""

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
REVISION = "ca1eadd2885a277853b01f0ec96fc89094adf71e"
URL_PREFIX = (
    f"https://raw.githubusercontent.com/acp19tag/skill-extraction-dataset/{REVISION}/"
)


def fetch(destination):
    manifest = json.loads((HERE / "source_manifest.json").read_text())
    if manifest["revision"] != REVISION:
        raise ValueError("Unexpected source revision")
    for item in manifest["files"]:
        relative = Path(item["path"])
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or item["url"] != URL_PREFIX + item["path"]
        ):
            raise ValueError("Source manifest contains an unsafe path or URL")
        if not 0 < item["bytes"] <= 20_000_000:
            raise ValueError("Unexpected file size")
        path = destination / relative
        if (
            path.is_file()
            and hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
        ):
            continue
        with urllib.request.urlopen(item["url"], timeout=45) as response:
            data = response.read(item["bytes"] + 1)
        if (
            len(data) != item["bytes"]
            or hashlib.sha256(data).hexdigest() != item["sha256"]
        ):
            raise ValueError(f"Source checksum/length mismatch: {item['path']}")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".partial")
        temporary.write_bytes(data)
        temporary.replace(path)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=HERE.parent / "green_source" / REVISION
    )
    print(fetch(parser.parse_args().output))
