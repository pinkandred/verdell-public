"""Trace the approved peach/plum artwork; requires Pillow and the potrace CLI.
No font substitution or geometric reconstruction. Coordinates refer to Logo.png.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import xml.etree.ElementTree as ET
from PIL import Image

root = Path(__file__).resolve().parents[3]
source = Image.open(root / 'Logo.png').convert('RGB')
out = root / 'ui/public/brand'
colors = {'light': ('#541f34', '#f69c70'), 'dark': ('#a3d3c1', '#d4df83')}
ns = '{http://www.w3.org/2000/svg}'

def trace(box, accent):
    crop = source.crop(box)
    mask = Image.new('1', crop.size, 1)
    mask.putdata([0 if (r > 180 and 80 < g < 195 and b < 155 if accent else r < 160 and g < 110 and b < 140) else 1
                  for r, g, b in crop.get_flattened_data()])
    with TemporaryDirectory() as temp:
        pbm = Path(temp) / 'mask.pbm'
        svg = Path(temp) / 'trace.svg'
        mask.save(pbm)
        subprocess.run(['potrace', str(pbm), '-s', '-o', str(svg), '--turdsize', '3', '--alphamax', '1', '--opttolerance', '0.2'], check=True)
        group = ET.parse(svg).getroot().find(f'{ns}g')
        return group.attrib['transform'], [p.attrib['d'] for p in group.findall(f'{ns}path')]

for name, box in [('logo', (794, 74, 1310, 451)), ('symbol', (896, 74, 1202, 355))]:
    layers = [trace(box, accent) for accent in (False, True)]
    for theme, palette in colors.items():
        parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box[2]-box[0]} {box[3]-box[1]}">',
                 '<!-- Traced from the approved peach/plum quadrant of Logo.png. Transparent counters; no embedded raster or fonts. -->']
        for (transform, paths), color in zip(layers, palette):
            parts.append(f'<g transform="{transform}" fill="{color}" stroke="none">')
            parts.extend(f'<path d="{path}"/>' for path in paths)
            parts.append('</g>')
        parts.append('</svg>')
        (out / f'verdell-{name}-{theme}.svg').write_text('\n'.join(parts) + '\n')

# Existing desktop launcher consumes this path.
(root / "ui/public/brand-icon.svg").write_bytes((out / "verdell-symbol-light.svg").read_bytes())
