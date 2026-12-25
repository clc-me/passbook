#!/usr/bin/env python3
"""Convert every non-JPG photo in a folder (HEIC, PNG, WEBP, TIFF...) to JPG.

Setup:   python3 -m pip install pillow pillow-heif
Preview: python3 photos_to_jpg.py "/path/to/photos" --dry-run
Run:     python3 photos_to_jpg.py "/path/to/photos"

IMG_1234.HEIC becomes IMG_1234-complete-heic-to-jpg.jpg in the same folder.
The original is PERMANENTLY deleted (not sent to the trash), but only after its
JPG has been saved and checked. Use --keep to keep the originals.
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageOps
    from pillow_heif import register_heif_opener
except ImportError:
    sys.exit("Missing libraries. Run: python3 -m pip install pillow pillow-heif")

register_heif_opener()

# .jpg/.jpeg are checked too: phones sometimes put HEIC data in a .jpg file.
EXTENSIONS = {".heic", ".heif", ".hif", ".avif", ".png", ".webp", ".tif",
              ".tiff", ".bmp", ".gif", ".jp2", ".jpg", ".jpeg"}


def output_path(src, fmt):
    base = f"{src.stem}-complete-{fmt.lower()}-to-jpg"
    dst, n = src.with_name(base + ".jpg"), 2
    while dst.exists():
        dst, n = src.with_name(f"{base}-{n}.jpg"), n + 1
    return dst


def load(src):
    """Return (JPG-ready image, metadata, format), or None if already a JPG."""
    with Image.open(src) as im:
        if im.format in ("JPEG", "MPO"):
            return None
        fmt = "HEIC" if im.format == "HEIF" else im.format
        if getattr(im, "n_frames", 1) > 1:
            raise ValueError("has several images/frames; a JPG holds only one")
        if im.mode.startswith(("I", "F")):
            raise ValueError("high-bit-depth greyscale would lose too much detail")
        im.load()
        im = ImageOps.exif_transpose(im)  # bake in the rotation
        meta = {"exif": im.getexif().tobytes()}
        if im.info.get("icc_profile") and im.mode != "CMYK":
            meta["icc_profile"] = im.info["icc_profile"]
        gray = im.mode in ("1", "L", "LA")
        if im.has_transparency_data:  # JPG has no transparency: use white
            im = im.convert("RGBA")
            white = Image.new("RGBA", im.size, "white")
            im = Image.alpha_composite(white, im)
        return im.convert("L" if gray else "RGB"), meta, fmt


def convert(src, quality, keep, dry_run):
    """Convert one photo. Returns the new path, or None if already a JPG."""
    loaded = load(src)
    if loaded is None:
        return None
    im, meta, fmt = loaded
    dst = output_path(src, fmt)
    if dry_run:
        return dst

    stat = src.stat()
    fd, name = tempfile.mkstemp(suffix=".tmp", prefix=".jpg-", dir=src.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            im.save(f, "JPEG", quality=quality, subsampling=0, **meta)
            f.flush()
            os.fsync(f.fileno())
        with Image.open(tmp) as check:  # fully decode before trusting it
            check.load()
            if check.format != "JPEG" or check.size != im.size:
                raise ValueError("the saved JPG failed its check")
        os.chmod(tmp, stat.st_mode & 0o777)
        os.utime(tmp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        tmp.rename(dst)
    finally:
        tmp.unlink(missing_ok=True)
    if not keep:
        src.unlink()
    return dst


def main():
    p = argparse.ArgumentParser(description="Convert a folder of photos to JPG.")
    p.add_argument("folder", type=Path)
    p.add_argument("--keep", action="store_true", help="keep the originals")
    p.add_argument("--dry-run", action="store_true", help="show the plan, change nothing")
    p.add_argument("--recursive", action="store_true", help="include subfolders")
    p.add_argument("--quality", type=int, default=95, choices=range(1, 101),
                   metavar="1-100", help="JPG quality (default 95)")
    args = p.parse_args()
    if not args.folder.is_dir():
        p.error(f"not a folder: {args.folder}")

    files = args.folder.rglob("*") if args.recursive else args.folder.iterdir()
    photos = sorted(f for f in files if f.suffix.lower() in EXTENSIONS
                    and f.is_file() and not f.is_symlink()
                    and not f.name.startswith("."))
    done = already = failed = 0
    for src in photos:
        try:
            dst = convert(src, args.quality, args.keep, args.dry_run)
        except Exception as e:  # one bad photo must not stop the rest
            failed += 1
            print(f"SKIPPED  {src.name}: {e}", file=sys.stderr)
            continue
        if dst is None:
            already += 1
        else:
            done += 1
            print(f"{'WOULD DO' if args.dry_run else 'OK'}  {src.name} -> {dst.name}")
    print(f"\n{done} {'to convert' if args.dry_run else 'converted'}, "
          f"{already} already JPG, {failed} skipped (left untouched)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
