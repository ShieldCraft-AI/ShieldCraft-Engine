"""Make `scripts` a package so tests can import scripts.* modules during pytest runs.

This is a minimal shim to ensure test imports like `from scripts.run_spec_trials import ...`
work in test environments where implicit namespace packages are not sufficient.
"""

__all__ = []
