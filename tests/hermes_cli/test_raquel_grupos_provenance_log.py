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


# Revisão 11: o estado é gravado por todo processo que carrega o plugin (no real, um subprocesso de cron, PID 7802,
# regravou o arquivo). Merge sob flock, arquivo corrompido não sobrescrito, teto com o gateway primeiro.

def _estado(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "state").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home / "state" / "raquel_grupos_procedencia.json"


def _segura_trava(st):
    """Outro processo pega a trava e fica parado (papel de um cron/CLI preso entre o flock e o close)."""
    import subprocess
    import sys
    p = subprocess.Popen([sys.executable, "-c",
        "import fcntl,os,sys,time\n"
        "fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600); fcntl.flock(fd,fcntl.LOCK_EX)\n"
        "print('ok',flush=True); time.sleep(60)",
        str(st.with_name(".raquel_grupos_procedencia.lock"))], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ok"
    return p


def test_state_lock_held_does_not_block_and_keeps_state(tmp_path, monkeypatch, caplog):
    """Revisão 12 (B1): com a trava presa por outro processo, o writer volta em ~1 s com uma linha de aviso e
    não toca no estado (antes esperava sem limite)."""
    import json
    import threading
    import time
    st = _estado(tmp_path, monkeypatch)
    antes = json.dumps({"1": {"pid": 1, "gravado_em": int(time.time()), "linha": "gw", "gateway": True}})
    st.write_text(antes)
    p = _segura_trava(st)
    try:
        with caplog.at_level(logging.WARNING, logger="hermes_cli.plugins"):
            t0 = time.monotonic()
            t = threading.Thread(target=plugins_mod._gravar_raquel_grupos_procedencia, args=("linha-cron",), daemon=True)
            t.start()
            t.join(3)
            dt = time.monotonic() - t0
        assert not t.is_alive(), "o writer ficou preso na trava"
        assert dt < 1.5
        assert st.read_text() == antes
        avisos = [r.getMessage() for r in caplog.records if "trava ocupada" in r.getMessage()]
        assert len(avisos) == 1
    finally:
        p.kill()
        p.wait()


def test_discovery_finishes_fast_with_lock_held(tmp_path, monkeypatch, caplog):
    """Revisão 12 (B1): a partida inteira (descoberta) termina rápido, carrega o plugin e registra a procedência no
    log mesmo com a trava presa; o estado não é corrompido."""
    import json
    import threading
    import time
    home = tmp_path / "home"
    (home / "plugins").mkdir(parents=True)
    plugin, _ = _plugin(tmp_path / "scripts")
    (home / "plugins/raquel_grupos").symlink_to(plugin)
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["raquel-grupos"]}}))
    (tmp_path / "bundled").mkdir()
    (home / "state").mkdir()
    st = home / "state" / "raquel_grupos_procedencia.json"
    antes = json.dumps({"1": {"pid": 1, "gravado_em": int(time.time()), "linha": "gw", "gateway": True}})
    st.write_text(antes)
    monkeypatch.setenv("HOME", str(tmp_path / "os-home"))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(plugins_mod, "get_bundled_plugins_dir", lambda: tmp_path / "bundled")
    p = _segura_trava(st)
    try:
        pm = PluginManager()
        with caplog.at_level(logging.INFO, logger="hermes_cli.plugins"):
            t0 = time.monotonic()
            t = threading.Thread(target=pm.discover_and_load, daemon=True)
            t.start()
            t.join(5)
            dt = time.monotonic() - t0
        assert not t.is_alive(), "a descoberta ficou presa na trava"
        assert dt < 3
        msgs = [r.getMessage() for r in caplog.records]
        assert any("raquel_grupos procedência: pid=" in m for m in msgs)
        assert sum("trava ocupada" in m for m in msgs) == 1
        assert st.read_text() == antes
        assert any(lp.enabled and lp.manifest.name == "raquel-grupos" for lp in pm._plugins.values())
    finally:
        p.kill()
        p.wait()


def test_state_write_failure_does_not_stop_plugin_load(tmp_path, monkeypatch, caplog):
    """Revisão 12: uma falha ao gravar o estado (aqui, os.replace) não impede o plugin de carregar."""
    home = tmp_path / "home"
    (home / "plugins").mkdir(parents=True)
    plugin, _ = _plugin(tmp_path / "scripts")
    (home / "plugins/raquel_grupos").symlink_to(plugin)
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["raquel-grupos"]}}))
    (tmp_path / "bundled").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "os-home"))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(plugins_mod, "get_bundled_plugins_dir", lambda: tmp_path / "bundled")

    def falha(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(plugins_mod.os, "replace", falha)
    pm = PluginManager()
    with caplog.at_level(logging.INFO, logger="hermes_cli.plugins"):
        pm.discover_and_load()
    assert any(lp.enabled and lp.manifest.name == "raquel-grupos" for lp in pm._plugins.values())
    assert any("estado não gravado (OSError)" in r.getMessage() for r in caplog.records)


def test_state_merge_keeps_gateway_entry_and_fixes_lock_mode(tmp_path, monkeypatch):
    """Um cron que grava depois do gateway mantém a entrada dele; trava pré-existente 0666 vira 0600."""
    import json
    import time
    st = _estado(tmp_path, monkeypatch)
    trava = st.with_name(".raquel_grupos_procedencia.lock")
    trava.touch()
    os.chmod(trava, 0o666)
    st.write_text(json.dumps({"1": {"pid": 1, "gravado_em": int(time.time()), "linha": "gw", "gateway": True}}))
    plugins_mod._gravar_raquel_grupos_procedencia("linha-cron")
    dados = json.loads(st.read_text())
    assert dados["1"]["linha"] == "gw"
    assert dados[str(os.getpid())]["linha"] == "linha-cron" and dados[str(os.getpid())]["gateway"] is False
    assert oct(trava.stat().st_mode & 0o777) == "0o600"


def test_state_corrupt_is_not_overwritten(tmp_path, monkeypatch, caplog):
    st = _estado(tmp_path, monkeypatch)
    for ruim in ('{"1": {"pid": 1,', "[1, 2]", ""):
        st.write_text(ruim)
        with caplog.at_level(logging.WARNING, logger="hermes_cli.plugins"):
            plugins_mod._gravar_raquel_grupos_procedencia("linha")
        assert st.read_text() == ruim
    assert "estado existente inválido, não sobrescrito" in caplog.text


def test_state_cap_keeps_gateway_then_newest(tmp_path, monkeypatch):
    import json
    st = _estado(tmp_path, monkeypatch)
    monkeypatch.setattr(plugins_mod.os, "kill", lambda pid, sig: None)  # todos "vivos"
    dados = {str(100000 + i): {"pid": 100000 + i, "gravado_em": 1000 + i, "linha": "x"} for i in range(40)}
    dados["99"] = {"pid": 99, "gravado_em": 1, "linha": "gw", "gateway": True}  # o mais antigo, mas é o gateway
    dados["98"] = 5  # entrada que não é objeto sai
    st.write_text(json.dumps(dados))
    plugins_mod._gravar_raquel_grupos_procedencia("eu")
    novo = json.loads(st.read_text())
    assert len(novo) == plugins_mod._RAQUEL_GRUPOS_PROCEDENCIA_MAX == 32
    assert "99" in novo and "98" not in novo and novo[str(os.getpid())]["linha"] == "eu"
    assert {str(100000 + i) for i in range(10, 40)} <= set(novo)  # as 30 mais novas


def test_state_gateway_flag_from_argv(tmp_path, monkeypatch):
    import json
    st = _estado(tmp_path, monkeypatch)
    monkeypatch.setattr(plugins_mod.sys, "argv", ["-c", "gateway", "run", "--external-supervisor"])
    plugins_mod._gravar_raquel_grupos_procedencia("gw")
    assert json.loads(st.read_text())[str(os.getpid())]["gateway"] is True
