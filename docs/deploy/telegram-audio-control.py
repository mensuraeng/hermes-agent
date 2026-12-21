"""Edit only the dedicated control fixture. Never start a service or print YAML."""

import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import hermes_yaml

STAGES = {"ativar": (True, True), "sem-arquivos": (True, False), "sem-stt": (False, False)}
KEYS = ("enabled", "transcribe_audio_files")


def check(condition):
    if not condition:
        raise ValueError


def parse(raw):
    data = hermes_yaml.safe_load(raw)
    if data is None:
        data = {}
    check(isinstance(data, dict))
    stt = data.get("stt", {})
    check(isinstance(stt, dict))
    check(all(key not in stt or type(stt[key]) is bool for key in KEYS))
    return data


def render(original, stage):
    expected = parse(original)
    values = dict(zip(KEYS, STAGES[stage]))
    expected["stt"] = {**expected.get("stt", {}), **values}
    editor = hermes_yaml.roundtrip_yaml()
    data = editor.load(original) or {}
    data.setdefault("stt", {}).update(values)
    output = io.StringIO()
    editor.dump(data, output)
    raw = output.getvalue().encode()
    check(parse(raw) == expected)
    return raw


def save_new(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def main(stage, profile, home, backup):
    check(profile.strip() and profile != "default")
    path = Path(home).resolve(strict=True) / "config.yaml"
    check(path.is_file() and not path.is_symlink())
    current = path.read_bytes()
    parse(current)
    directory = Path(backup)
    snapshot = directory / "config.yaml"
    manifest = directory / "config.sha256"
    if stage == "ativar":
        directory.mkdir(mode=0o700)
        save_new(snapshot, current)
        save_new(manifest, hashlib.sha256(current).hexdigest().encode())
        save_new(directory / "profile", str(path).encode())
    check((directory / "profile").read_bytes() == str(path).encode())
    original = snapshot.read_bytes()
    check(hashlib.sha256(original).hexdigest().encode() == manifest.read_bytes())
    parse(original)
    if stage == "ativar":
        check(current == original)
    elif stage == "restaurar":
        check(current == original or any(current == render(original, name) for name in STAGES))
    else:
        previous = {"sem-arquivos": "ativar", "sem-stt": "sem-arquivos"}[stage]
        check(current == render(original, previous))
    target = original if stage == "restaurar" else render(original, stage)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        pending = Path(tmp) / "config.yaml"
        save_new(pending, target)
        check(pending.read_bytes() == target and path.read_bytes() == current)
        os.replace(pending, path)
    check(path.read_bytes() == target)
    stt = parse(target).get("stt", {})
    print(stage, "SHA256 OK", *(f"{key}={stt.get(key, 'ausente')}" for key in KEYS))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        # Parser diagnostics can quote the offending line, including profile secrets.
        sys.exit(f"ABORTAR: {type(exc).__name__}. Conferir perfil e cópia em privado.")
