"""Thread-local delivery prohibition for no-send execution paths."""

from contextlib import contextmanager
from contextvars import ContextVar


_delivery_forbidden = ContextVar("delivery_forbidden", default=False)


def assert_delivery_allowed():
    if _delivery_forbidden.get():
        raise RuntimeError("delivery call reached from no-send execution path")


@contextmanager
def forbid_delivery():
    token = _delivery_forbidden.set(True)
    try:
        yield
    finally:
        _delivery_forbidden.reset(token)
