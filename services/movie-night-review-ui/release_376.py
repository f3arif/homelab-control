"""Guarded, single-service operation for issue 376.

From the private staging directory with src/ containing the qualified modules,
invoke with the service interpreter. Default is a read-only preflight.
Only run --apply or --rollback once authorized for this service restart.
"""
import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import stat
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
HOME = Path('/home/coolyo')
ROOT = HOME / 'afz-stremio-secondhost-20260918'
LIVE = ROOT / 'movie-night-review-service/src'
STATE = ROOT / 'state/movie-night-review'
STAGED = HERE / 'src'
BACKUP = HERE / 'before-376'
UNIT = 'afz-movie-night-review.service'
BEFORE = {
    'review_service.py': '80593570beaedbe2a01928391df133a1eaf317567be2193f14892f5dad3b1441',
    'adapters.py': '8666986bf764d500de5c604ba5565aaa5f2bd1bef8e4048a5bd01620811cc930',
    'storage_volume.py': '4f56dce65144858fc1edbf4e430d7dc8086970a8c6f1b3ab34ccfae00e9c9582',
}
AFTER = {
    'review_service.py': 'a8edbfb29e5a414bd3d66c673a1b655a27b4b05713bdfcedb97a12e9429f43bd',
    'adapters.py': 'ffe83c0b2e58770755e3ed3cc87c6ca64c56a037c800161e7823ebf34183b531',
    'storage_volume.py': '8facbdb4508ba9cc787af49986100652585d8ab5cb5e0a757d4a8ee18d300714',
}


def require(condition, note):
    if not condition:
        raise RuntimeError(note)


def check_files(folder, digests):
    require(folder.resolve() == folder and folder.is_dir(), 'Unexpected directory')
    for name, expected in digests.items():
        p = folder / name
        info = p.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and not (info.st_mode & 0o022), 'Check owner and permissions')
        require(hashlib.sha256(p.read_bytes()).hexdigest() == expected,
                'Source mismatch in ' + name)


def manager(*args):
    return subprocess.check_output(['systemctl', '--user', *args, UNIT],
                                   text=True, timeout=50).strip()


def check_idle():
    pid = int(manager('show', '-p', 'MainPID', '--value'))
    proc = Path('/proc') / str(pid)
    require(pid > 1 and (proc / 'cwd').resolve() == LIVE, 'Wrong unit or directory')
    sockets = set()
    for entry in (proc / 'fd').iterdir():
        try:
            item = os.readlink(entry)
        except FileNotFoundError:
            continue
        require(not item.startswith('/srv/afzmedia/'), 'Active media handle')
        if item.startswith('socket:['):
            sockets.add(item[8:-1])
    for table in ('tcp', 'tcp6', 'unix'):
        for line in (proc / 'net' / table).read_text().splitlines()[1:]:
            parts = line.split()
            if table == 'unix':
                # The event loop also owns unnamed, connected socket pairs.
                if len(parts) > 7 and parts[7] == str(STATE / 'run/review.sock'):
                    require(parts[6] not in sockets or parts[5] != '03',
                            'Active local review connection')
            else:
                require(parts[9] not in sockets or parts[3] != '01',
                        'Active network connection')
    db = STATE / 'preferences.sqlite3'
    with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as conn:
        for table, states in [('jobs', ('approved', 'downloading')),
                              ('movie_download_queue', ('queued', 'checking'))]:
            require(not conn.execute('SELECT 1 FROM ' + table +
                    ' WHERE state IN (?,?) LIMIT 1', states).fetchone(), 'Active work')
    conn.close()
    return pid


def entries():
    with sqlite3.connect((STATE / 'download-index.sqlite3').as_uri() + '?mode=ro',
                         uri=True) as conn:
        rows = dict(conn.execute('SELECT id,size FROM media WHERE visible=1'))
    conn.close()
    require(rows, 'No visible rows to verify')
    return rows


def local(method, path):
    conn = http.client.HTTPConnection('localhost', timeout=5)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.settimeout(5)
    try:
        conn.sock.connect(str(STATE / 'run/review.sock'))
        conn.request(method, '/movie-night/' + path,
                     headers={'X-AFZ-Review-Principal': 'billing-owner'})
        response = conn.getresponse()
        require(response.status == 200, 'Private response failed')
        if method == 'HEAD':
            return int(response.getheader('Content-Length'))
        return json.loads(response.read(1048576))
    finally:
        conn.close()


def restart_unit():
    manager('restart')
    for _ in range(70):
        if manager('is-active') == 'active':
            try:
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(1)
                    s.connect(str(STATE / 'run/review.sock'))
                    return
            except OSError:
                pass
        time.sleep(.2)
    raise RuntimeError('Service socket unavailable')


def install_file(src, dest, expected):
    check_files(src.parent, {src.name: expected})
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
        pending = Path(stream.name)
        stream.write(src.read_bytes())
        stream.flush()
        os.fsync(stream.fileno())
    try:
        require(hashlib.sha256(pending.read_bytes()).hexdigest() == expected,
                'Copy verification failed')
        os.replace(pending, dest)
    finally:
        pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--apply', action='store_true')
    options.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    require(os.getuid() != 0 and HERE.stat().st_uid == os.getuid()
            and not HERE.stat().st_mode & 0o077, 'Use a private staging directory')
    os.environ['XDG_RUNTIME_DIR'] = '/run/user/' + str(os.getuid())
    os.environ['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=' + os.environ['XDG_RUNTIME_DIR'] + '/bus'
    lock = os.open(HERE, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)
    finally:
        os.close(lock)


def run(args):
    old, new = (AFTER, BEFORE) if args.rollback else (BEFORE, AFTER)
    source, restore = (BACKUP, STAGED) if args.rollback else (STAGED, BACKUP)
    check_files(LIVE, old)
    check_files(source, new)
    check_files(STAGED, AFTER)
    original_pid = check_idle()
    rows = entries()
    if not args.rollback:
        import sys
        sys.path.insert(0, str(STAGED))
        import storage_volume
        v = storage_volume.MediaVolume()
        v.check_readable()
        require('ro' in storage_volume.mounted_filesystem(v.mount)['options'].split(','),
                'Reassess the changed storage state')
        require('Ran 448 tests' in (HERE / 'full.log').read_text()
                and (HERE / 'full.log').read_text().strip().endswith('OK'),
                'Missing release test evidence')
    print('Preflight passed, visible rows', len(rows))
    if not args.apply and not args.rollback:
        return
    if args.apply and not BACKUP.exists():
        BACKUP.mkdir(mode=0o700)
        for name in BEFORE:
            shutil.copy2(LIVE / name, BACKUP / name)
    check_files(restore, old)
    check_files(LIVE, old)
    require(check_idle() == original_pid, 'Unit changed')
    changed = []
    attempted = False
    try:
        for name in old:
            install_file(source / name, LIVE / name, new[name])
            changed.append(name)
        check_files(LIVE, new)
        require(check_idle() == original_pid, 'Unit changed before restart')
        attempted = True
        restart_unit()
        if args.apply:
            catalog = local('GET', 'catalog/movie/downloaded.json')['metas']
            require({m['id'] for m in catalog} == set(rows), 'Catalog mismatch')
            for key, size in rows.items():
                require(key.startswith('tt') and key[2:].isdigit(), 'Bad movie ID')
                require(local('HEAD', 'media/' + key) == size, 'Media size mismatch')
            v.check_readable()
            print('Catalog and all media headers passed')
        print('Rollback complete' if args.rollback else 'Activation complete')
    except BaseException:
        for name in reversed(changed):
            check_files(LIVE, {name: new[name]})
            install_file(restore / name, LIVE / name, old[name])
        check_files(LIVE, old)
        if attempted:
            restart_unit()
        print('Previous modules restored')
        raise


if __name__ == '__main__':
    main()
