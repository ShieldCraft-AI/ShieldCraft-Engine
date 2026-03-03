"""Make `tests` a package to support imports like `from tests.checklist_sufficiency...` in test modules.

This shim is intentionally minimal and only exists for test collection/import stability
in environments where implicit namespace packages may not behave consistently.
"""

__all__ = []
