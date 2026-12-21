"""Structural route evidence never exports recipient, prompt, URL or secret."""
import json
from pathlib import Path
import pytest
from scripts import probe_route_readback as r


def test_readback_minimizes_and_does_not_import_runtime(tmp_path, monkeypatch):
    live, home = tmp_path/'installed', tmp_path/'home'
    home.mkdir(); (home/'cron').mkdir(); (home/'scripts').mkdir()
    (home/'config.yaml').write_text('token: synthetic-private-do-not-export\nurl: https://private.invalid\n')
    recipient = '12345678901'
    (home/'cron/jobs.json').write_text(json.dumps({'jobs': [{'id': r.JOB, 'script': 'mail_realtime_watchdog.py',
        'deliver': 'origin', 'failure_deliver': 'origin', 'prompt': 'private text',
        'origin': {'platform': 'telegram', 'chat_id': recipient, 'user_id': recipient}}]}))
    (home/'scripts/mail_realtime_watchdog.py').write_text('def main():\n    raise RuntimeError("never run")\n')
    for file, names in r.FILES.items():
        path = live/file; path.parent.mkdir(parents=True, exist_ok=True)
        methods = '\n'.join(f'def {name}():\n    raise RuntimeError("never run")' for name in names)
        if file.endswith('/adapter.py'):
            methods = 'class TelegramAdapter:\n' + '\n'.join('    '+line for line in methods.splitlines())
        elif file.endswith('/telegram_network.py'):
            methods = 'class TelegramFallbackTransport:\n' + '\n'.join('    '+line for line in methods.splitlines())
        elif file == 'gateway/delivery.py':
            methods = 'def resolve_delivery_transport(): pass\nclass DeliveryRouter:\n    def _deliver_to_platform(): pass\n'
        path.write_text(methods+'\n')
    monkeypatch.setattr(r.subprocess, 'check_output', lambda *a, **kw: 'f00d0df\n')
    before = {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    result = r.readback(live, home)
    assert result['same_configured_target'] and result['positive_private_chat_shape']
    assert not result['go']
    exported = json.dumps(result)
    for private in (recipient, 'private text', 'synthetic-private-do-not-export', 'https://private.invalid'):
        assert private not in exported
    assert before == {p: p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    jobs = json.loads((home/'cron/jobs.json').read_text()); jobs['jobs'][0]['failure_deliver'] = 'telegram:'+recipient
    (home/'cron/jobs.json').write_text(json.dumps(jobs))
    assert not r.readback(live, home)['same_configured_target']
    assert recipient not in json.dumps(r.readback(live, home))
