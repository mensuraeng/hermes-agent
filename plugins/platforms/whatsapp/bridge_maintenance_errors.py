"""Minimized maintenance diagnostic, shared without import cycles."""


class MaintenanceDenied(RuntimeError):
    def __init__(self):
        super().__init__("bridge_maintenance_denied")
