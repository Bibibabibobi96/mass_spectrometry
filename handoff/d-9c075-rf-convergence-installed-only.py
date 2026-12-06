import ast,copy,hashlib,json,os,pathlib
from pathlib import Path
import shutil,subprocess,sys,sysconfig,textwrap,unittest
if len(sys.argv) != 4 or sys.argv[3] not in {"direct", "rebuilt"}:
    raise SystemExit("usage: <installed-python> -I -B extract.py CHECKOUT FRESH_OUTSIDE_DIRECTORY direct|rebuilt")
repo = Path(sys.argv[1]).resolve(strict=True)
root = Path(sys.argv[2]).resolve()
arm = sys.argv[3]
if root.is_relative_to(repo):
    raise SystemExit("isolated probe directory must be outside the author checkout")
REPO_ROOT = repo
root.mkdir()
sys.path.insert(0, str(repo))
author=(repo/'tests/contracts/test_installed_scientific_core.py').read_text(encoding='utf-8')
node=next(n for n in ast.parse(author).body if isinstance(n,ast.FunctionDef) and n.name=='_rf_convergence_witness_authority')
exec(compile(ast.Module(body=[node],type_ignores=[]),'exact author','exec'))
self=unittest.TestCase()
start=author.index('            # Construct real synthetic cases before author trees')
end=author.index('            from tests.components.multi_reflection',start)
exec(textwrap.dedent(author[start:end]))
fixture={'rf_convergence':rfconv_fixture}
blocked_source_roots=[REPO_ROOT]
start=author.index('# RF_IP_INSTALL_PROBE_BEGIN')
end=author.index("print('INSTALLED_RF_CONVERGENCE=PASS')",start)+len("print('INSTALLED_RF_CONVERGENCE=PASS')")
sys.argv = [sys.argv[0], '', arm]
os.chdir(root)
exec(author[start:end])
