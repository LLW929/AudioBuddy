"""生成 icon.ico（托盘/窗口/打包共用）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from audiobuddy.tray import make_image  # noqa: E402

root = Path(__file__).resolve().parent.parent
out = root / "icon.ico"
img = make_image(0)
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("written:", out)