"""One exact legacy PA generation. Read small JSON and file attributes only."""
import argparse
import ctypes as C
from ctypes import wintypes as W
from hashlib import sha256
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat

KEY = "5BC5E9851D8A5A5D6F7261C8982C440374264D279A521411255B1704DDE65529"
GEN = "74D55FF72882E0FFAABDB35C2984E05ECD91142BDBAC97EE9BCE91665A42C978"
DIGEST = re.compile(r"[0-9A-Fa-f]{64}")
LIMIT = 2 * 1024 * 1024
REPARSE = 0x400

class Standard(C.Structure):
    _fields_ = [("allocated", C.c_int64), ("logical", C.c_int64), ("links", C.c_uint32),
                ("delete_pending", C.c_ubyte), ("directory", C.c_ubyte)]

class IdInfo(C.Structure):
    _fields_ = [("volume", C.c_uint64), ("identifier", C.c_ubyte * 16)]

class TagInfo(C.Structure):
    _fields_ = [("attributes", C.c_uint32), ("tag", C.c_uint32)]

def ordinary(path, *, directory=False):
    for parent in reversed(path.parents):
        if getattr(parent.lstat(), "st_file_attributes", 0) & REPARSE:
            raise ValueError(f"reparse ancestor: {parent}")
    info = path.lstat()
    correct_kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not correct_kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
        raise ValueError(f"not an ordinary {'directory' if directory else 'file'}: {path}")
    return info

def read_document(path):
    if path.name not in {"cache_manifest.json", "current_generation.json"}:
        raise ValueError("this probe reads only the two exact JSON names")
    if ordinary(path).st_size > LIMIT:
        raise ValueError(f"metadata over {LIMIT} bytes")
    with path.open("rb") as f:
        data = f.read(LIMIT+1)
    if len(data) > LIMIT:
        raise ValueError("metadata changed or too large")
    doc = json.loads(data.decode("utf-8-sig"))
    if not isinstance(doc, dict):
        raise ValueError("metadata must be an object")
    return doc, sha256(data).hexdigest().upper()

def inventory(m):
    if (type(m["schema_version"]) is not int or m["schema_version"] not in (1, 2)
            or m["role"] != "simion_pa_family_cache"
            or m["cache_key"] != KEY or m["generation_sha256"] != GEN):
        raise ValueError("not the exact legacy K/G")
    if not isinstance(m["files"], list) or not 1 <= len(m["files"]) <= 64:
        raise ValueError("missing or unexpected member count")
    rows = {}
    for row in m["files"]:
        if not isinstance(row, dict) or set(row) != {"name", "bytes", "sha256"}:
            raise ValueError("malformed inventory row")
        name, size, digest = row["name"], row["bytes"], row["sha256"]
        # The exact MR controller filename is defined by the corridor owner;
        # `#` is legal only for that already recorded native payload name.
        if (not isinstance(name, str) or not name or not (
                name.casefold() == "mrtof_analyzer_corridor.pa#"
                or re.fullmatch(r"[A-Za-z0-9_.-]+", name))
                or PureWindowsPath(name).is_reserved() or name in (".", "..") or name.endswith(".")
                or name.casefold() in {"cache_manifest.json", "current_generation.json"} | rows.keys()
                or type(size) is not int or size < 0 or not isinstance(digest, str) or not DIGEST.fullmatch(digest)):
            raise ValueError("unsafe or malformed inventory member")
        rows[name.casefold()] = row
    return rows

def file_metadata(path):
    ordinary(path)
    api = C.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = [W.LPCWSTR,W.DWORD,W.DWORD,W.LPVOID,W.DWORD,W.DWORD,W.HANDLE]
    api.CreateFileW.restype = W.HANDLE
    api.GetFileInformationByHandleEx.argtypes = [W.HANDLE,C.c_int,W.LPVOID,W.DWORD]
    api.GetFileInformationByHandleEx.restype = W.BOOL
    api.CloseHandle.argtypes, api.CloseHandle.restype = [W.HANDLE], W.BOOL
    name = "\\\\?\\" + str(path)
    # FILE_READ_ATTRIBUTES, share all, OPEN_EXISTING, OPEN_REPARSE_POINT.
    handle = api.CreateFileW(name, 0x80, 7, None, 3, 0x00200000, None)
    if handle == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        for cls, buffer in ((9, tag := TagInfo()), (1, standard := Standard()), (18, identity := IdInfo())):
            if not api.GetFileInformationByHandleEx(handle,cls,C.byref(buffer),C.sizeof(buffer)):
                raise C.WinError(C.get_last_error())
        if tag.attributes & REPARSE or standard.directory or standard.delete_pending:
            raise ValueError("member is a reparse point, directory or delete-pending")
        if not identity.volume or not any(identity.identifier) or standard.links < 1:
            raise ValueError("file or volume identity is unavailable")
        return {"volume_serial": f"{identity.volume:016X}", "file_id": bytes(identity.identifier).hex().upper(),
                "links": standard.links, "logical_bytes": standard.logical, "allocation_bytes": standard.allocated}
    finally:
        api.CloseHandle(handle)

def examine(cache_key_dir, metadata=file_metadata):
    if not cache_key_dir.is_absolute() or cache_key_dir.name.upper() != KEY or ".." in cache_key_dir.parts:
        raise ValueError("pass exact absolute key directory")
    ordinary(cache_key_dir,directory=True)
    generation = cache_key_dir / "generations" / GEN
    ordinary(generation,directory=True)
    pointer, pointer_sha = read_document(cache_key_dir / "current_generation.json")
    if set(pointer) != {"cache_key", "generation_sha256"} or pointer["cache_key"] != KEY or not isinstance(
            pointer["generation_sha256"], str) or not DIGEST.fullmatch(pointer["generation_sha256"]):
        raise ValueError("pointer structure or identity differs")
    manifest, manifest_sha = read_document(generation / "cache_manifest.json")
    rows = inventory(manifest)
    import itertools
    direct = list(itertools.islice(generation.iterdir(), len(rows)+2))
    names = {p.name.casefold() for p in direct}
    if len(direct) != len(rows)+1 or names != {"cache_manifest.json"} | rows.keys():
        raise ValueError("generation's direct inventory differs")
    print(json.dumps({"section":"generation", "status":"METADATA_ONLY", "key_directory":str(cache_key_dir),
         "pointer_generation":pointer["generation_sha256"], "pointer_selects_exact_generation":pointer["generation_sha256"].upper()==GEN,
         "pointer_sha256":pointer_sha,"manifest_sha256":manifest_sha,"schema":manifest["schema_version"],
         "predecessor_generation":manifest.get("predecessor_generation_sha256"),
         "redundancy":manifest.get("redundancy"),"known_scope_logical_bytes":sum(row["bytes"] for row in rows.values())}))
    for row in rows.values():
        try:
            actual = metadata(generation / row["name"])
            print(json.dumps({"section":"member", "name":row["name"],
                 "status":"METADATA_ONLY" if actual["logical_bytes"]==row["bytes"] else "UNKNOWN_SIZE_DIFFERS",
                 "declared_bytes":row["bytes"],"declared_unverified_sha256":row["sha256"], **actual}))
        except (OSError,ValueError) as error:
            print(json.dumps({"section":"member","name":row["name"],"status":"UNKNOWN","reason":str(error)}))
    print(json.dumps({"section":"disposition", "status":"UNKNOWN", "reason":
          "not a reference/handle census or payload proof; no deletion verdict"}))

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--key-dir", type=Path)
    args = p.parse_args()
    try:
        if os.name!="nt" or args.key_dir is None:
            raise ValueError("Windows and an independently verified --key-dir are required")
        if not re.fullmatch(r"[A-Za-z]:\\",args.key_dir.anchor):
            raise ValueError("only a regular local Windows drive is in scope")
        examine(args.key_dir)
    except (OSError,TypeError,KeyError,ValueError) as error:
        print(json.dumps({"section":"generation","status":"UNKNOWN","reason":str(error)}))
        raise SystemExit(2)
