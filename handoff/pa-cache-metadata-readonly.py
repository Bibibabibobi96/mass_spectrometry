"""Read-only PA reachability metadata: KEY GEN LEGACY_CACHE_MANIFEST STORE_ROOT [JSON ...]."""
import json
import os
from pathlib import Path
import sqlite3
import sys
from contextlib import closing

KEY,GEN=(value.upper() for value in sys.argv[1:3])
if any(len(value)!=64 or any(ch not in "0123456789ABCDEF" for ch in value) for value in (KEY,GEN)):
    raise ValueError("expected exact hexadecimal cache and generation identities")
legacy, root, *refs=(Path(x).resolve(strict=True) for x in sys.argv[3:])
if legacy.name!="cache_manifest.json" or not (root/".msplatform-store").is_file():
    raise ValueError("expected explicit legacy manifest and current store root")
def small(p):
    with p.open("rb") as f:
        b=f.read(2*1024*1024+1)
    if len(b)>2*1024*1024:
        raise ValueError(f"{p}: over 2 MiB metadata limit")
    return json.loads(b.decode("utf-8-sig"))
def target(d):
    return (str(d.get("cache_key","")).upper(),str(d.get("generation_sha256","")).upper())==(KEY,GEN)
d=small(legacy)
if d.get("schema_version") not in (1,2) or not target(d):
    raise ValueError("not the exact historical generation")
def hit(p):
    # Compare canonical-drive lexical paths only; do not resolve paths supplied in records.
    p=Path(os.path.normpath(p))
    return p==legacy.parent or p.is_relative_to(legacy.parent)
def emit(tag,*row): print(json.dumps([tag,*row],default=str))
catalog=(root/"catalog.sqlite").resolve(strict=True)
if not catalog.is_relative_to(root):
    raise ValueError("catalog escapes current Store")
with catalog.open("rb") as f: header=f.read(20)
if header[18:20]==b"\x02\x02" and not all((root/("catalog.sqlite"+tag)).is_file() for tag in ("-wal","-shm")):
    raise ValueError("WAL catalog sidecars not both present; stop rather than create metadata or ignore WAL")
with closing(sqlite3.connect(catalog.as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    for asset,key,rel,state,pinned in db.execute(
        """SELECT id,key,path,state,pinned FROM assets WHERE state IN ('ready','publishing','failed')
        AND (key=? OR key LIKE 'simion-pa-family-v1:%' OR path LIKE 'assets/simion_pa_family/%')""",(KEY,)):
        relative=Path(rel)
        if relative.is_absolute() or ".." in relative.parts:
            emit("candidate_path_outside_store",asset,rel)
            continue
        p=root/relative
        facts=[]
        for m in (p/"generation/cache_manifest.json",p/"cache_manifest.json",p/"transaction.json"):
            if not m.exists(): continue
            try:
                resolved=m.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    emit("candidate_path_outside_store",asset,m)
                    continue
                j=small(resolved)
                if target(j): facts.append([m,j.get("schema_version"),j.get("store_key")])
            except (OSError,ValueError,TypeError,AttributeError) as e:
                emit("metadata_unreadable",asset,m,str(e))
        if not (facts or hit(p) or hit(p/"generation") or key.upper()==KEY): continue
        emit("catalog_candidate",asset,rel,state,pinned, "physical_path_hit" if hit(p) or hit(p/"generation") else "identity_only",facts)
        for row in db.execute("""SELECT f.run_id,f.required,r.path,e.status FROM refs f
             LEFT JOIN runs r ON r.id=f.run_id LEFT JOIN run_execution e ON e.id=f.run_id
             WHERE f.asset_id=?""",(asset,)): emit("published_ref",*row)
        for row in db.execute("""SELECT c.id,h.owner_pid,b.run_id,b.operation_id,b.state,b.worker_pid,b.worker_started
             FROM claims c LEFT JOIN controls h ON h.id=c.id
             LEFT JOIN native_binding_controls n ON n.control_id=c.id
             LEFT JOIN native_bindings b ON b.id=n.binding_id WHERE c.asset_id=?""",(asset,)): emit("claim",*row)
# Use ONLY exact, explicitly supplied small current selector/manifest JSON. Never recurse directories or follow JSON-supplied files.
def visit(x,p,at=()):
    if isinstance(x,dict):
        if target(x): emit("identity_ref",p,"/".join(at))
        for k,v in x.items(): visit(v,p,(*at,k))
    elif isinstance(x,list):
        for i,v in enumerate(x): visit(v,p,(*at,str(i)))
    elif isinstance(x,str) and ("\\" in x or "/" in x):
        candidate=Path(x)
        if candidate.is_absolute() and hit(candidate): emit("exact_path_ref",p,"/".join(at),x)
        elif not candidate.is_absolute() and GEN.casefold() in x.casefold():
            emit("relative_identity_ref_needs_author_base",p,"/".join(at),x)
for p in refs:
    try: visit(small(p),p)
    except (OSError,ValueError,TypeError) as e: emit("metadata_unreadable",p,str(e))
emit("scope",root,len(refs),"Not a filesystem-wide reachability, alias or handle scan; no output row is a global negative.")
