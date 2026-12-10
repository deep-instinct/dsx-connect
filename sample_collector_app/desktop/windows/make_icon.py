"""Render the Windows ICO from existing PNG artwork without shell quoting."""
from pathlib import Path
import sys

from PIL import Image


def make_icon(source: Path, destination: Path):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        image.convert('RGBA').save(destination, format='ICO',
                                   sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128)])


if __name__ == '__main__':
    make_icon(Path(sys.argv[1]), Path(sys.argv[2]))
