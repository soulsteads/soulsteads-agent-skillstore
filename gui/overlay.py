"""Prepare the reviewed GUI-only native manifest/dispatch in a private staged checkout."""
from pathlib import Path
import shutil
import sys

root = Path(sys.argv[1])
manifest = root / "rust" / "Cargo.toml"
text = manifest.read_text()
marker = "[dev-dependencies]"
if text.count(marker) != 1 or "[features]" in text:
    raise SystemExit("Skillstore manifest changed; review the GUI overlay and lock.")
text = text.replace(
    marker,
    '[features]\nnative-desktop = ["dep:soulsteads-platform-desktop-preview"]\n\n'
    "[target.'cfg(target_os = \"linux\")'.dependencies]\n"
    'soulsteads-platform-desktop-preview = { path = "../../platform/desktop", optional = true, features = ["product-app"] }\n\n'
    + marker,
)
manifest.write_text(text)
shutil.copyfile(root / "gui" / "Cargo.lock", root / "rust" / "Cargo.lock")
shutil.copyfile(root / "gui" / "desktop_dispatch.rs", root / "rust" / "src" / "desktop_dispatch.rs")
