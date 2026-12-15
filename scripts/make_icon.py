"""Generate a clean multi-size Windows .ico for AutoDL + Colab GPU Monitor."""
from pathlib import Path
from PIL import Image, ImageDraw


def build_icon(out_path: Path) -> None:
    size = 512
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark rounded-square badge
    pad = 24
    radius = 112
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(15, 23, 42, 255),
        outline=(56, 189, 248, 255),
        width=18,
    )

    # Subtle inner border glow
    draw.rounded_rectangle(
        [pad + 22, pad + 22, size - pad - 22, size - pad - 22],
        radius=radius - 20,
        outline=(30, 41, 59, 255),
        width=6,
    )

    # GPU chip pins (top, bottom, left, right)
    pin_color = (56, 189, 248, 255)
    pin_positions = (176, 224, 272, 320)
    for pos in pin_positions:
        draw.rounded_rectangle([pos - 8, 92, pos + 8, 146], radius=6, fill=pin_color)
        draw.rounded_rectangle([pos - 8, 366, pos + 8, 420], radius=6, fill=pin_color)
        draw.rounded_rectangle([92, pos - 8, 146, pos + 8], radius=6, fill=pin_color)
        draw.rounded_rectangle([366, pos - 8, 420, pos + 8], radius=6, fill=pin_color)

    # Central GPU die
    draw.rounded_rectangle(
        [140, 140, 372, 372],
        radius=42,
        fill=(30, 41, 59, 255),
        outline=(16, 185, 129, 255),
        width=16,
    )

    # Bright emerald pulse / lightning core inside the die
    bolt = [
        (274, 174),
        (206, 266),
        (256, 266),
        (238, 338),
        (308, 244),
        (258, 244),
    ]
    draw.polygon(bolt, fill=(52, 211, 153, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(out_path, format='ICO', sizes=sizes)


if __name__ == '__main__':
    root = Path(__file__).resolve().parent.parent
    target = root / 'assets' / 'app.ico'
    build_icon(target)
    print(f'Generated {target}')
