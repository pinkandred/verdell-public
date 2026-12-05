"""The reviewer opens zipped tables; a member's path inside the zip never chooses where a file lands."""

from __future__ import annotations

import zipfile

from verdell.grading import evidence


def test_zipped_tables_are_opened_for_the_reviewer_and_kept_inside_the_folder(tmp_path):
    archive = tmp_path / "bundle"
    long = "actor,verdict\n" + "".join(f"Rock_{n},{'fault' if n % 7 == 0 else 'contact'}\n" for n in range(30000))
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("small.csv", "actor,gap_cm\nFB_Rock_A,32.77\n")
        z.writestr("big.csv", long)
        z.writestr("../../escape.txt", "x")
        z.writestr("tool.exe", "x")
    folder = tmp_path / "pass"
    images, files = evidence.deliverable([("evidence.zip", "application/zip", archive)], folder)
    words = {label.split(" inside ")[0]: text for label, text in files}
    assert "FB_Rock_A,32.77" in words["small.csv"]
    assert "30000 rows" in words["big.csv"] and "fault x4286" in words["big.csv"]
    assert "tool.exe" in words["evidence.zip"]
    assert not (tmp_path / "escape.txt").exists() and all(p.parent == folder for p in folder.rglob("*") if p.is_file())
    assert any(p.name.endswith("big.csv") and p.read_text() == long for p in folder.iterdir())


def test_a_broken_zip_is_said_to_be_unverified(tmp_path):
    bad = tmp_path / "bad"
    bad.write_bytes(b"not a zip")
    _, files = evidence.deliverable([("e.zip", "application/zip", bad)], tmp_path / "p")
    assert "could not be opened" in files[0][1]
