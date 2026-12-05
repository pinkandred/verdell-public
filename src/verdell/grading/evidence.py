"""The deliverable as a grader can look at it: pictures attached, video as frames, text in full, the rest named."""

from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from ..crafts.animation import checks as clip

#: Longest edge of an attached picture: enough to read detail, small enough to attach several.
EDGE = 1568
SHEET_FRAMES = 16
#: Sheets per video: enough frames that a slide or a blade leaving the frame for a quarter second is on one of them.
SHEETS = 4
_TEXT_TYPES = ("text/", "application/json", "application/xml", "application/x-yaml")
_ZIP_TYPES = ("application/zip", "application/x-zip-compressed")
_TEXT_SUFFIXES = {".csv", ".tsv", ".txt", ".md", ".json", ".jsonl", ".xml", ".yaml", ".yml", ".log"}
_PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
#: Limits on opening an archive: how many members, how large unpacked, and how much of it goes into the prompt.
ZIP_MEMBERS, ZIP_BYTES, ZIP_PICTURES, ZIP_CHARS = 60, 100_000_000, 8, 200_000


def _run(*argv: str) -> str:
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=300).stdout


def _fit(source: Path, target: Path) -> Path:
    """A copy no larger than :data:`EDGE`; the original when ffmpeg cannot be used or nothing needs doing."""
    if source.stat().st_size < 3_000_000 or not shutil.which("ffmpeg"):
        return source
    _run("ffmpeg", "-v", "error", "-y", "-i", str(source), "-vf",
         f"scale='min({EDGE},iw)':'min({EDGE},ih)':force_original_aspect_ratio=decrease", "-q:v", "3", str(target))
    return target


def video_facts(path: Path) -> dict:
    out = json.loads(_run("ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=width,height,avg_frame_rate,nb_read_frames:format=duration", "-of", "json", str(path)))
    stream = out["streams"][0]
    return {"width": stream["width"], "height": stream["height"], "fps": stream["avg_frame_rate"],
            "frames": int(stream["nb_read_frames"]), "seconds": round(float(out["format"]["duration"]), 2)}


def contact_sheets(video: Path, folder: Path, stem: str) -> list[tuple[Path, str]]:
    """Evenly spaced frames of a video, 16 to a sheet, with the words for which frame numbers each sheet shows."""
    facts = video_facts(video)
    total = max(1, facts["frames"])
    count = min(SHEET_FRAMES * SHEETS, total)
    step = max(1, total // count)
    numbers = list(range(0, total, step))[:count]
    out = []
    for sheet, start in enumerate(range(0, len(numbers), SHEET_FRAMES), 1):
        shown = numbers[start:start + SHEET_FRAMES]
        columns = min(4, len(shown))
        rows = -(-len(shown) // columns)
        target = folder / f"{stem}-frames-{sheet}.jpg"
        _run("ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf",
             f"select='between(n\\,{shown[0]}\\,{shown[-1]})*not(mod(n-{shown[0]}\\,{step}))',"
             f"scale={EDGE // columns}:-2,tile={columns}x{rows}:padding=4", "-frames:v", "1", "-q:v", "3", str(target))
        out.append((target, f"frames {shown[0]} to {shown[-1]}, every {step}th of {total}, read left to right then "
                            f"down; {facts['width']}x{facts['height']}, {facts['fps']} fps, {facts['seconds']} s"))
    return out


def table_words(text: str, delimiter: str, limit: int) -> str:
    """A table in full when it fits; otherwise its row count, columns, what its columns hold and its first rows."""
    if len(text) <= limit:
        return text
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    head, body = rows[0], rows[1:]
    lines = [f"[{len(body)} rows; columns: {', '.join(head)}. Too long to show whole: the whole table is in the file.]"]
    for index, name in enumerate(head):
        counts: dict = {}
        for row in body:
            value = row[index] if index < len(row) else ""
            counts[value] = counts.get(value, 0) + 1
            if len(counts) > 12:
                break
        else:
            lines.append(f"{name}: " + ", ".join(f"{v or '(empty)'} x{n}" for v, n in counts.items()))
    return ("\n".join(lines) + "\nFirst rows:\n" + text)[:limit]


def opened(archive: Path, folder: Path, stem: str, title: str) -> tuple[list, list]:
    """A zip's members written flat into ``folder`` (where a validator can read them whole), as pictures and files.

    Member names never choose where anything is written, and what is not opened is named."""
    images, files, skipped = [], [], []
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = [m for m in bundle.infolist() if not m.is_dir()]
            share = max(2000, ZIP_CHARS // max(1, min(len(members), ZIP_MEMBERS)))
            total = 0
            for number, member in enumerate(members, 1):
                suffix = Path(member.filename).suffix.lower()
                total += member.file_size
                if number > ZIP_MEMBERS or total > ZIP_BYTES or suffix not in _TEXT_SUFFIXES | _PICTURE_SUFFIXES:
                    skipped.append(member.filename)
                    continue
                plain = re.sub(r"[^A-Za-z0-9_.-]+", "-", member.filename).strip("-.")[-80:]
                path = folder / f"{stem}-zip{number:02d}-{plain}"
                path.write_bytes(bundle.read(member))
                label = f"{member.filename} inside {title} (file {path.name})"
                if suffix in _PICTURE_SUFFIXES:
                    if len(images) < ZIP_PICTURES:
                        images.append((label, str(_fit(path, folder / f"{path.stem}-view.jpg"))))
                    else:
                        skipped.append(member.filename)
                    continue
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                if suffix in (".csv", ".tsv"):
                    text = table_words(text, "\t" if suffix == ".tsv" else ",", share)
                files.append((label, text[:share]))
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, csv.Error, subprocess.SubprocessError) as exc:
        files.append((title, f"[a zip that could not be opened: {type(exc).__name__}. Its contents are unverified.]"))
    if skipped:
        files.append((title, f"[not opened from this zip, so unverified: {', '.join(skipped[:40])}]"))
    return images, files


def deliverable(items: list[tuple[str, str, Path]], folder: Path) -> tuple[list, list]:
    """``(title, media type, path)`` turned into ``(label, path)`` pictures and ``(label, text)`` files.

    ``folder`` receives every file under a plain name, so a validator with read access there can open any of them."""
    folder.mkdir(parents=True, exist_ok=True)
    images, files = [], []
    for number, (title, media_type, source) in enumerate(items, 1):
        suffix = Path(title).suffix or mimetypes.guess_extension(media_type) or ".bin"
        name = f"{number:02d}-" + re.sub(r"[^A-Za-z0-9_.-]+", "-", Path(title).stem).strip("-")[:60] + suffix
        path = folder / name
        if Path(source).resolve() != path.resolve():
            shutil.copyfile(source, path)
        label = f"{title} (file {name})"
        if media_type in _ZIP_TYPES or suffix.lower() == ".zip":
            inner_images, inner_files = opened(path, folder, f"{number:02d}", title)
            images += inner_images
            files += inner_files
        elif media_type in ("image/png", "image/jpeg", "image/webp", "image/gif"):
            images.append((label, str(_fit(path, folder / f"{number:02d}-view.jpg"))))
        elif media_type.startswith("video/"):
            try:
                images += [(f"{label}: {words}", str(sheet))
                           for sheet, words in contact_sheets(path, folder, f"{number:02d}")]
                measured = clip.measurements(path)
                if measured:
                    files.append((label, measured))
                    (folder / f"{number:02d}-measured.txt").write_text(measured, encoding="utf-8")
                    images += [(f"{label}: {words}", str(sheet))
                               for sheet, words in clip.foot_closeups(path, folder, f"{number:02d}")]
            except (OSError, subprocess.SubprocessError, KeyError, ValueError, IndexError) as exc:
                files.append((label, f"[a video that could not be opened: {type(exc).__name__}]"))
        elif media_type.startswith(_TEXT_TYPES):
            files.append((label, path.read_text(encoding="utf-8", errors="replace")))
        else:
            files.append((label, f"[{media_type}, {path.stat().st_size} bytes: it cannot be shown here. Anything "
                                 "that depends on its contents is unverified.]"))
    return images, files
