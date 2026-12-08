"""Carry (Raquel nos grupos, revisão 8): na descoberta de plugins o gateway registra em INFO o realpath do
plugin raquel-grupos, o sha da listagem dos arquivos (mesmo formato do manifesto e do `sha do plugin` do
verificador), o sha do manifesto `raquel_grupos_plugin.sha256` e o arquivo de origem de cada handler."""
import hashlib
import logging
import os

import hermes_yaml as yaml

import hermes_cli.plugins as plugins_mod
from hermes_cli.plugins import PluginManager

INIT = (
    "def _h(args, **kw):\n    return 'ok'\n\n"
    "def register(ctx):\n"
    "    for n in ('raquel_grupos_a', 'raquel_grupos_b'):\n"
    "        ctx.register_tool(name=n, toolset='raquel_grupos', handler=_h, schema={'name': n, 'description': n,\n"
    "            'parameters': {'type': 'object', 'properties': {}}})\n"
)


def _plugin(scripts):
    p = scripts / "raquel_grupos_plugin"
    p.mkdir(parents=True)
    (p / "plugin.yaml").write_text(yaml.safe_dump({"name": "raquel-grupos", "version": "1.0.0"}))
    (p / "__init__.py").write_text(INIT)
    listing = "".join(f"{hashlib.sha256((p / f).read_bytes()).hexdigest()}  {f}\n" for f in ("__init__.py", "plugin.yaml"))
    (scripts / "raquel_grupos_plugin.sha256").write_text(listing)
    return p, hashlib.sha256(listing.encode()).hexdigest()


def test_discovery_logs_raquel_grupos_provenance(tmp_path, monkeypatch, caplog):
    home = tmp_path / "home"
    (home / "plugins").mkdir(parents=True)
    plugin, sha = _plugin(tmp_path / "scripts")
    (home / "plugins/raquel_grupos").symlink_to(plugin)
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["raquel-grupos"]}}))
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "os-home"))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(plugins_mod, "get_bundled_plugins_dir", lambda: bundled)

    with caplog.at_level(logging.INFO, logger="hermes_cli.plugins"):
        PluginManager().discover_and_load()

    [line] = [r.getMessage() for r in caplog.records if "raquel_grupos procedência" in r.getMessage()]
    real = os.path.realpath(plugin)
    init = os.path.realpath(plugin / "__init__.py")
    assert line.startswith(f"raquel_grupos procedência: pid={os.getpid()} ")  # liga a linha ao PID servido
    assert f"realpath={real}" in line
    assert f"sha_plugin={sha}" in line and f"sha_manifesto={sha}" in line
    assert f"raquel_grupos_a={init}" in line and f"raquel_grupos_b={init}" in line


def test_discovery_writes_provenance_state_0600(tmp_path, monkeypatch, caplog):
    """Revisão 9: a mesma linha vai para <home>/state/raquel_grupos_procedencia.json (0600, não gira), por PID;
    entradas de PIDs mortos saem, as de outros PIDs vivos ficam."""
    import json
    import stat
    home = tmp_path / "home"
    (home / "plugins").mkdir(parents=True)
    plugin, _ = _plugin(tmp_path / "scripts")
    (home / "plugins/raquel_grupos").symlink_to(plugin)
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["raquel-grupos"]}}))
    (tmp_path / "bundled").mkdir()
    st = home / "state" / "raquel_grupos_procedencia.json"
    st.parent.mkdir()
    st.write_text(json.dumps({"999999": {"pid": 999999, "linha": "morto"}, "1": {"pid": 1, "linha": "vivo"}}))
    monkeypatch.setenv("HOME", str(tmp_path / "os-home"))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(plugins_mod, "get_bundled_plugins_dir", lambda: tmp_path / "bundled")

    with caplog.at_level(logging.INFO, logger="hermes_cli.plugins"):
        PluginManager().discover_and_load()

    [line] = [r.getMessage() for r in caplog.records if "raquel_grupos procedência: pid=" in r.getMessage()]
    assert stat.S_IMODE(st.stat().st_mode) == 0o600
    dados = json.loads(st.read_text())
    assert set(dados) == {str(os.getpid()), "1"}  # 999999 morto saiu; pid 1 (launchd) vivo ficou
    me = dados[str(os.getpid())]
    assert me["pid"] == os.getpid() and me["linha"] == line and isinstance(me["gravado_em"], int)
