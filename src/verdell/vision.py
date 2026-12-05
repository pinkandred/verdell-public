"""Seeing: how a Collective member actually looks at an image.

Creative judgement needs eyes. A member looks at an artifact, a file in its workspace, or a screenshot a connected
tool captured (a Godot game frame), in one of two honest ways:

1. **Natively.** The model voicing the member accepts images: the image is attached to the member's own context and
   the member sees it. Identity and judgement stay the member's.
2. **Through the vision route.** The member's model cannot take images, and Chris configured a ``vision`` route in
   Settings → Models: that model looks and describes, and the member is told plainly that the description is what
   the vision route saw, not what it saw itself.

Otherwise the member is told it cannot see the image. Nothing is substituted silently, and a default model that was
chosen to talk is never assumed to be able to look.
"""

from __future__ import annotations

import hashlib
import mimetypes
import shutil
import subprocess
from pathlib import Path

from .access import check_path, is_secret
from .artifacts.models import RelationKind

MAX_IMAGES = 4
#: A video is shown as this many frames spread across it.
VIDEO_FRAMES = 6
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".mkv"}


class LookService:
    def __init__(self, app) -> None:
        self.app = app

    # ── what to look at ──────────────────────────────────────────────────────
    def resolve(self, binding, refs: list[str]) -> list[tuple[Path, str]]:
        out: list[tuple[Path, str]] = []
        for raw in [str(r).strip() for r in refs if str(r or "").strip()][:MAX_IMAGES]:
            ref = raw[len("MEDIA:"):] if raw.startswith("MEDIA:") else raw
            artifact = None
            if not ("/" in ref or ref.startswith("~")):
                try:
                    artifact = self.app.work._find_artifact(_real(binding.project_id), ref)
                except LookupError:
                    if ref.startswith("art_") or not _looks_like_path(ref):
                        raise
            if artifact is not None:
                if _real(binding.project_id):
                    self.app.materials.check(binding, artifact.id)
                label = f"“{artifact.title}” ({self.app.work.version_label(artifact.id)}, id {artifact.id})"
                if artifact.media_type.startswith("video/"):
                    video = self._cached(self.app.ledger.bytes_of(artifact.id),
                                         mimetypes.guess_extension(artifact.media_type) or ".mp4")
                    out.extend(self._frames(video, label))
                else:
                    out.append((self._artifact_image(artifact), label))
            else:
                path = Path(ref).expanduser()
                if path.suffix.lower() in _VIDEO_SUFFIXES:
                    self._file_image(binding, ref)  # the access check
                    target = path if path.is_absolute() else Path(binding.workspace) / path
                    out.extend(self._frames(target.resolve(), path.name))
                else:
                    out.append((self._file_image(binding, ref), Path(ref).name))
        out = out[:MAX_IMAGES * VIDEO_FRAMES]
        if not out:
            raise ValueError("say what to look at: an artifact id or title, a file path, or a screenshot's MEDIA path")
        return out

    def _artifact_image(self, artifact) -> Path:
        media = artifact.media_type
        if media.startswith("image/") and media != "image/svg+xml":
            return self._cached(self.app.ledger.bytes_of(artifact.id), mimetypes.guess_extension(media) or ".png")
        if media == "image/svg+xml":
            return self._rasterize_svg(self.app.ledger.bytes_of(artifact.id))
        if media.startswith("video/"):
            for relation in self.app.ledger.relations(artifact.id):
                if relation["kind"] == RelationKind.COMPANION_OF.value and relation["to_artifact_id"] == artifact.id:
                    companion = self.app.ledger.get(relation["from_artifact_id"])
                    if companion.media_type.startswith("image/"):
                        return self._cached(self.app.ledger.bytes_of(companion.id), ".png")
            video = self._cached(self.app.ledger.bytes_of(artifact.id), mimetypes.guess_extension(media) or ".mp4")
            return self._frame(video)
        raise ValueError(f"“{artifact.title}” is {media}, not something to look at")

    def _file_image(self, binding, ref: str) -> Path:
        raw = Path(ref).expanduser()
        target = (raw if raw.is_absolute() else Path(binding.workspace) / raw).resolve()
        if is_secret(target):
            raise PermissionError("that path holds credentials")
        inside_cache = any(d.resolve() in target.parents for d in self.app.backend.media_cache_dirs())
        if not inside_cache:
            decision = check_path(str(target), workspace=Path(binding.workspace), roots=binding.roots, write=False,
                                  read_outside=binding.read_outside_workspace)
            if not decision.allowed:
                raise PermissionError(decision.reason)
        if not target.is_file():
            raise ValueError(f"no file at {ref}")
        suffix = target.suffix.lower()
        if suffix in _IMAGE_SUFFIXES:
            return target
        if suffix in _VIDEO_SUFFIXES:
            return self._frame(target)
        if suffix == ".svg":
            return self._rasterize_svg(target.read_bytes())
        raise ValueError(f"{target.name} is not an image")

    def _cached(self, data: bytes, suffix: str) -> Path:
        folder = self.app.data_dir / "look"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{hashlib.sha256(data).hexdigest()[:32]}{'.jpg' if suffix == '.jpe' else suffix}"
        if not path.exists():
            path.write_bytes(data)
        return path

    def _frames(self, video: Path, label: str, count: int = VIDEO_FRAMES) -> list[tuple[Path, str]]:
        """Frames spread across a clip, in order, so motion can be judged (not just a poster)."""
        duration = 0.0
        if shutil.which("ffprobe"):
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(video)], check=False, timeout=30, capture_output=True, text=True)
            try:
                duration = float(probe.stdout.strip() or 0)
            except ValueError:
                duration = 0.0
        if not shutil.which("ffmpeg") or duration <= 0:
            return [(self._frame(video), f"{label}, one frame")]
        frames = []
        for index in range(count):
            at = duration * (index + 0.5) / count
            out = video.with_suffix(f".f{index}of{count}.png")
            if not out.exists():
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{at:.3f}", "-i", str(video),
                                "-frames:v", "1", str(out)], check=False, timeout=60, capture_output=True)
            if out.exists():
                frames.append((out, f"{label}, frame {index + 1} of {count} at {at:.2f}s of {duration:.2f}s"))
        return frames or [(self._frame(video), f"{label}, one frame")]

    def _frame(self, video: Path) -> Path:
        if not shutil.which("ffmpeg"):
            raise ValueError("looking at a video needs its poster frame or ffmpeg, and neither is available")
        out = video.with_suffix(".frame.png")
        if not out.exists():
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "0.5", "-i", str(video), "-frames:v", "1",
                            str(out)], check=False, timeout=60, capture_output=True)
        if not out.exists():
            raise ValueError("could not take a frame from that video")
        return out

    def _rasterize_svg(self, data: bytes) -> Path:
        source = self._cached(data, ".svg")
        out = source.with_suffix(".png")
        if not out.exists():
            for tool in (["rsvg-convert", "-o", str(out), str(source)],
                         ["magick", str(source), str(out)]):
                if shutil.which(tool[0]):
                    subprocess.run(tool, check=False, timeout=60, capture_output=True)
                    if out.exists():
                        break
        if not out.exists():
            raise ValueError("this SVG cannot be turned into an image here; read it as text instead")
        return out

    # ── looking ──────────────────────────────────────────────────────────────
    def how(self, binding) -> str:
        """``native`` | ``route`` | ``none`` for this execution, without looking."""
        provider = binding.actual_provider or str(binding.route_snapshot.get("provider") or "")
        model = binding.actual_model or str(binding.route_snapshot.get("model") or "")
        if self.app.backend.native_vision(provider, model):
            return "native"
        try:
            return "route" if self.app.route_resolver.resolve_role(_real(binding.project_id), "vision") else "none"
        except Exception:
            return "none"

    def look(self, binding, *, refs: list[str], question: str = "") -> dict:
        images = self.resolve(binding, refs)
        question = (question or "").strip()
        labels = ", ".join(label for _, label in images)
        provider = binding.actual_provider or str(binding.route_snapshot.get("provider") or "")
        model = binding.actual_model or str(binding.route_snapshot.get("model") or "")
        if self.app.backend.native_vision(provider, model):
            parts = [{"type": "text", "text": f"You are looking at {labels}." + (f"\nWhat to look for: {question}"
                                                                                 if question else "")}]
            for path, label in images:
                parts.append({"type": "text", "text": label})
                parts.append({"type": "image_url", "image_url": {"url": self.app.backend.image_data_url(path)}})
            return {"_multimodal": True, "content": parts,
                    "text_summary": (f"The image(s) {labels} could not be shown to your model. You have NOT seen them; "
                                     "do not describe or judge them. Say that you could not see them.")}
        route = self.app.route_resolver.resolve_role(_real(binding.project_id), "vision")
        if route is None:
            return {"seen": False, "images": labels,
                    "note": "You cannot see images: the model voicing you does not accept them, and no vision route is "
                            "configured (Settings → Models → Vision). Do not guess what they look like; say you could "
                            "not look, and work from their titles and provenance only."}
        # The vision route's model sees the images itself (never an auxiliary describer the runtime might pick).
        self.app.backend.set_vision_models(self.app.product_settings.vision_models())
        prompt = ("Describe exactly what is visible in the image(s): subject, composition, shapes, colours, style, text, "
                  "defects and anything surprising. Be concrete and faithful; do not invent. "
                  + (f"Also answer: {question}" if question else ""))
        text, snapshot = self.app.runner.complete_once(
            scope_key=f"look-{binding.execution_id}", system_prompt="You look at images and report precisely what "
            "you see for a colleague who cannot see them.", message=prompt, project_id=_real(binding.project_id),
            role="vision", route=route, images=tuple(str(p) for p, _ in images), timeout=180)
        return {"seen": True, "through": "the vision route", "vision_model": snapshot.get("model", ""),
                "images": labels, "description": text,
                "note": "You did not see this yourself: this is what the vision route saw. Say so when your judgement "
                        "relies on it."}


def _looks_like_path(ref: str) -> bool:
    return "/" in ref or ref.startswith("~") or Path(ref).suffix.lower() in _IMAGE_SUFFIXES | _VIDEO_SUFFIXES | {".svg"}


def _real(project_id: str) -> str:
    return project_id if (project_id or "").startswith("prj_") else ""
