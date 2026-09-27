import json
import os
import subprocess
import sys

from database import Database
from briefing_checkpoints import CheckpointContext, Checkpoints


# The repo root, so the child processes import this checkout's modules. This
# was a path on one laptop, which no CI runner or other checkout has.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_checkpoint_survives_worker_termination(tmp_path):
    db_path = tmp_path / 'restart.db'
    Database(str(db_path))
    writer = r'''\
import sys, time
from briefing_checkpoints import Checkpoints
s = Checkpoints(sys.argv[1], enabled=True, lease_seconds=3600)
c = s.claim('family', '2026-09-11T15:00:00Z', 'daily', 1, 'worker')
s.save(c.build_id, c.lease_token, 'source:m1', 'digest-m1', 1, {'body': 'saved'})
print(c.build_id, flush=True)
time.sleep(30)
'''
    proc = subprocess.Popen([sys.executable, '-c', writer, str(db_path)],
                            cwd=ROOT, stdout=subprocess.PIPE, text=True)
    build_id = proc.stdout.readline().strip()
    proc.terminate()
    proc.wait(timeout=5)

    reader = r'''\
import json, sys
from briefing_checkpoints import Checkpoints
s = Checkpoints(sys.argv[1], enabled=True)
print(json.dumps(s.load(sys.argv[2], 'source:m1', 'digest-m1', 1)))
'''
    out = subprocess.check_output(
        [sys.executable, '-c', reader, str(db_path), build_id],
        cwd=ROOT, text=True)
    assert json.loads(out.strip()) == {'body': 'saved'}


def test_terminal_cleanup_removes_private_payloads(tmp_path):
    path = tmp_path / 'cleanup.db'
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=3600)
    claim = store.claim('family', '2026-09-11T16:00:00Z', 'daily', 1, 'worker')
    CheckpointContext(store, claim.build_id, claim.lease_token).save(
        'source:m1', {'v': 1}, {'body': 'private'})
    store.finish(claim.build_id, claim.lease_token, 'completed')
    assert store.cleanup_terminal(older_than_seconds=0) == 1
    assert store.load(claim.build_id, 'source:m1', 'x', 1) is None
