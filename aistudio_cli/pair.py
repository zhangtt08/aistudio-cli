"""Keep pairing material out of source trees and installed packages."""

import os
import secrets
import shutil
from pathlib import Path
from . import jobs

ASSETS = (
    "manifest.json",
    "worker.js",
    "studio.js",
    "turn-layout.js",
    "audio-export.js",
)


def require_pair():
    key = jobs.ROOT / "extension" / "pair.js"
    if not key.is_file() or key.is_symlink():
        raise jobs.Fault(
            "setup_required", "Run aistudio setup and load the printed folder in Edge."
        )
    return key


def setup(rotate=False):
    src = Path(__file__).with_name("extension")
    dest = jobs.ROOT / "extension"
    if dest.resolve() == src.resolve() or dest.is_symlink():
        raise jobs.Fault(
            "unsafe_folder", "Choose a private data directory outside the package."
        )
    dest.mkdir(parents=True, exist_ok=True)

    def install(name, data):
        stage = dest / (name + "." + secrets.token_hex(8) + ".tmp")
        with stage.open("xb") as f:
            f.write(data)
        os.replace(stage, dest / name)

    for name in ASSETS:
        install(name, (src / name).read_bytes())
    key = dest / "pair.js"
    if rotate or not key.exists():
        install(
            "pair.js",
            ('const PAIR = "' + secrets.token_hex(32) + '";\n').encode("ascii"),
        )
    require_pair()
    jobs.OUT.mkdir(exist_ok=True, parents=True)
    return dict(
        extension=str(dest),
        outputs=str(jobs.OUT),
        ffmpeg=bool(shutil.which("ffmpeg")),
        ffprobe=bool(shutil.which("ffprobe")),
        next="Edge > edge://extensions/ > Developer mode > Load unpacked (or Reload). Keep this folder private. Run aistudio doctor.",
    )
