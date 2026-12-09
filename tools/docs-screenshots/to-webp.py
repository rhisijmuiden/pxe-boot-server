"""Convert the 2x PNG screenshots to WebP at 1920 px wide for the documentation site."""
import sys
from pathlib import Path

from PIL import Image

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
for lang in ("en", "nl"):
    (dst / lang).mkdir(parents=True, exist_ok=True)
    for f in sorted((src / lang).glob("*.png")):
        im = Image.open(f).convert("RGB")
        im = im.resize((im.width * 2 // 3, im.height * 2 // 3), Image.LANCZOS)
        im.save(dst / lang / (f.stem + ".webp"), "WEBP", quality=82, method=6)
        print(dst / lang / (f.stem + ".webp"))
