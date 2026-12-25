#!/usr/bin/env python3
"""Turn a folder of photos in any mix of formats into plain JPGs.

Setup:   python3 -m pip install pillow pillow-heif rawpy
Preview: python3 photos_to_jpg.py "/path/to/photos" --dry-run
Run:     python3 photos_to_jpg.py "/path/to/photos"

Files are identified by their contents, not their extension, so mislabelled
photos and photos with no extension work too.

IMG_1234.HEIC becomes IMG_1234-complete-heic-to-jpg.jpg in the same folder.
The original is PERMANENTLY deleted (not sent to the trash), but only after its
JPG has been saved and checked. Use --keep to keep the originals. Camera RAW
files and files holding several images are always kept, because a JPG cannot
hold everything in them.
"""
import argparse
import io
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

try:
    import rawpy
    from PIL import Image, ImageOps, UnidentifiedImageError
    from pillow_heif import register_heif_opener
except ImportError:
    sys.exit("Missing libraries. Run: python3 -m pip install pillow pillow-heif rawpy")

register_heif_opener()

# Only real photo formats: never touch PDFs, Photoshop files, icons and so on.
FORMATS = ["JPEG", "HEIF", "AVIF", "PNG", "WEBP", "TIFF", "BMP", "GIF",
           "JPEG2000"]
RAW = {".dng", ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".sr2", ".srf",
       ".raf", ".orf", ".rw2", ".pef", ".srw", ".raw", ".rwl", ".3fr", ".iiq",
       ".erf", ".kdc", ".dcr", ".mrw", ".x3f"}


class NotAPhoto(Exception):
    pass


def pick_exif(old):
    """Copy the date, camera and location out of a RAW file's metadata."""
    exif = Image.Exif()
    for tag in (0x010F, 0x0110, 0x0132):  # make, model, date
        if tag in old:
            exif[tag] = old[tag]
    for ifd in (0x8769, 0x8825):  # exposure details, GPS
        values = dict(old.get_ifd(ifd))
        values.pop(0x927C, None)  # maker note: can be too big for a JPG
        exif.get_ifd(ifd).update(values)
    return exif.tobytes() if len(exif) else b""


def raw_exif(src, raw):
    """Best effort: try the file itself, then the preview JPG inside it."""
    try:
        old = Image.Exif()
        with open(src, "rb") as f:
            old.load_from_fp(f)
            if data := pick_exif(old):
                return data
    except Exception:
        pass
    try:
        with Image.open(io.BytesIO(raw.extract_thumb().data)) as im:
            return pick_exif(im.getexif())
    except Exception:
        return b""


def load_raw(src):
    with rawpy.imread(str(src)) as raw:
        exif = raw_exif(src, raw)
        im = Image.fromarray(raw.postprocess(use_camera_wb=True))
    if not exif:
        print(f"NOTE {src.name}: could not carry over its date and camera info")
    return im, {"exif": exif}, src.suffix[1:].lower(), False


def load(src):
    """Return (image, metadata, format, whether the original may be deleted).

    The image is None if the file is already a JPG."""
    # Checked first: many RAW files also open as a tiny TIFF preview.
    if src.suffix.lower() in RAW:
        return load_raw(src)
    try:
        opened = Image.open(src, formats=FORMATS)
    except UnidentifiedImageError:
        raise NotAPhoto from None
    with opened as im:
        if im.format in ("JPEG", "MPO"):
            return None, {}, "jpg", False
        if im.format == "TIFF" and src.suffix.lower() not in (".tif", ".tiff"):
            raise ValueError("may be a camera RAW file with an unknown extension")
        fmt = "heic" if im.format == "HEIF" else im.format.lower()
        if im.mode.startswith(("I", "F")):
            raise ValueError("high-bit-depth greyscale would lose too much detail")
        single = getattr(im, "n_frames", 1) == 1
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
        return im.convert("L" if gray else "RGB"), meta, fmt, single


def output_path(src, base, data=None):
    """Pick a free name. Returns (path, True if this exact JPG is already there)."""
    n = 1
    while True:
        dst = src.with_name(f"{base}{'' if n == 1 else f'-{n}'}.jpg")
        if not dst.exists():
            return dst, False
        if data is not None and dst.read_bytes() == data:
            return dst, True
        n += 1


def save(src, dst, data, size):
    stat = src.stat()
    fd, name = tempfile.mkstemp(suffix=".tmp", prefix=".jpg-", dir=src.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with Image.open(tmp) as check:  # fully decode before trusting it
            check.load()
            if check.format != "JPEG" or check.size != size:
                raise ValueError("the saved JPG failed its check")
        os.chmod(tmp, stat.st_mode & 0o777)
        os.utime(tmp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        tmp.rename(dst)
    finally:
        tmp.unlink(missing_ok=True)


def convert(src, args):
    """Process one file. Returns (kind, message)."""
    im, meta, fmt, deletable = load(src)
    if im is None:
        if src.suffix.lower() in (".jpg", ".jpeg"):
            return "already", ""
        # A JPG under the wrong name: just rename, no quality lost.
        dst, _ = output_path(src, src.stem)
        if not args.dry_run:
            src.rename(dst)
        return "renamed", f"{src.name} -> {dst.name} (was a JPG all along)"

    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=args.quality, subsampling=0, **meta)
    data = buf.getvalue()
    dst, exists = output_path(src, f"{src.stem}-complete-{fmt}-to-jpg", data)
    delete = deletable and not args.keep
    if not args.dry_run:
        if not exists:
            save(src, dst, data, im.size)
        if delete:
            src.unlink()
    note = "" if delete else " (original kept)"
    if exists:
        return "already", f"{src.name}: {dst.name} already exists{note}"
    return "converted", f"{src.name} -> {dst.name}{note}"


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
    files = sorted(f for f in files if f.is_file() and not f.is_symlink()
                   and not f.name.startswith("."))
    counts, others = Counter(), Counter()
    for src in files:
        try:
            kind, message = convert(src, args)
        except NotAPhoto:
            others[src.suffix.lower() or "(no extension)"] += 1
            continue
        except Exception as e:  # one bad photo must not stop the rest
            kind, message = "skipped", f"SKIPPED {src.name}: {e}"
        counts[kind] += 1
        if message:
            print(message)

    print("\nPREVIEW ONLY, nothing changed:" if args.dry_run else "\nDone:")
    print(f"  {counts['converted']} converted, {counts['renamed']} renamed, "
          f"{counts['already']} already JPG, {counts['skipped']} skipped")
    if others:
        print("  Left alone (damaged, or not a photo): "
              + ", ".join(f"{n} {ext}" for ext, n in others.most_common()))
    return 1 if counts["skipped"] else 0


if __name__ == "__main__":
    sys.exit(main())
