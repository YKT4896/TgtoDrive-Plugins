"""Build a reproducible ZIP using a fixed runtime allowlist."""

import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

FILES = (
    "plugin.json",
    "plugin.py",
    "rescue_api.py",
    "rescue_names.py",
    "page.html",
    "page.js",
    "page.css",
    "README.md",
)


def main():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / "plugin.json").read_text(encoding="utf8"))
    output = root / "dist" / f"{manifest['id']}-v{manifest['version']}.zip"
    output.parent.mkdir(exist_ok=True)
    content = {n: (root / n).read_text(encoding="utf8").encode() for n in FILES}
    with ZipFile(output, "x") as z:
        for name, data in content.items():
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(output) as z:
        assert z.testzip() is None and z.namelist() == list(FILES)
        assert all(z.read(n) == content[n] for n in FILES)
        assert len(z.read("plugin.json")) <= 65536
        assert sum(i.file_size for i in z.infolist()) <= 50 * 1024 * 1024
    assert output.stat().st_size <= 10 * 1024 * 1024
    print(
        output.name,
        output.stat().st_size,
        hashlib.sha256(output.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    main()
