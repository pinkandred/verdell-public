"""What a file is, decided from its bytes, and a name that is safe to use anywhere.

A declared MIME type (from a browser, a phone, an agent) is a hint, never the truth: the bytes decide, the name's
extension breaks ties between formats that share a container, and a disagreement is kept on the material so anyone
can see it. Nothing here opens, runs or renders a file.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath

#: What a material is for, in the project.
REFERENCE = "reference"        # something to look at or follow (an image, a moodboard, a competitor's page)
SOURCE = "source"              # material work is made from or must follow (a specification, a script, raw footage)
DELIVERABLE = "deliverable"    # something the project hands over
EVIDENCE = "evidence"          # what Show Me, proof or review brought back
GENERATED = "generated"        # what an agent or a tool made
WORKING = "working"            # temporary: a draft or scratch output nobody promoted
ASSET = "asset"                # a file imported into, or taken from, the project itself (a GLB in the Godot scene)
ROLES = (REFERENCE, SOURCE, DELIVERABLE, EVIDENCE, GENERATED, WORKING, ASSET)

#: Where a material stands. "accepted" comes from review (the ledger); the rest are the material's own.
CURRENT, SUPERSEDED, TEMPORARY, ACCEPTED, SET_ASIDE = "current", "superseded", "temporary", "accepted", "set_aside"
STATES = (CURRENT, SUPERSEDED, TEMPORARY, SET_ASIDE)

#: Families the UI and agents reason about (how to preview, how to look at it).
FAMILIES = ("image", "video", "audio", "document", "web", "archive", "model", "code", "data", "text", "binary")

_TEXT_TYPES = {
    ".md": "text/markdown", ".txt": "text/plain", ".csv": "text/csv", ".json": "application/json",
    ".html": "text/html", ".htm": "text/html", ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript",
    ".ts": "text/plain", ".tsx": "text/plain", ".jsx": "text/plain", ".py": "text/x-python", ".gd": "text/plain",
    ".tscn": "text/plain", ".tres": "text/plain", ".godot": "text/plain", ".gdshader": "text/plain",
    ".svg": "image/svg+xml", ".gltf": "model/gltf+json", ".obj": "model/obj", ".mtl": "text/plain",
    ".xml": "application/xml", ".yaml": "text/yaml", ".yml": "text/yaml", ".toml": "text/plain",
    ".sh": "text/plain", ".glsl": "text/plain", ".import": "text/plain", ".cfg": "text/plain",
}
_ZIP_KINDS = {".zip": "application/zip", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
              ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
              ".odt": "application/vnd.oasis.opendocument.text", ".epub": "application/epub+zip",
              ".pck": "application/zip"}
_FAMILY_OF_TYPE = (
    ("image/", "image"), ("video/", "video"), ("audio/", "audio"), ("model/", "model"),
    ("text/html", "web"), ("text/css", "web"), ("text/javascript", "web"),
    ("application/pdf", "document"), ("application/vnd.", "document"), ("application/epub", "document"),
    ("text/markdown", "document"), ("application/zip", "archive"), ("application/gzip", "archive"),
    ("application/x-tar", "archive"), ("application/x-7z", "archive"), ("application/json", "data"),
    ("text/csv", "data"), ("application/xml", "data"), ("text/x-python", "code"), ("text/", "text"),
)
_CODE_SUFFIXES = {".py", ".gd", ".ts", ".tsx", ".jsx", ".sh", ".glsl", ".gdshader", ".tscn", ".tres", ".godot"}


@dataclass(frozen=True, slots=True)
class Detected:
    media_type: str
    family: str
    #: Why the declared type was not used, when it disagreed with the bytes.
    mismatch: str = ""
    #: The bytes are a program (a native executable, or a script with an interpreter line). Stored, never run.
    executable: bool = False


def detect(data: bytes, name: str, declared: str = "") -> Detected:
    """The media type of these bytes. The declared type is used only when the bytes cannot tell."""
    suffix = PurePosixPath(name or "").suffix.lower()
    head = data[:64]
    sniffed = _sniff(data, head, suffix)
    executable = head.startswith((b"\x7fELF", b"MZ", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf")) \
        or head.startswith(b"#!")
    declared = (declared or "").split(";")[0].strip().lower()
    if sniffed is None:
        # Text, or a format with no signature: the name's extension, then what the sender said, then plain bytes.
        text = _is_text(data)
        media = _TEXT_TYPES.get(suffix) if text else None
        if media is None and text:
            media = declared if declared.startswith("text/") else "text/plain"
        if media is None:
            media = "application/octet-stream"
    else:
        media = sniffed
    if executable:
        media = "application/octet-stream" if not media.startswith("text/") else "text/plain"
    mismatch = ""
    if declared and declared not in ("application/octet-stream", media) and not _compatible(declared, media):
        mismatch = f"sent as {declared}, but the bytes are {media}"
    return Detected(media, family_of(media, name), mismatch, executable)


def family_of(media_type: str, name: str = "") -> str:
    suffix = PurePosixPath(name or "").suffix.lower()
    if suffix in _CODE_SUFFIXES:
        return "code"
    if media_type == "image/svg+xml":
        return "image"
    for prefix, family in _FAMILY_OF_TYPE:
        if media_type.startswith(prefix):
            return family
    return "binary"


def _sniff(data: bytes, head: bytes, suffix: str) -> str | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "video/x-msvideo"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"glTF"):
        return "model/gltf-binary"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand == b"qt  ":
            return "video/quicktime"
        if brand in (b"M4A ", b"M4B "):
            return "audio/mp4"
        if brand in (b"heic", b"heix", b"mif1", b"msf1"):
            return "image/heic"
        if brand in (b"avif", b"avis"):
            return "image/avif"
        return "video/mp4"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "audio/webm" if suffix == ".weba" else "video/webm"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"fLaC"):
        return "audio/flac"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return _ZIP_KINDS.get(suffix, "application/zip")
    if head.startswith(b"\x1f\x8b"):
        return "application/gzip"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "application/x-7z-compressed"
    if len(data) > 262 and data[257:262] == b"ustar":
        return "application/x-tar"
    if head.startswith(b"Kaydara FBX Binary"):
        return "model/fbx"
    if head.startswith(b"GDPC"):
        return "application/x-godot-pack"
    if head.startswith(b"RSRC") or head.startswith(b"RSCC"):
        return "application/x-godot-resource"
    text = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text.startswith(b"<svg") or (text.startswith(b"<?xml") and b"<svg" in data[:4096].lower()):
        return "image/svg+xml"
    if text.startswith((b"<!doctype html", b"<html")):
        return "text/html"
    if suffix == ".fbx" and text.startswith(b"; fbx"):
        return "model/fbx"
    return None


def _is_text(data: bytes) -> bool:
    sample = data[:8192]
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        return exc.start > len(sample) - 4  # a multi-byte character cut by the sample


def _compatible(declared: str, media: str) -> bool:
    same = {("image/jpg", "image/jpeg"), ("audio/mp3", "audio/mpeg"), ("audio/x-wav", "audio/wav"),
            ("application/x-zip-compressed", "application/zip"), ("video/x-matroska", "video/webm"),
            ("model/gltf+json", "application/json"), ("application/javascript", "text/javascript"),
            ("text/xml", "application/xml"), ("application/x-gzip", "application/gzip")}
    if (declared, media) in same or (media, declared) in same:
        return True
    # "text/plain" for a markdown or code file is only less specific, not wrong.
    return declared == "text/plain" and media.startswith("text/")


_UNSAFE = re.compile(r"[\x00-\x1f\x7f/\\:*?\"<>|]+")
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_name(name: str, *, fallback: str = "material", limit: int = 120) -> str:
    """A file name that cannot leave its folder, hide itself, or mean something special on any system: the last
    path part only, no control or separator characters, no leading dots, no reserved device names."""
    raw = unicodedata.normalize("NFC", str(name or ""))
    raw = raw.replace("\\", "/").split("/")[-1]
    cleaned = _UNSAFE.sub("_", raw).strip().strip(".").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned or cleaned in (".", ".."):
        cleaned = fallback
    stem, dot, ext = cleaned.rpartition(".")
    if not dot:
        stem, ext = cleaned, ""
    if stem.lower() in _RESERVED:
        stem = f"{stem}_"
    ext = ext[:16]
    stem = stem[: max(1, limit - len(ext) - 1)]
    return f"{stem}.{ext}" if ext else stem
