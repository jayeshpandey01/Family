"""Generate synthetic consent-cleared portrait and video inputs for Week-1 PoC."""

from pathlib import Path
import subprocess
import numpy as np
from PIL import Image, ImageDraw

INPUTS_DIR = Path(__file__).parent / "inputs"


def create_synthetic_portrait(path: Path, size: int = 1024) -> None:
    """Create a 1024x1024 evenly lit synthetic portrait placeholder."""
    img = Image.new("RGB", (size, size), color=(215, 222, 232))
    draw = ImageDraw.Draw(img)

    cx, cy = size // 2, size // 2
    # Shoulders
    draw.ellipse([cx - 320, cy + 220, cx + 320, cy + 620], fill=(55, 75, 110))
    # Head oval
    draw.ellipse([cx - 190, cy - 260, cx + 190, cy + 230], fill=(225, 185, 160))
    # Eyes
    draw.ellipse([cx - 95, cy - 85, cx - 45, cy - 50], fill=(255, 255, 255))
    draw.ellipse([cx + 45, cy - 85, cx + 95, cy - 50], fill=(255, 255, 255))
    draw.ellipse([cx - 78, cy - 78, cx - 60, cy - 58], fill=(35, 35, 45))
    draw.ellipse([cx + 60, cy - 78, cx + 78, cy - 58], fill=(35, 35, 45))
    # Eyebrows
    draw.line([cx - 105, cy - 105, cx - 38, cy - 105], fill=(60, 45, 35), width=8)
    draw.line([cx + 38, cy - 105, cx + 105, cy - 105], fill=(60, 45, 35), width=8)
    # Nose
    draw.line([cx, cy - 45, cx - 12, cy + 40, cx + 12, cy + 40], fill=(185, 140, 115), width=6)
    # Neutral mouth
    draw.arc([cx - 60, cy + 75, cx + 60, cy + 125], start=10, end=170, fill=(165, 85, 85), width=7)

    img.save(path, format="PNG")


def create_synthetic_video(photo_path: Path, video_path: Path, duration_sec: int = 5) -> None:
    """Create a short synthetic MP4 with pan/zoom and synthetic 16 kHz audio via ffmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-loop",
        "1",
        "-i",
        str(photo_path),
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=220:duration={duration_sec}",
        "-vf",
        "scale=1024:1024,zoompan=z='min(zoom+0.001,1.15)':d=125:s=1024x1024",
        "-t",
        str(duration_sec),
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        str(video_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    INPUTS_DIR.mkdir(parents=True, exist_ok=True)
    photo_path = INPUTS_DIR / "test_photo.png"
    video_path = INPUTS_DIR / "test_video.mp4"

    if not photo_path.exists():
        create_synthetic_portrait(photo_path, size=1024)
        print(f"Generated {photo_path}")
    else:
        print(f"Using existing {photo_path}")

    if not video_path.exists():
        create_synthetic_video(photo_path, video_path, duration_sec=5)
        print(f"Generated {video_path}")
    else:
        print(f"Using existing {video_path}")


if __name__ == "__main__":
    main()
