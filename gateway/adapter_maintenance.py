"""Optional adapter-owned lifecycle fence, shared by fatal recovery and watchers.

A literal True pauses recovery. A broken declared hook also pauses recovery;
unknown adapters retain their existing lifecycle. Shutdown is deliberately separate.
"""


def lifecycle_held(adapter):
    try:
        return getattr(adapter, "lifecycle_held", False) is True
    except Exception:
        return True
