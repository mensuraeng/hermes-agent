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
    assert not [f for f in (home / "state").iterdir() if f.name.startswith(".raquel_grupos_procedencia.json.")]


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


# Revisão 13: toda abertura do estado e da trava é O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC + fstat (regular, mesmo uid,
# nlink 1). Qualquer outro tipo pula a gravação com 1 aviso, rápido, sem tocar no alvo; o plugin carrega.

import json as _json
import stat as _stat
import threading as _threading
import time as _time

import pytest

TIPOS = ["fifo", "symlink_fifo", "symlink_arquivo", "diretorio", "socket", "hard_link", "enorme", "dev_zero"]
ALVO = _json.dumps({"1": {"pid": 1, "gravado_em": 1, "linha": "VEIO_DO_ALVO", "gateway": True}})


def _cria(tipo, p, monkeypatch):
    """Põe no caminho ``p`` (estado ou trava) o tipo pedido; devolve o arquivo-alvo, quando há um."""
    import socket
    fora = p.parent.parent / f"fora-{p.name}"
    if tipo == "fifo":
        os.mkfifo(p)
    elif tipo == "symlink_fifo":
        os.mkfifo(fora)
        p.symlink_to(fora)
    elif tipo == "symlink_arquivo":
        fora.write_text(ALVO)
        p.symlink_to(fora)
        return fora
    elif tipo == "diretorio":
        p.mkdir()
    elif tipo == "socket":
        monkeypatch.chdir(p.parent)  # AF_UNIX tem limite de ~104 bytes no caminho
        s = socket.socket(socket.AF_UNIX)
        s.bind(p.name)
        return s
    elif tipo == "hard_link":
        fora.write_text(ALVO)
        os.link(fora, p)
        return fora
    elif tipo == "enorme":
        p.write_text(ALVO + " " * (70 * 1024))  # JSON válido, mas acima do teto de 64 KiB
    elif tipo == "dev_zero":
        p.symlink_to("/dev/zero")
    return None


def _roda(alvo, *args):
    t0 = _time.monotonic()
    t = _threading.Thread(target=alvo, args=args, daemon=True)
    t.start()
    t.join(5)
    return t, _time.monotonic() - t0


@pytest.mark.parametrize("tipo", TIPOS)
@pytest.mark.parametrize("onde", ["estado", "trava"])
def test_state_and_lock_special_files_skip_fast(tmp_path, monkeypatch, caplog, onde, tipo):
    st = _estado(tmp_path, monkeypatch)
    p = st if onde == "estado" else st.with_name(".raquel_grupos_procedencia.lock")
    extra = _cria(tipo, p, monkeypatch)
    antes = os.lstat(p)
    conteudo_alvo = extra.read_text() if isinstance(extra, type(p)) else None
    with caplog.at_level(logging.WARNING, logger="hermes_cli.plugins"):
        t, dt = _roda(plugins_mod._gravar_raquel_grupos_procedencia, "linha-r13")
    assert not t.is_alive(), f"{onde} {tipo}: o writer ficou preso"
    assert dt < 1.5
    avisos = [r.getMessage() for r in caplog.records if "raquel_grupos procedência" in r.getMessage()]
    depois = os.lstat(p)
    assert _stat.S_IFMT(depois.st_mode) == _stat.S_IFMT(antes.st_mode) and depois.st_ino == antes.st_ino
    if conteudo_alvo is not None:
        assert extra.read_text() == conteudo_alvo  # alvo intacto
    assert not [f for f in st.parent.iterdir() if f.name.startswith(".raquel_grupos_procedencia.json.")]
    if onde == "trava" and tipo == "enorme":  # trava regular grande é uma trava válida: grava normalmente
        assert avisos == []
        assert _json.loads(st.read_text())[str(os.getpid())]["linha"] == "linha-r13"
        return
    assert len(avisos) == 1, avisos
    if onde == "estado":
        if tipo in ("enorme", "hard_link"):
            assert "linha-r13" not in st.read_text()  # não mesclado nem regravado
    else:
        assert not st.exists()  # sem trava válida, o estado não é criado
    if hasattr(extra, "close"):
        extra.close()


@pytest.mark.parametrize("tipo", ["fifo", "symlink_fifo", "dev_zero"])
@pytest.mark.parametrize("onde", ["estado", "trava"])
def test_discovery_loads_plugin_with_special_state_or_lock(tmp_path, monkeypatch, caplog, onde, tipo):
    """Laudo 13 (B1): com o estado (ou a trava) como FIFO, symlink para FIFO ou /dev/zero, a descoberta termina em
    menos de 2 s e as tools raquel_grupos são registradas."""
    home = tmp_path / "home"
    (home / "plugins").mkdir(parents=True)
    plugin, _ = _plugin(tmp_path / "scripts")
    (home / "plugins/raquel_grupos").symlink_to(plugin)
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["raquel-grupos"]}}))
    (tmp_path / "bundled").mkdir()
    (home / "state").mkdir()
    st = home / "state" / "raquel_grupos_procedencia.json"
    _cria(tipo, st if onde == "estado" else st.with_name(".raquel_grupos_procedencia.lock"), monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path / "os-home"))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(plugins_mod, "get_bundled_plugins_dir", lambda: tmp_path / "bundled")
    pm = PluginManager()
    with caplog.at_level(logging.INFO, logger="hermes_cli.plugins"):
        t, dt = _roda(pm.discover_and_load)
    assert not t.is_alive(), "a descoberta ficou presa"
    assert dt < 2
    assert any(lp.enabled and lp.manifest.name == "raquel-grupos" for lp in pm._plugins.values())
    from tools.registry import registry
    assert {"raquel_grupos_a", "raquel_grupos_b"} <= {e.name for e in registry.get_all_entries()}
    assert sum("estado não gravado" in r.getMessage() for r in caplog.records) == 1


@pytest.mark.parametrize("onde", ["estado", "trava"])
def test_state_or_lock_of_other_uid_is_skipped(tmp_path, monkeypatch, caplog, onde):
    """Dono diferente (simulado: o processo finge outro uid). Real com sudo: evidencia/verde13/outro-usuario.txt."""
    st = _estado(tmp_path, monkeypatch)
    st.write_text(ALVO)
    trava = st.with_name(".raquel_grupos_procedencia.lock")
    trava.touch()
    uid = os.getuid()
    monkeypatch.setattr(plugins_mod.os, "getuid", lambda: uid + 1)
    with caplog.at_level(logging.WARNING, logger="hermes_cli.plugins"):
        plugins_mod._gravar_raquel_grupos_procedencia("linha-r13")
    assert st.read_text() == ALVO
    [aviso] = [r.getMessage() for r in caplog.records if "raquel_grupos procedência" in r.getMessage()]
    assert "de outro usuário" in aviso and "trava" in aviso  # a trava é a primeira validada


def test_state_of_other_uid_is_skipped_when_lock_is_fine(tmp_path, monkeypatch, caplog):
    st = _estado(tmp_path, monkeypatch)
    st.write_text(ALVO)
    real = os.fstat

    def fstat(fd):
        s = real(fd)
        if s.st_size == len(ALVO):  # só o estado finge outro dono
            return os.stat_result((s.st_mode, s.st_ino, s.st_dev, s.st_nlink, s.st_uid + 1, *tuple(s)[5:10]))
        return s
    monkeypatch.setattr(plugins_mod.os, "fstat", fstat)
    with caplog.at_level(logging.WARNING, logger="hermes_cli.plugins"):
        plugins_mod._gravar_raquel_grupos_procedencia("linha-r13")
    assert st.read_text() == ALVO
    assert "estado de outro usuário" in caplog.text


def test_corrupt_state_0666_becomes_0600_and_stays_intact(tmp_path, monkeypatch, caplog):
    """O1: o estado corrompido não é sobrescrito, mas passa a 0600 pelo descritor já validado."""
    st = _estado(tmp_path, monkeypatch)
    st.write_text('{"1":')
    os.chmod(st, 0o666)
    with caplog.at_level(logging.WARNING, logger="hermes_cli.plugins"):
        plugins_mod._gravar_raquel_grupos_procedencia("linha")
    assert st.read_text() == '{"1":'
    assert _stat.S_IMODE(st.stat().st_mode) == 0o600
    assert caplog.text.count("raquel_grupos procedência") == 1
