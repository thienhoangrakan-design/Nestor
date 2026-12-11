from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def create_nestor_icon(out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Academic navy rounded square badge
    draw.rounded_rectangle([12, 12, 244, 244], radius=48, fill=(30, 58, 95, 255), outline=(212, 175, 55, 255), width=8)
    # Inner subtle highlight frame
    draw.rounded_rectangle([24, 24, 232, 232], radius=38, outline=(71, 108, 155, 180), width=2)

    # Serif monogram "N"
    font = None
    for candidate in (
        r"C:\Windows\Fonts\georgia.ttf",
        r"C:\Windows\Fonts\timesbd.ttf",
        r"C:\Windows\Fonts\times.ttf",
    ):
        if Path(candidate).exists():
            try:
                font = ImageFont.truetype(candidate, 148)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), "N", font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (size - tw) / 2 - bbox[0]
    ty = (size - th) / 2 - bbox[1] - 14
    # Subtle drop shadow
    draw.text((tx + 3, ty + 4), "N", font=font, fill=(10, 22, 40, 180))
    draw.text((tx, ty), "N", font=font, fill=(255, 255, 255, 255))

    # Open book / gold scholar bar underneath
    draw.polygon([(74, 200), (126, 192), (126, 208), (74, 214)], fill=(212, 175, 55, 255))
    draw.polygon([(182, 200), (130, 192), (130, 208), (182, 214)], fill=(235, 200, 90, 255))

    img.save(
        str(out_path),
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated icon: {out_path}")


if __name__ == "__main__":
    create_nestor_icon(Path(__file__).resolve().parent.parent / "desktop" / "assets" / "nestor.ico")
