#!/usr/bin/env python3
"""Manual NAS Git source backup and encrypted runtime snapshots. Standard library + GPG."""
import argparse
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DATA_REMOTE = os.environ.get('BACKUP_DATA_REMOTE', 'git@backup.example.com:autotgtoward-data.git')
NAS_KEY = os.environ.get('BACKUP_REMOTE_KEY', '/srv/backup/keys/autotgtoward.passphrase')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def digest(path):
    result = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def decrypt_digest(ciphertext, key, homedir):
    process = subprocess.Popen(['gpg', '--homedir', str(homedir), '--batch',
        '--pinentry-mode', 'loopback', '--passphrase-file', str(key),
        '--decrypt', str(ciphertext)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    result = hashlib.sha256()
    for block in iter(lambda: process.stdout.read(1024 * 1024), b''):
        result.update(block)
    errors = process.stderr.read()
    if process.wait():
        raise RuntimeError('GPG integrity/decryption verification failed')
    return result.hexdigest()


def ensure_key():
    directory = Path(os.environ.get('BACKUP_KEY_DIR', os.path.join(os.path.expanduser('~'), 'autotgtoward-backup-keys')))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = directory / 'passphrase'
    if not key.exists():
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as stream:
            stream.write(secrets.token_urlsafe(48) + '\n')
    os.chmod(key, 0o600)
    remote_exists = subprocess.run(['ssh', 'nas', 'test -f ' + NAS_KEY]).returncode == 0
    if remote_exists:
        remote_hash = output('ssh', 'nas', 'sha256sum ' + NAS_KEY).split()[0]
        if remote_hash != digest(key):
            raise RuntimeError('Backup key differs from the existing NAS key; refusing overwrite')
    else:
        with key.open('rb') as stream:
            remote_host = os.environ.get('BACKUP_SSH_HOST', 'backup-host')
            remote_dir = str(Path(NAS_KEY).parent)
            run('ssh', remote_host, f'umask 077; mkdir -p {remote_dir}; chmod 700 {remote_dir}; cat > {NAS_KEY}', stdin=stream)
    return key


def legacy_files(project):
    files = set()
    for folder in ('rollback_backups', 'backups'):
        directory = project / folder
        if directory.exists():
            files.update(path for path in directory.rglob('*') if path.is_file() and '__pycache__' not in path.parts)
    for folder in ('db', 'config'):
        directory = project / folder
        if directory.exists():
            files.update(path for path in directory.iterdir()
                         if path.is_file() and ('.bak' in path.name or '.before-' in path.name))
    return sorted(files)


def encrypt(source, original, destination, repo, key, homedir):
    destination.parent.mkdir(parents=True, exist_ok=True)
    run('gpg', '--homedir', str(homedir), '--batch', '--yes', '--no-symkey-cache',
        '--pinentry-mode', 'loopback', '--passphrase-file', str(key),
        '--symmetric', '--cipher-algo', 'AES256', '--compress-algo', 'ZIP',
        '--output', str(destination), str(source), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    plain_hash = digest(source)
    if decrypt_digest(destination, key, homedir) != plain_hash:
        raise RuntimeError('Encrypted snapshot hash mismatch')
    return dict(original=original, cipher=str(destination.relative_to(repo)),
                sha256=plain_hash, cipher_sha256=digest(destination), bytes=source.stat().st_size)


def verify(repo, key, homedir):
    count = 0
    for manifest in repo.glob('*-manifest.json'):
        for item in json.loads(manifest.read_text())['files']:
            cipher = repo / item['cipher']
            if digest(cipher) != item['cipher_sha256'] or decrypt_digest(cipher, key, homedir) != item['sha256']:
                raise RuntimeError('Backup verification failed: ' + item['original'])
            count += 1
    return count


def snapshot_sqlite(source, destination):
    connection = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=30)
    backup = sqlite3.connect(destination)
    try:
        connection.backup(backup)
        if backup.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise RuntimeError('SQLite snapshot integrity check failed')
    finally:
        backup.close()
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--import-legacy', action='store_true')
    parser.add_argument('--cleanup-legacy', action='store_true')
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    project = args.project.resolve()
    key = ensure_key()
    with tempfile.TemporaryDirectory(prefix='autotgtoward-git-backup-') as tmp:
        work = Path(tmp)
        homedir = work / 'gpg'; homedir.mkdir(mode=0o700)
        repo = work / 'data'
        run('git', 'clone', '--quiet', DATA_REMOTE, str(repo))
        run('git', '-C', str(repo), 'config', 'user.name', output('git', 'config', 'user.name', cwd=project))
        run('git', '-C', str(repo), 'config', 'user.email', output('git', 'config', 'user.email', cwd=project))
        if args.verify_only:
            print('Verified encrypted files:', verify(repo, key, homedir));return
        if output('git', 'status', '--porcelain', cwd=project):
            raise RuntimeError('Source has uncommitted changes. Review, commit, then run backup again.')
        timestamp = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S')
        if args.import_legacy:
            files = []
            for source in legacy_files(project):
                relative = str(source.relative_to(project))
                files.append(encrypt(source, relative, repo / 'legacy' / (relative + '.gpg'), repo, key, homedir))
            (repo / 'legacy-manifest.json').write_text(json.dumps(dict(created_at=timestamp, files=files), ensure_ascii=False, indent=2))
        files = []
        state = [project / '.env', project / 'db' / 'forward.db']
        state += list((project / 'sessions').glob('*.session'))
        state += [path for path in (project / 'config').rglob('*') if path.is_file() and '.bak' not in path.name]
        state += [path for path in (project / 'ufb' / 'config').rglob('*') if path.is_file()]
        for index, source in enumerate(state):
            if not source.is_file():continue
            relative = str(source.relative_to(project))
            staged = work / ('snapshot-' + str(index))
            if source.suffix in ('.db', '.session'):
                snapshot_sqlite(source, staged)
            else:shutil.copyfile(source, staged)
            files.append(encrypt(staged, relative, repo / 'current' / (relative + '.gpg'), repo, key, homedir))
        (repo / 'current-manifest.json').write_text(json.dumps(dict(created_at=timestamp,
            source_commit=output('git', 'rev-parse', 'HEAD', cwd=project), files=files), ensure_ascii=False, indent=2))
        (repo / 'README.md').write_text('''# autotgtoward 加密运行数据备份\n\n只保存 GPG AES256 加密的数据库、配置和会话，原文 SHA256 及密文 SHA256 记录在 manifest 中。\n源码独立保存在配置的 Git 备份仓库中。\n解密口令保存在宿主机受限目录（BACKUP_KEY_DIR/passphrase） 以及远端受限密钥文件（BACKUP_REMOTE_KEY），绝不提交 Git。\n\n恢复时先 git checkout 所需提交，按 manifest 的 original 路径恢复单个文件：\n\n```sh\ngpg --batch --pinentry-mode loopback --passphrase-file <口令路径> --output <恢复文件路径> --decrypt <文件.gpg>\n```\n\n恢复数据库和会话前停止对应服务，并对照 manifest 校验解密文件 SHA256。\n运行 scripts/backup.sh 创建新快照；未提交源码会被拒绝。没有设置定时任务。\n''')
        verify(repo, key, homedir)
        run('git', '-C', str(repo), 'add', '.')
        run('git', '-C', str(repo), 'commit', '--quiet', '-m', 'Encrypted runtime snapshot ' + timestamp)
        run('git', '-C', str(repo), 'push', '--quiet', 'origin', 'HEAD:main')
        local = output('git', '-C', str(repo), 'rev-parse', 'HEAD')
        remote = output('git', '-C', str(repo), 'ls-remote', 'origin', 'refs/heads/main').split()[0]
        if local != remote:raise RuntimeError('NAS commit hash mismatch')
        # Verify decryptability of an independent clone, not only local files.
        confirmed = work / 'confirmed'
        run('git', 'clone', '--quiet', DATA_REMOTE, str(confirmed))
        count = verify(confirmed, key, homedir)
        run('git', '-C', str(confirmed), 'fsck', '--full', stdout=subprocess.DEVNULL)
        run('git', 'push', 'nas', '--all', cwd=project)
        run('git', 'push', 'nas', '--tags', cwd=project)
        if args.cleanup_legacy:
            manifest = confirmed / 'legacy-manifest.json'
            if not manifest.exists():raise RuntimeError('No verified legacy manifest; refusing cleanup')
            for item in json.loads(manifest.read_text())['files']:
                original = (project / item['original']).resolve()
                if project not in original.parents:raise RuntimeError('Unsafe cleanup path')
                if original.exists():
                    if digest(original) != item['sha256']:raise RuntimeError('Original backup changed; refusing deletion')
                    original.unlink()
            for folder in ('rollback_backups', 'backups'):
                directory = project / folder
                if directory.exists():
                    for child in sorted(directory.rglob('*'), reverse=True):
                        if child.is_dir():
                            try:child.rmdir()
                            except OSError:pass
                    try:directory.rmdir()
                    except OSError:pass
        print('NAS encrypted backup verified:', local, 'files:', count)


if __name__ == '__main__':main()
