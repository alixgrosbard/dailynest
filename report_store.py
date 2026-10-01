"""Where the reports Alix reads live, so they are not files on the web disk.

Reports here are the founder-only admin views: Digest 2.0 shadow copies, the
nightly four-policy gate, the prompt-cache and picture-reading benches, the
letter ledger shadow's run output, and the letter ledger journal's off-box
copy. They used to be files beside the database on the Render persistent
disk (docs/postgres/DISK_FILES_INVENTORY.md). A disk mounts to exactly one
instance, so while any file lives there the web service cannot deploy without
downtime or run a second instance.

Backend
  * Cloudflare R2, the same bucket the off-site database backup uses. The
    connection settings come from ``backup_service._r2_config``; the client
    is built here with short timeouts so a slow R2 cannot hold an admin
    request for minutes.
  * When the R2 env vars are not all set (dev, tests, or prod before they
    exist) each call falls back to a local folder the CALLER passes as
    ``fallback_dir``. Production passes the folder it uses today, so it keeps
    working exactly as it does now until R2 is configured.

Keys
  Every object lives under ONE prefix, ``reports/``, in the bucket. Backups
  live under ``dailynest/`` (``backup_service.KEY_PREFIX``). The two never
  overlap, so backup retention (``_apply_retention`` lists ``dailynest/`` and
  only deletes names shaped ``dailynest-YYYY-MM-DD.db.gz.enc``) can never see
  a report, and nothing in this module lists, reads, writes or deletes
  outside ``reports/``.

  Callers pass keys WITHOUT the prefix, shaped ``<namespace>/<rest>`` (for
  example ``oneshot_shadows/2026-09-30T070000_alix.html``). In the local
  fallback, ``fallback_dir`` is the folder that stands for ``<namespace>/``,
  so the file is ``fallback_dir/<rest>``.

Not encrypted
  Unlike the database backup these are NOT encrypted with the backup key.
  They are founder-only admin views, stored in plain form exactly as they
  were on the disk. Do not put anything here that the disk copy would not
  have held. The bucket's own access keys are the protection.

Failure behavior
  Nothing here raises. ``put`` returns None, ``get`` returns None, ``list``
  returns [] and ``delete`` returns False on any failure, and the failure is
  logged. A caller that raised on a failed disk write before must check the
  return value and raise itself.

Legacy read
  With R2 configured, ``get`` and ``list`` also consult ``fallback_dir`` when
  R2 does not have the object, so reports written to the disk before R2 was
  configured stay readable. Nothing is ever written to the disk once R2 is
  configured.
"""

import os
import posixpath
import uuid
from datetime import timezone

import backup_service

PREFIX = 'reports/'

_logged_backends = set()
_client_cache = {'key': None, 'client': None}


# -- backend selection -------------------------------------------------------

def configured() -> bool:
    """True when every R2 connection value is set. The backup encryption key
    is deliberately not required: reports are not encrypted."""
    try:
        cfg = backup_service._r2_config()
    except Exception:                                   # noqa: BLE001
        return False
    return all(cfg.get(k) for k in (
        'endpoint_url', 'bucket', 'access_key_id', 'secret_access_key'))


def _note_backend(name: str) -> None:
    if name in _logged_backends:
        return
    _logged_backends.add(name)
    if name == 'r2':
        bucket = (backup_service._r2_config().get('bucket') or '')
        print(f'[report-store] backend=r2 bucket={bucket} prefix={PREFIX}')
    else:
        print('[report-store] backend=local-fallback (R2 env vars not all '
              'set); reports use the caller\'s local folder')


# A report read happens inside an admin page request on the one web worker,
# so a slow R2 must not hold it for minutes (boto's defaults are 60s connect,
# 60s read, plus retries). The backup keeps its own patient client.
CONNECT_TIMEOUT_S = 5
READ_TIMEOUT_S = 20


def _s3_client():
    """An R2 client for reports: same bucket and keys as the backup, short
    timeouts, one retry."""
    import boto3
    from botocore.config import Config as _BotoConfig
    cfg = backup_service._r2_config()
    return boto3.client(
        's3',
        endpoint_url=cfg['endpoint_url'],
        aws_access_key_id=cfg['access_key_id'],
        aws_secret_access_key=cfg['secret_access_key'],
        config=_BotoConfig(signature_version='s3v4',
                           connect_timeout=CONNECT_TIMEOUT_S,
                           read_timeout=READ_TIMEOUT_S,
                           retries={'max_attempts': 2, 'mode': 'standard'}),
    )


def _client():
    cfg = backup_service._r2_config()
    ident = (_s3_client, tuple(sorted(cfg.items())))
    if _client_cache['key'] == ident and _client_cache['client'] is not None:
        return _client_cache['client']
    client = _s3_client()
    _client_cache['key'] = ident
    _client_cache['client'] = client
    return client


def _bucket() -> str:
    return backup_service._r2_config()['bucket']


# -- keys --------------------------------------------------------------------

def _clean_key(key, *, allow_prefix_only=False):
    """Return a normalized ``namespace/rest`` key, or None if it is unsafe."""
    if not isinstance(key, str) or not key:
        return None
    if '\\' in key or '\0' in key or key.startswith('/'):
        return None
    parts = key.split('/')
    if allow_prefix_only and parts[-1] == '':
        body = parts[:-1]
    else:
        body = parts
    if not body or any(p in ('', '.', '..') for p in body):
        return None
    if not allow_prefix_only and len(body) < 2:
        return None
    if allow_prefix_only and len(body) < 1:
        return None
    return key


def _local_path(key, fallback_dir):
    """The file for ``key`` under ``fallback_dir``, or None if it would
    escape it or there is no folder."""
    if not fallback_dir:
        return None
    _ns, _, rest = key.partition('/')
    if not rest:
        return None
    root = os.path.realpath(os.fspath(fallback_dir))
    path = os.path.realpath(os.path.join(root, *rest.split('/')))
    if not path.startswith(root + os.sep):
        return None
    return path


def _as_bytes(body):
    if body is None:
        return b''
    if isinstance(body, str):
        return body.encode('utf-8')
    return bytes(body)


# -- operations --------------------------------------------------------------

def put(key, body, content_type='application/octet-stream', *,
        fallback_dir=None):
    """Store ``body`` under ``key``. Returns where it landed (an ``r2://``
    URL or a local path), or None on any failure."""
    key = _clean_key(key)
    if key is None:
        print('[report-store] put refused: bad key')
        return None
    data = _as_bytes(body)
    if configured():
        _note_backend('r2')
        try:
            _client().put_object(Bucket=_bucket(), Key=PREFIX + key,
                                 Body=data, ContentType=content_type)
            return f'r2://{_bucket()}/{PREFIX}{key}'
        except Exception as e:                          # noqa: BLE001
            print(f'[report-store] put failed for {key}: '
                  f'{type(e).__name__}: {e}')
            return None
    _note_backend('local')
    path = _local_path(key, fallback_dir)
    if path is None:
        print(f'[report-store] put skipped for {key}: no local folder')
        return None
    tmp = f'{path}.{uuid.uuid4().hex[:8]}.tmp'
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, path)
        return path
    except OSError as e:
        print(f'[report-store] local put failed for {key}: {e}')
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return None


def _read_local(key, fallback_dir, max_bytes=None):
    path = _local_path(key, fallback_dir)
    if path is None or not os.path.isfile(path):
        return None
    try:
        with open(path, 'rb') as f:
            return f.read() if max_bytes is None else f.read(max_bytes)
    except OSError as e:
        print(f'[report-store] local get failed for {key}: {e}')
        return None


def get(key, *, fallback_dir=None, max_bytes=None):
    """The object's bytes, or None when it is missing or unreadable.
    ``max_bytes`` reads only the start (a ranged read on R2)."""
    key = _clean_key(key)
    if key is None:
        return None
    if configured():
        _note_backend('r2')
        try:
            kwargs = {'Bucket': _bucket(), 'Key': PREFIX + key}
            if max_bytes:
                kwargs['Range'] = f'bytes=0-{int(max_bytes) - 1}'
            resp = _client().get_object(**kwargs)
            return resp['Body'].read()
        except Exception as e:                          # noqa: BLE001
            if not _is_missing(e):
                print(f'[report-store] get failed for {key}: '
                      f'{type(e).__name__}: {e}')
        return _read_local(key, fallback_dir, max_bytes)
    _note_backend('local')
    return _read_local(key, fallback_dir, max_bytes)


def _is_missing(error) -> bool:
    code = ''
    try:
        code = str(error.response.get('Error', {}).get('Code', ''))
    except Exception:                                   # noqa: BLE001
        pass
    return code in ('NoSuchKey', '404', 'NotFound') or \
        type(error).__name__ == 'NoSuchKey'


def _list_local(prefix, fallback_dir, recursive):
    ns, _, sub = prefix.partition('/')
    root = os.path.realpath(os.fspath(fallback_dir)) if fallback_dir else ''
    if not root or not os.path.isdir(root):
        return []
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith('.')]
        rel_dir = os.path.relpath(dirpath, root)
        for name in filenames:
            if name.startswith('.') or name.endswith('.tmp'):
                continue
            rel = name if rel_dir == '.' else posixpath.join(
                *rel_dir.split(os.sep), name)
            if not rel.startswith(sub):
                continue
            if not recursive and '/' in rel[len(sub):]:
                continue
            try:
                st = os.stat(os.path.join(dirpath, name))
            except OSError:
                continue
            out.append({'key': f'{ns}/{rel}', 'bytes': st.st_size,
                        'mtime': int(st.st_mtime)})
    return out


def _list_r2(prefix, recursive):
    client = _client()
    kwargs = {'Bucket': _bucket(), 'Prefix': PREFIX + prefix}
    if not recursive:
        kwargs['Delimiter'] = '/'
    out = []
    token = None
    while True:
        if token:
            kwargs['ContinuationToken'] = token
        resp = client.list_objects_v2(**kwargs)
        for obj in resp.get('Contents', []) or []:
            k = obj['Key']
            if not k.startswith(PREFIX):
                continue
            stamp = obj.get('LastModified')
            mtime = 0
            if stamp is not None:
                try:
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    mtime = int(stamp.timestamp())
                except Exception:                       # noqa: BLE001
                    mtime = 0
            out.append({'key': k[len(PREFIX):],
                        'bytes': int(obj.get('Size') or 0), 'mtime': mtime})
        if resp.get('IsTruncated') and resp.get('NextContinuationToken'):
            token = resp['NextContinuationToken']
            continue
        return out


def list(prefix, limit=100, *, fallback_dir=None, recursive=True):  # noqa: A001
    """Objects whose key starts with ``prefix`` (``namespace/`` or deeper),
    newest first, as ``{key, bytes, mtime}``. ``recursive=False`` returns
    only direct children of the prefix. Returns [] on any failure."""
    prefix = _clean_key(prefix, allow_prefix_only=True)
    if prefix is None or '/' not in prefix:
        return []
    items = []
    if configured():
        _note_backend('r2')
        try:
            items = _list_r2(prefix, recursive)
        except Exception as e:                          # noqa: BLE001
            print(f'[report-store] list failed for {prefix}: '
                  f'{type(e).__name__}: {e}')
            items = []
        seen = {i['key'] for i in items}
        items += [i for i in _list_local(prefix, fallback_dir, recursive)
                  if i['key'] not in seen]
    else:
        _note_backend('local')
        items = _list_local(prefix, fallback_dir, recursive)
    items.sort(key=lambda i: (i['mtime'], i['key']), reverse=True)
    if limit is not None:
        items = items[:max(0, int(limit))]
    return items


def delete(key, *, fallback_dir=None) -> bool:
    """Remove one object. True when nothing is left under that key."""
    key = _clean_key(key)
    if key is None:
        return False
    ok = True
    if configured():
        _note_backend('r2')
        try:
            _client().delete_object(Bucket=_bucket(), Key=PREFIX + key)
        except Exception as e:                          # noqa: BLE001
            print(f'[report-store] delete failed for {key}: '
                  f'{type(e).__name__}: {e}')
            ok = False
    else:
        _note_backend('local')
    path = _local_path(key, fallback_dir)
    if path is not None and os.path.isfile(path):
        try:
            os.unlink(path)
        except OSError as e:
            print(f'[report-store] local delete failed for {key}: {e}')
            ok = False
    return ok
