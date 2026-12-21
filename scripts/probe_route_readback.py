#!/usr/bin/env python3
"""Source/config readback only; never imports Hermes or reads credential files."""
from __future__ import annotations
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

JOB = 'a990438df230'
FILES = {
    'cron/scheduler_delivery.py': ['_resolve_origin', '_delivery_lane_value', '_resolve_single_delivery_target', '_resolve_delivery_targets', '_resolve_target_transport', '_live_route_metadata'],
    'gateway/delivery.py': ['resolve_delivery_transport', '_deliver_to_platform'],
    'plugins/platforms/telegram/adapter.py': ['send', '_send_text_locked', '_send_chunks'],
    'plugins/platforms/telegram/telegram_network.py': ['handle_async_request'],
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def readback(installed, home):
    store = home/'cron/jobs.json'
    data = json.loads(store.read_text())
    jobs = data['jobs'] if isinstance(data, dict) else data
    matches = [j for j in jobs if j.get('id') == JOB]
    if len(matches) != 1:
        raise ValueError('job absent or not unique')
    job = matches[0]
    origin = job.get('origin') or {}
    normal = job.get('deliver', 'local')
    fail = job.get('failure_deliver')
    fail = fail if fail is not None and str(fail).strip() else normal
    # Only the observed origin case is certified here; do not export arbitrary selectors.
    supported = normal == fail == 'origin' and origin.get('platform') == 'telegram' and bool(origin.get('chat_id'))
    try:
        private = int(origin.get('chat_id')) > 0
    except (TypeError, ValueError):
        private = False
    evidence = []
    for file, functions in FILES.items():
        path = installed/file
        tree = ast.parse(path.read_text())
        nodes = tree.body
        if file.endswith('/adapter.py'):
            nodes = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'TelegramAdapter').body
        elif file.endswith('/telegram_network.py'):
            nodes = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'TelegramFallbackTransport').body
        elif file == 'gateway/delivery.py':
            nodes = [*nodes, *next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'DeliveryRouter').body]
        locations = {fn.name: fn.lineno for fn in nodes
                     if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name in functions}
        evidence.append({'file': file, 'sha256': digest(path), 'functions': locations})
    watchdog = home/'scripts/mail_realtime_watchdog.py'
    evidence.append({'file': 'scripts/mail_realtime_watchdog.py', 'sha256': digest(watchdog),
                     'functions': {n.name: n.lineno for n in ast.walk(ast.parse(watchdog.read_text()))
                                   if isinstance(n, ast.FunctionDef) and n.name == 'main'}})
    return {'observed_at': datetime.now(timezone.utc).isoformat(), 'job_id': JOB,
            'installed_head': subprocess.check_output(['git', '-C', str(installed), 'rev-parse', 'HEAD'], text=True).strip(),
            'jobs_config_sha256': digest(store), 'gateway_config_sha256': digest(home/'config.yaml'),
            'script_matches_watchdog': job.get('script') == 'mail_realtime_watchdog.py',
            'normal_selector_origin': normal == 'origin', 'failure_selector_origin': fail == 'origin',
            'same_configured_target': supported, 'logical_platform': 'telegram' if supported else 'unproved',
            'positive_private_chat_shape': private, 'thread_absent': origin.get('thread_id') is None,
            'origin_user_present': bool(origin.get('user_id')), 'origin_scope_present': bool(origin.get('scope_id')),
            'native_or_relay_loaded': 'unproved: no live process or gateway introspection',
            'human_recipient_identity': 'Leonard must attest privately; not inferred from numeric shape',
            'go': False, 'source_evidence': evidence}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installed', type=Path, required=True)
    parser.add_argument('--home', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(readback(args.installed, args.home), indent=2))
    except Exception:
        print(json.dumps({'go': False, 'error': 'readback incomplete; no private exception exported'}))
        raise SystemExit(2)
