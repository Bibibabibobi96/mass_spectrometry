"""Stage the scoped D0 duplicate retirement in a clean integration checkout.

Usage: python <this-file> <checkout>
The textual patch and TSV must be siblings. No commit/push is performed.
"""
from pathlib import Path
import hashlib
import subprocess
import sys

repo = Path(sys.argv[1]).resolve()
here = Path(__file__).resolve().parent
patch = here / 'd-d0-duplicate-4aa6-text.patch'
manifest = here / 'd-d0-duplicate-4aa6-delete.tsv'
phase_head = '4aa6b865fb15ee2ea3a509fef4797a6a0c67baf7'
expected = 'docs/development/architecture-migration-d0-inventory.json'

def git(*args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()

if Path(git('rev-parse', '--show-toplevel')).resolve() != repo:
    raise SystemExit('Pass the repository root')
git('merge-base', '--is-ancestor', phase_head, 'HEAD')
if git('status', '--porcelain', '--untracked-files=no'):
    raise SystemExit('Tracked worktree/index must be clean; use an isolated integration branch')
blob, sha, size, path = manifest.read_text().strip().split('\t')
if path != expected:
    raise SystemExit('Unexpected deletion manifest path')
current = (repo / path).read_bytes()
if (git('rev-parse', f'HEAD:{path}') != blob or len(current) != int(size)
        or hashlib.sha256(current).hexdigest() != sha):
    raise SystemExit(f'Changed resource identity; review scope again: {path}')
git('apply', '--check', '--index', str(patch))
git('apply', '--index', str(patch))
git('rm', '--', path)
git('diff', '--cached', '--check')
print(git('diff', '--cached', '--stat'))
