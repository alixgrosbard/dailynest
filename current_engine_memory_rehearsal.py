"""Fail-closed instrumentation for isolated current-engine rehearsals.

This module owns safety only for the inspected in-process synchronous path. It
is not a security sandbox and does not intercept arbitrary native, async, or
already-running external work. It does not load sources, call a provider, run
the writer, persist customer state, or grade output.
"""

from contextlib import ExitStack
from pathlib import Path
import http.client
import os
import socket
import ssl
import subprocess
import tempfile
import threading
import urllib.request

import requests
import delivery_guard

from delivery_guard import forbid_delivery


_PRIVATE_TMP = Path('/private/tmp')
_SYSTEM_TMP_BASES = frozenset({
    _PRIVATE_TMP.resolve(), Path('/tmp').resolve(),
    Path(tempfile.gettempdir()).resolve(),
})
_BOUNDARY_LOCK = threading.Lock()
_ACTIVE_BOUNDARY = None

_PATCH_POINTS = (
    (requests.api, 'request'),
    (requests.sessions.Session, 'request'),
    (urllib.request, 'urlopen'),
    (socket, 'create_connection'),
    (socket, 'getaddrinfo'),
    (socket, 'gethostbyname'),
    (socket.socket, 'connect'),
    (socket.socket, 'connect_ex'),
    (socket.socket, 'send'),
    (socket.socket, 'sendall'),
    (ssl.SSLSocket, 'send'),
    (ssl.SSLSocket, 'sendall'),
    (ssl.SSLSocket, 'write'),
    (http.client.HTTPConnection, 'request'),
    (http.client.HTTPSConnection, 'request'),
    (subprocess, 'Popen'),
    (subprocess, 'run'),
    (subprocess, 'call'),
    (subprocess, 'check_call'),
    (subprocess, 'check_output'),
    (os, 'system'),
    (os, 'popen'),
)


def _blocked(*_args, **_kwargs):
    boundary = _ACTIVE_BOUNDARY
    if boundary is not None:
        boundary._record_attempt()
    raise RuntimeError('outbound network blocked by rehearsal boundary')


def _install_patch(stack, owner, name):
    original = getattr(owner, name)
    stack.callback(setattr, owner, name, original)
    setattr(owner, name, _blocked)


def _install_delivery_guard_patch(stack, boundary):
    original = delivery_guard.assert_delivery_allowed
    stack.callback(setattr, delivery_guard, 'assert_delivery_allowed', original)

    def observed_delivery_guard(*args, **kwargs):
        boundary._record_attempt()
        return original(*args, **kwargs)

    delivery_guard.assert_delivery_allowed = observed_delivery_guard


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _validate_paths(task_root, db_path, output_dir):
    root = Path(task_root).expanduser().resolve(strict=False)
    db = Path(db_path).expanduser().resolve(strict=False)
    output = Path(output_dir).expanduser().resolve(strict=False)
    if (root.parent not in _SYSTEM_TMP_BASES or
            not root.name.startswith('dailynest-')):
        raise ValueError('task-owned local path required')
    if not _inside(db, root) or not _inside(output, root):
        raise ValueError('task-owned local path required')
    if (db == root or output == root or db.suffix != '.db'
            or db.parent != root or output.parent != root):
        raise ValueError('task-owned local path required')
    if root.exists() and any(root.iterdir()):
        raise ValueError('fresh task-owned paths required')
    if db.exists() or output.exists():
        raise ValueError('fresh task-owned paths required')
    return root, db, output


class _Boundary:
    def __init__(self, root: Path, db_path: Path, output_dir: Path):
        self.task_root = root
        self.db_path = db_path
        self.output_dir = output_dir
        self._stack = ExitStack()
        self._attempts = []
        self._previous_active = None

    @property
    def attempt_count(self):
        return len(self._attempts)

    @property
    def attempts(self):
        return tuple(self._attempts)

    def _record_attempt(self):
        self._attempts.append({'operation': 'blocked_outbound'})

    def reject_source_loader(self, _loader):
        """Return a callable that always rejects a live source loader."""
        def rejected(*_args, **_kwargs):
            self._record_attempt()
            raise RuntimeError('live source loader rejected by rehearsal boundary')
        return rejected

    def write_artifact(self, name, content):
        """Write one new 0600 artifact below the isolated output directory."""
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError('artifact name must stay within output directory')
        target = (self.output_dir / name).resolve(strict=False)
        if not _inside(target, self.output_dir):
            raise ValueError('artifact name must stay within output directory')
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(target, flags, 0o600)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(content if isinstance(content, bytes) else str(content).encode())
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.chmod(target, 0o600)
        return target

    def __enter__(self):
        global _ACTIVE_BOUNDARY
        if not _BOUNDARY_LOCK.acquire(blocking=False):
            raise RuntimeError('another rehearsal boundary is active')
        try:
            self.task_root.mkdir(mode=0o700)
            os.chmod(self.task_root, 0o700)
            self.output_dir.mkdir(mode=0o700)
            os.chmod(self.output_dir, 0o700)
            self._stack.enter_context(forbid_delivery())
            _install_delivery_guard_patch(self._stack, self)
            for owner, name in _PATCH_POINTS:
                _install_patch(self._stack, owner, name)
            self._previous_active = _ACTIVE_BOUNDARY
            _ACTIVE_BOUNDARY = self
            return self
        except BaseException:
            _ACTIVE_BOUNDARY = self._previous_active
            self._stack.close()
            _BOUNDARY_LOCK.release()
            raise

    def __exit__(self, exc_type, exc, tb):
        global _ACTIVE_BOUNDARY
        try:
            result = self._stack.__exit__(exc_type, exc, tb)
            if self.db_path.exists() and self.db_path.is_file():
                os.chmod(self.db_path, 0o600)
            return result
        finally:
            _ACTIVE_BOUNDARY = self._previous_active
            _BOUNDARY_LOCK.release()


def isolated_rehearsal(task_root, db_path, output_dir):
    """Create fresh local instrumentation for a no-send rehearsal.

    ``task_root`` must be a new directory directly under the resolved system
    temporary base (``/private/tmp`` or ``/tmp``) whose name starts with
    ``dailynest-``. The database file and output
    directory must be new descendants. Existing paths fail closed. This is
    not a security sandbox for arbitrary native, async, or external work.
    """
    root, db, output = _validate_paths(task_root, db_path, output_dir)
    return _Boundary(root, db, output)
