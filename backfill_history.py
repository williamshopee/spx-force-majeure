"""Recover stored snapshots from a local full Git clone, without recalculating impacts."""
import argparse
import json
from pathlib import Path
import subprocess

from fm_history import archive_snapshot, connect, coverage


class GitBlobs:
    def __init__(self, repo):
        self.process = subprocess.Popen(['git', '-C', str(repo), 'cat-file', '--batch'],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def get(self, spec):
        self.process.stdin.write((spec + '\n').encode()); self.process.stdin.flush()
        header = self.process.stdout.readline().decode().strip()
        if header.endswith(' missing'):
            return None
        _, kind, size = header.split()
        if kind != 'blob':
            raise ValueError('Expected a Git blob.')
        raw = self.process.stdout.read(int(size))
        if len(raw) != int(size) or self.process.stdout.read(1) != b'\n':
            raise ValueError('Incomplete Git blob.')
        return raw

    def close(self):
        self.process.stdin.close(); self.process.stdout.close()
        if self.process.wait() != 0:
            raise RuntimeError('Git history reader failed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--db', type=Path, required=True)
    args = parser.parse_args()
    log = subprocess.check_output(['git', '-C', str(args.repo), 'log', '--reverse', '--format=%H %cI',
                                   '--', 'events.json', 'impacted_facilities.csv']).decode().splitlines()
    conn, blobs = connect(args.db, writable=True), GitBlobs(args.repo)
    imported = 0
    try:
        for i, line in enumerate(log):
            sha, when = line.split(' ', 1)
            events = blobs.get(sha + ':events.json')
            if events is None:
                continue
            impacts = blobs.get(sha + ':impacted_facilities.csv') or b''
            imported += archive_snapshot(conn, events, impacts,
                'https://github.com/williamshopee/spx-force-majeure/commit/' + sha, fallback_time=when)
            if i % 25 == 0:
                print(f'Read {i+1}/{len(log)} historical revisions', flush=True)
        print(json.dumps({'imported': imported, **coverage(conn)}), flush=True)
    finally:
        blobs.close(); conn.close()


if __name__ == '__main__':
    main()
