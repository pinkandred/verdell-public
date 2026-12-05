"""Machine-local secrets. Never stored in SQLite, never returned on an API, never logged.

Default file: ``$VERDELL_SECRETS_FILE`` or ``~/.config/verdell/secrets.env``, mode 0600.
Existing process environment values win over the file.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


DEFAULT_PATH = Path.home() / ".config" / "verdell" / "secrets.env"


def secrets_path(environ=None) -> Path:
    env = environ if environ is not None else os.environ
    raw = env.get("VERDELL_SECRETS_FILE", "").strip()
    return Path(raw) if raw else DEFAULT_PATH


class SecretStore:
    def __init__(self, path: Path | None = None, environ=None) -> None:
        self._environ = environ if environ is not None else os.environ
        self.path = path or secrets_path(self._environ)

    def load_into(self, environ=None) -> list[str]:
        """Copy file values into *environ* without overwriting names already set. Returns names newly set."""
        env = environ if environ is not None else self._environ
        loaded = []
        for name, value in self._read().items():
            if name in env and str(env.get(name, "")).strip():
                continue
            env[name] = value
            loaded.append(name)
        return loaded

    def present(self, name: str) -> bool:
        if str(self._environ.get(name, "")).strip():
            return True
        return bool(self._read().get(name, "").strip())

    def put(self, name: str, value: str) -> None:
        name, value = name.strip(), value.strip()
        if not name:
            raise ValueError("credential name is required")
        if not value:
            raise ValueError("credential value is required")
        data = self._read()
        data[name] = value
        self._write(data)
        self._environ[name] = value

    def delete(self, name: str) -> None:
        name = name.strip()
        data = self._read()
        data.pop(name, None)
        self._write(data)
        self._environ.pop(name, None)

    def _read(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        out: dict[str, str] = {}
        for raw in self.path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip("'").strip('"')
            if key:
                out[key] = value
        return out

    def _write(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = "".join(f"{key}={data[key]}\n" for key in sorted(data))
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".secrets.")
        try:
            os.write(fd, body.encode())
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
            os.close(fd)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
