import os
import runpy
import ssl
import shutil
import socket
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path

import pytest
import requests

from current_engine_memory_rehearsal import isolated_rehearsal


def task_paths():
    root = (Path(tempfile.gettempdir()).resolve() /
            f'dailynest-rehearsal-{uuid.uuid4().hex}')
    return root, root / 'run.db', root / 'artifacts'


def test_boundary_creates_restricted_output_and_restores_delivery_guard():
    root, db_path, output_dir = task_paths()
    try:
        with isolated_rehearsal(root, db_path, output_dir):
            assert output_dir.is_dir()
            assert output_dir.stat().st_mode & 0o777 == 0o700
            with pytest.raises(RuntimeError, match='delivery'):
                from delivery_guard import assert_delivery_allowed
                assert_delivery_allowed()
        from delivery_guard import assert_delivery_allowed
        assert_delivery_allowed()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_rejects_existing_or_non_task_database_and_output_paths(tmp_path):
    root, db_path, output_dir = task_paths()
    try:
        root.mkdir(mode=0o700)
        db_path.touch(mode=0o600)
        with pytest.raises(ValueError, match='fresh'):
            isolated_rehearsal(root, db_path, output_dir)
        with pytest.raises(ValueError, match='task-owned'):
            isolated_rehearsal(root, Path('/var/data/dailynest.db'), output_dir)
        with pytest.raises(ValueError, match='task-owned'):
            isolated_rehearsal(root, db_path, tmp_path / 'artifacts')
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_real_transport_entry_points_fail_closed_even_in_child_thread():
    root, db_path, output_dir = task_paths()
    errors = []
    try:
        with isolated_rehearsal(root, db_path, output_dir):
            def child():
                try:
                    # Simulate a newly-created thread that does not inherit
                    # the delivery ContextVar.
                    import delivery_guard
                    delivery_guard._delivery_forbidden.set(False)
                    socket.create_connection(('example.invalid', 443), timeout=0.01)
                except Exception as exc:  # boundary must be the observed failure
                    errors.append(str(exc))

            thread = threading.Thread(target=child)
            thread.start()
            thread.join()
            assert errors and 'blocked' in errors[0].lower()
            left, right = socket.socketpair()
            try:
                with pytest.raises(RuntimeError, match='blocked'):
                    left.send(b'preconnected')
            finally:
                left.close()
                right.close()
            left, right = socket.socketpair()
            try:
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).wrap_socket(
                    left, do_handshake_on_connect=False,
                    server_hostname='example.invalid')
                with pytest.raises(RuntimeError, match='blocked'):
                    tls.send(b'tls-preconnected')
            finally:
                tls.close()
                right.close()
            with pytest.raises(RuntimeError, match='blocked'):
                requests.post('https://example.invalid', timeout=0.01)
            with pytest.raises(RuntimeError, match='blocked'):
                subprocess.run(['echo', 'blocked'], check=True)
            import email_service
            with pytest.raises(RuntimeError, match='delivery'):
                email_service.send_email('test@example.invalid', 'subject', '<p>body</p>')
        assert not hasattr(thread, '_rehearsal_boundary')
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_sms_transport_and_artifact_writer_are_bounded_and_restore(monkeypatch):
    root, db_path, output_dir = task_paths()
    try:
        import current_engine_memory_rehearsal as safety
        blocked_calls = []
        def observed_block(*_args, **_kwargs):
            blocked_calls.append(True)
            raise RuntimeError('outbound network blocked by rehearsal boundary')
        monkeypatch.setattr(safety, '_blocked', observed_block)
        with isolated_rehearsal(root, db_path, output_dir) as boundary:
            monkeypatch.setenv('SMS_ENABLED', '1')
            monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'sid')
            monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'token')
            monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+12125551212')
            import sms_service
            monkeypatch.setattr(sms_service, '_in_quiet_hours', lambda *_args, **_kwargs: False)
            result = sms_service.send_sms('+12125551213', 'test', force=True)
            assert result['sent'] is False and result['skipped'] == 'send_error'
            assert blocked_calls
            artifact = boundary.write_artifact('result.json', b'{"ok":true}')
            assert artifact.stat().st_mode & 0o777 == 0o600
            with pytest.raises(ValueError, match='artifact'):
                boundary.write_artifact('../escape', b'nope')
        with pytest.raises(FileExistsError):
            boundary.write_artifact('result.json', b'no-overwrite')
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_nested_and_concurrent_boundary_are_rejected_and_setup_rolls_back(monkeypatch):
    root, db_path, output_dir = task_paths()
    try:
        with isolated_rehearsal(root, db_path, output_dir):
            with pytest.raises(RuntimeError, match='another rehearsal'):
                with isolated_rehearsal(*task_paths()):
                    pass
            errors = []
            thread = threading.Thread(target=lambda: _enter_boundary(errors))
            thread.start()
            thread.join()
            assert errors and 'another rehearsal' in errors[0]

        import current_engine_memory_rehearsal as safety
        original = requests.api.request
        calls = {'n': 0}
        original_install = safety._install_patch
        def fail_middle(stack, owner, name):
            calls['n'] += 1
            if calls['n'] == 3:
                raise RuntimeError('injected setup failure')
            original_install(stack, owner, name)
        monkeypatch.setattr(safety, '_install_patch', fail_middle)
        failed_root, failed_db, failed_output = task_paths()
        with pytest.raises(RuntimeError, match='injected'):
            with isolated_rehearsal(failed_root, failed_db, failed_output):
                pass
        assert requests.api.request is original
        from delivery_guard import assert_delivery_allowed
        assert_delivery_allowed()
        shutil.rmtree(failed_root, ignore_errors=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _enter_boundary(errors):
    root, db_path, output_dir = task_paths()
    try:
        with isolated_rehearsal(root, db_path, output_dir):
            pass
    except Exception as exc:
        errors.append(str(exc))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_local_database_remains_without_delivery_records():
    root, db_path, output_dir = task_paths()
    try:
        with isolated_rehearsal(root, db_path, output_dir):
            from database import Database
            db = Database(str(db_path))
            with db._connection() as conn:
                before = conn.execute('SELECT COUNT(*) FROM digest_history').fetchone()[0]
            assert before == 0
        assert db_path.stat().st_mode & 0o777 == 0o600
        assert list(output_dir.iterdir()) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_gmail_and_digest_sender_public_send_entries_hit_delivery_guard():
    root, db_path, output_dir = task_paths()
    try:
        with isolated_rehearsal(root, db_path, output_dir):
            from database import Database
            from digest_sender import DigestSender
            # tests/conftest supplies a mock Gmail module globally; load the
            # real source entry point under an isolated module namespace.
            RealGmailClient = runpy.run_path('gmail_client.py')['GmailClient']
            with pytest.raises(RuntimeError, match='delivery'):
                RealGmailClient.__new__(RealGmailClient).send_email(
                    'test@example.invalid', 'subject', '<p>body</p>')
            sender = DigestSender(
                None, 'https://dailynest.io', Database(str(db_path)),
                user_id='rehearsal-user')
            with pytest.raises(RuntimeError, match='delivery'):
                sender.generate_and_send(
                    ['test@example.invalid'], {}, email_count=0)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_exit_releases_lock_when_database_permission_cleanup_fails(monkeypatch):
    root, db_path, output_dir = task_paths()
    next_root, next_db, next_output = task_paths()
    try:
        import current_engine_memory_rehearsal as safety
        real_chmod = safety.os.chmod
        with pytest.raises(OSError, match='injected exit failure'):
            with isolated_rehearsal(root, db_path, output_dir):
                db_path.touch(mode=0o600)
                def fail_db_chmod(path, mode):
                    if Path(path) == db_path:
                        raise OSError('injected exit failure')
                    return real_chmod(path, mode)
                monkeypatch.setattr(safety.os, 'chmod', fail_db_chmod)
        monkeypatch.setattr(safety.os, 'chmod', real_chmod)
        with isolated_rehearsal(next_root, next_db, next_output):
            assert requests.api.request is safety._blocked
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(next_root, ignore_errors=True)


def test_source_loader_wrapper_rejects_live_loader_without_source_details():
    root, db_path, output_dir = task_paths()
    try:
        with isolated_rehearsal(root, db_path, output_dir) as boundary:
            def loader():
                return 'should not run'

            with pytest.raises(RuntimeError, match='source loader'):
                boundary.reject_source_loader(loader)()
    finally:
        shutil.rmtree(root, ignore_errors=True)
