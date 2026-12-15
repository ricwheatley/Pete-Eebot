"""Package only reviewed assets. Never read credentials, modify a Site or call Pete."""

import argparse
import base64
import io
import json
import re
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def build(output: Path, project_id: str | None) -> None:
    if project_id and not re.fullmatch(r"appgprj_[a-zA-Z0-9_-]+", project_id):
        raise ValueError("Expected a Sites project ID")
    output.mkdir(parents=True, exist_ok=True)
    entries = ("plugin.json", "skills/pete-food-photo/SKILL.md")
    with zipfile.ZipFile(output / "pete-eebot-photo-review.zip", "w") as archive:
        for name in entries:
            archive.writestr(zipfile.ZipInfo(name), (ROOT / "plugin" / name).read_bytes())
    if not project_id:
        return
    config = json.dumps({
        "project_id": project_id, "capabilities": ["mcp"], "d1": None, "r2": None,
    }).encode()
    source = (ROOT / "worker/index.js").read_bytes()
    skill = (output / "pete-eebot-photo-review.zip").read_bytes()
    worker = source.replace(b"__SKILL_ARCHIVE__", base64.b64encode(skill))
    assets = {
        ".openai/hosting.json": config,
        "dist/.openai/hosting.json": config,
        "dist/server/index.js": worker,
    }
    with tarfile.open(output / "pete-nutrition-site.tar", "w") as archive:
        for name, data in assets.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--project-id", help="Include a release tar for this private Site")
    args = parser.parse_args()
    build(args.out, args.project_id)
