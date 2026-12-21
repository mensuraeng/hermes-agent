#!/usr/bin/env python3
"""Create an isolated source-only f00d0df compatibility harness. Never installs.

Only git archive reads the installed checkout; no config, env file or runtime
module is copied/imported. The destination must not exist. Commands run only
inside that new directory. Review tests separately; this does not run them.
"""
from __future__ import annotations
import argparse
import ast
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

INSTALLED = 'f00d0df125db6873dd3fc11807d06f2e1e1cb2c2'


def signatures(root):
    selected = {
        'plugins/platforms/telegram/adapter.py': [('TelegramAdapter', 'send')],
        'plugins/platforms/telegram/telegram_network.py': [('TelegramFallbackTransport', '__init__'), ('TelegramFallbackTransport', 'handle_async_request')],
        'cron/scheduler_delivery.py': [(None, '_resolve_target_transport'), (None, '_live_route_metadata')],
        'gateway/delivery.py': [('DeliveryRouter', '_deliver_to_platform')],
    }
    result = {}
    for file, names in selected.items():
        tree = ast.parse((root/file).read_text())
        for parent, name in names:
            nodes = tree.body if parent is None else next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == parent).body
            fn = next(n for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
            result[f'{file}:{parent or ""}.{name}'] = ast.unparse(fn.args)
    return result


def prepare(installed, destination):
    source = Path(__file__).resolve().parents[1]
    installed, destination = installed.resolve(), destination.resolve()
    if destination.exists() or destination == installed or installed in destination.parents:
        raise ValueError('new isolated destination required')
    head = subprocess.check_output(['git', '-C', str(installed), 'rev-parse', 'HEAD'], text=True).strip()
    if head != INSTALLED:
        raise ValueError('installed head differs; compatibility must be reviewed again')
    # Exactly the tracked commit, independent of runtime/config and working-tree data.
    destination.mkdir(parents=True)
    with tempfile.TemporaryFile() as archive:
        subprocess.run(['git', '-C', str(installed), 'archive', '--format=tar', INSTALLED], stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as files:
            files.extractall(destination, filter='data')
    before = signatures(destination)
    subprocess.run(['git', 'apply', '--unidiff-zero', str(source/'scripts/compat/cron-alert-probe-f00d0df.patch')], cwd=destination, check=True)
    shutil.copytree(source/'cron/alert_probe', destination/'cron/alert_probe', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for file in ['tests/cron/test_probe_telegram_once.py', 'tests/cron/test_alert_probe.py', 'scripts/demo_cron_alert_probe.sh']:
        shutil.copy2(source/file, destination/file)
    p = destination/'plugins/platforms/telegram/adapter.py'
    text = p.read_text(); tree = ast.parse(text)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'TelegramAdapter')
    lines = text.splitlines(keepends=True)
    lines.insert(cls.body[0].lineno-1, '    from cron.alert_probe.delivery import CONTRACT as _probe_contract\n    cron_alert_probe_contracts = {"telegram": _probe_contract}\n')
    text = ''.join(lines)
    needle = '        """Send a message to a Telegram chat."""\n'
    if text.count(needle) != 1:
        raise ValueError('native entry changed')
    text = text.replace(needle, needle+'        if metadata and "cron_probe_id" in metadata:\n            from cron.alert_probe.telegram_once import send_probe\n            return await send_probe(self, chat_id, content, reply_to, metadata)\n', 1)
    p.write_text(text)
    p = destination/'plugins/platforms/telegram/telegram_network.py'; text = p.read_text()
    needle = '    _POOL_LIMITS = httpx.Limits(max_connections=8, max_keepalive_connections=4)'
    if text.count(needle) != 1:
        raise ValueError('network class changed')
    text = text.replace(needle, '    cron_alert_probe_network_contract = 1\n\n'+needle)
    needle = '    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:\n'
    if text.count(needle) != 1:
        raise ValueError('network entry changed')
    text = text.replace(needle, needle+'        from cron.alert_probe.telegram_once import active_attempt, strict_request\n        if active_attempt() is not None:\n            return await strict_request(self, request)\n', 1)
    p.write_text(text)
    # Test-only: installed conftest has a session process reaper. Never let this
    # harness inspect or signal running Hermes processes; other guards stay intact.
    p = destination/'tests/conftest.py'; text = p.read_text()
    needle = '    _reap_session_hermes_processes(config)\n'
    if text.count(needle) != 1:
        raise ValueError('test cleanup changed; inspect before running tests')
    p.write_text(text.replace(needle, '    # Isolated compatibility: no process inspection or signals.\n'))
    report = {'installed_head': head, 'installed_interfaces': before,
              'candidate_base_interfaces': signatures(source), 'harness_interfaces': signatures(destination),
              'runtime_interfaces_preserved': before == signatures(destination),
              'test_only_change': 'omit pytest_unconfigure process reaper; retain remaining guards',
              'production_execution': False}
    (destination/'probe-interface-diff.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps({'prepared': True, 'runtime_interfaces_preserved': report['runtime_interfaces_preserved']}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installed', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    prepare(args.installed, args.destination)
