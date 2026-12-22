"""Operator-only isolated restart; identity values must be reviewed before invocation.

Never discovers an identity by argv substring. The gateway remains untouched.
"""
import argparse
import signal
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class BridgeIdentity:
    pid: int
    started: float
    parent_pid: int
    parent_started: float
    executable: str
    script: str
    port: int = 3000


def validate(identity: BridgeIdentity, process_factory=psutil.Process):
    child = process_factory(identity.pid)
    parent = process_factory(identity.parent_pid)
    if (child.create_time() != identity.started or parent.create_time() != identity.parent_started
            or child.ppid() != identity.parent_pid or child.exe() != identity.executable
            or identity.script not in child.cmdline()[1:]
            or not any(c.status == psutil.CONN_LISTEN and c.laddr.port == identity.port
                       for c in child.net_connections(kind="tcp"))):
        raise RuntimeError("bridge identity changed; restart refused")
    return child


def restart(identity: BridgeIdentity, process_factory=psutil.Process):
    validate(identity, process_factory)
    # Re-read every identity field immediately before signalling. psutil's
    # send_signal additionally checks PID reuse against its cached start time.
    child = validate(identity, process_factory)
    child.send_signal(signal.SIGTERM)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("pid", "parent-pid", "port"):
        parser.add_argument("--" + field, type=int, required=True)
    for field in ("started", "parent-started"):
        parser.add_argument("--" + field, type=float, required=True)
    for field in ("executable", "script"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--signal", action="store_true", help="send SIGTERM after two identity checks")
    options = vars(parser.parse_args())
    send = options.pop("signal")
    identity = BridgeIdentity(**options)
    if send:
        restart(identity)
    else:
        validate(identity)
    print("bridge: signal_sent" if send else "bridge: identity_verified")


if __name__ == "__main__":
    main()
