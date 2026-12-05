"""Apply the scoped 69db PA-removal delivery to a clean integration checkout.

Run as: python <this-file> <checkout>
The textual patch and deletion TSV must be siblings. No commit/push is performed.
"""
from pathlib import Path
import hashlib
import subprocess
import sys

repo = Path(sys.argv[1]).resolve()
here = Path(__file__).resolve().parent
patch = here / 'd-simion-seed-duplicates-69db-text.patch'
manifest = here / 'd-simion-seed-duplicates-69db-delete.tsv'
phase_head = '69db1cd2c35a65b50f240d43382bcfb22dab0cb9'
resource = 'src/msplatform/adapters/simion/resources'
match = [f'{resource}/iob_instance_seeds/iob_seed_placeholder_{i:02d}.pa0' for i in range(2, 11)]
retained = f'{resource}/iob_seed_placeholder_01.pa0'

def git(*args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()

if Path(git('rev-parse', '--show-toplevel')).resolve() != repo:
    raise SystemExit('Pass the repository root')
git('merge-base', '--is-ancestor', phase_head, 'HEAD')
if git('status', '--porcelain', '--untracked-files=no'):
    raise SystemExit('Tracked worktree/index must be clean; use an isolated integration branch')
records = [line.split('\t') for line in manifest.read_text().splitlines()]
if [r[3] for r in records] != match:
    raise SystemExit('Unexpected deletion manifest paths')
for blob, digest, size, name in [*records, [*records[0][:3], retained]]:
    candidate = repo / name
    data = candidate.read_bytes()
    if (git('rev-parse', f'HEAD:{name}') != blob or len(data) != int(size)
            or hashlib.sha256(data).hexdigest() != digest):
        raise SystemExit(f'Changed resource identity; review scope again: {name}')
git('apply', '--check', '--index', str(patch))
git('apply', '--index', str(patch))
git('rm', '--', *match)
git('diff', '--cached', '--check')
print(git('diff', '--cached', '--stat'))
