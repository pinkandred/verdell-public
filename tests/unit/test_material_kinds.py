"""What a file is, from its bytes; and names that cannot escape their folder."""

from __future__ import annotations

import pytest

from verdell.materials.kinds import detect, safe_name

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
GLB = b"glTF\x02\x00\x00\x00" + b"\x00" * 32
MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32
MOV = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 32
WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 32
PDF = b"%PDF-1.7\n" + b"x" * 32
ZIP = b"PK\x03\x04" + b"\x00" * 32


@pytest.mark.parametrize("data,name,media,family", [
    (PNG, "walk_anchor.png", "image/png", "image"),
    (b"\xff\xd8\xff\xe0" + b"\x00" * 20, "photo.jpeg", "image/jpeg", "image"),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "a.webp", "image/webp", "image"),
    (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "icon.svg", "image/svg+xml", "image"),
    (MP4, "clip.mp4", "video/mp4", "video"),
    (MOV, "IMG_0042.MOV", "video/quicktime", "video"),
    (WEBM, "capture.webm", "video/webm", "video"),
    (b"ID3\x04" + b"\x00" * 20, "theme.mp3", "audio/mpeg", "audio"),
    (b"RIFF\x00\x00\x00\x00WAVEfmt ", "step.wav", "audio/wav", "audio"),
    (b"<!DOCTYPE html><html><body>hi</body></html>", "prototype.html", "text/html", "web"),
    (b"body { color: red }", "site.css", "text/css", "web"),
    (PDF, "hud_spec.pdf", "application/pdf", "document"),
    (ZIP, "bundle.zip", "application/zip", "archive"),
    (ZIP, "notes.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document"),
    (GLB, "lantern.glb", "model/gltf-binary", "model"),
    (b'{"asset": {"version": "2.0"}}', "lantern.gltf", "model/gltf+json", "model"),
    (b"v 0 0 0\nf 1 1 1\n", "rock.obj", "model/obj", "model"),
    (b"Kaydara FBX Binary  \x00", "rig.fbx", "model/fbx", "model"),
    (b"extends CharacterBody2D\n", "player.gd", "text/plain", "code"),
    (b"[gd_scene format=3]\n", "main.tscn", "text/plain", "code"),
    (b"\x00\x01\x02\x03binary", "blob.bin", "application/octet-stream", "binary"),
])
def test_the_bytes_decide_what_a_file_is(data, name, media, family):
    found = detect(data, name)
    assert (found.media_type, found.family) == (media, family)


def test_a_declared_type_is_only_a_hint():
    found = detect(PNG, "not-really.html", "text/html")
    assert found.media_type == "image/png" and "sent as text/html" in found.mismatch
    assert detect(b"# notes\n", "notes.md", "text/plain").mismatch == ""  # less specific, not wrong


def test_programs_are_flagged_and_never_typed_as_runnable():
    elf = detect(b"\x7fELF\x02\x01\x01" + b"\x00" * 30, "tool", "application/x-executable")
    assert elf.executable and elf.media_type == "application/octet-stream"
    script = detect(b"#!/bin/sh\nrm -rf /\n", "install.sh")
    assert script.executable and script.media_type.startswith("text/")


@pytest.mark.parametrize("raw,safe", [
    ("../../etc/passwd", "passwd"),
    ("..\\..\\windows\\system.ini", "system.ini"),
    ("/abs/path/walk_anchor.png", "walk_anchor.png"),
    ("..", "material"),
    ("", "material"),
    (".hidden", "hidden"),
    ("con.txt", "con_.txt"),
    ("a\x00b\x1fc.png", "a_b_c.png"),
    ("what?*<>|.png", "what_.png"),
    ("  spaced   out  name.pdf ", "spaced out name.pdf"),
])
def test_names_are_safe_everywhere(raw, safe):
    assert safe_name(raw) == safe


def test_long_names_keep_their_extension():
    name = safe_name("x" * 400 + ".glb")
    assert name.endswith(".glb") and len(name) <= 120
