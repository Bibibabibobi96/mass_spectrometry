"""One isolated non-native OA arithmetic parity diagnostic; never edits a baseline."""
import ctypes
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import unittest

METHOD = (
    "tests.contracts.test_oa_two_zone_benchmark.OaTwoZoneBenchmarkTests."
    "test_shared_two_and_three_zone_math_matches_frozen_pre_cut_records"
)

def loaded_openblas(package):
    libdir = Path(package.__file__).resolve().parent.with_name(package.__name__ + ".libs")
    found = []
    windows = os.name == "nt"
    get_module = None
    if windows:
        get_module = ctypes.windll.kernel32.GetModuleHandleW
        get_module.argtypes = [ctypes.c_wchar_p]
        get_module.restype = ctypes.c_void_p
    for path in sorted(libdir.glob("*openblas*")):
        try:
            if windows:
                handle = get_module(str(path))
                if not handle:
                    continue
                lib = ctypes.CDLL(None, handle=handle)
            elif sys.platform.startswith("linux") and hasattr(os, "RTLD_NOLOAD"):
                lib = ctypes.CDLL(str(path), mode=os.RTLD_NOLOAD | os.RTLD_NOW)
            else:
                continue
        except OSError:
            continue
        for prefix, suffix in (("scipy_", "64_"), ("scipy_", ""), ("", "64_"), ("", "")):
            try:
                core = getattr(lib, prefix + "openblas_get_corename" + suffix)
                config = getattr(lib, prefix + "openblas_get_config" + suffix)
            except AttributeError:
                continue
            core.restype = config.restype = ctypes.c_char_p
            found.append({"file": path.name, "core": core().decode("ascii"),
                          "config": config().decode("ascii")})
            break
    return found[0] if len(found) == 1 else {"loaded_openblas_matches": len(found)}

def runtime():
    import numpy as np
    import scipy
    import scipy.linalg
    from numpy._core._multiarray_umath import __cpu_features__
    # Ensure both actual linked math libraries are loaded before observing them.
    np.linalg.solve([[2.0]], [4.0])
    scipy.linalg.solve([[2.0]], [4.0])
    info = {"os": sys.platform, "machine": platform.machine(),
            "numpy": [np.__version__, loaded_openblas(np)],
            "scipy": [scipy.__version__, loaded_openblas(scipy)],
            "cpu_features": {name: bool(__cpu_features__.get(name))
                             for name in ("SSSE3", "SSE41", "SSE42")}}
    print("OA_REPLAY_RUNTIME=" + json.dumps(info, sort_keys=True), flush=True)
    return info

if __name__ == "__main__":
    info = runtime()
    if sys.argv[1:] == ["--child"]:
        if any(info[k][1].get("core") != "Nehalem" for k in ("numpy", "scipy")):
            sys.exit("OA_REFERENCE_NOT_ADMITTED: loaded libraries did not both select Nehalem")
        sys.path.insert(0, str(Path.cwd().resolve()))
        import msplatform
        actual = Path(msplatform.__file__).resolve()
        source = (Path.cwd() / "src").resolve()
        if not actual.is_relative_to(source):
            sys.exit("OA_REFERENCE_NOT_ADMITTED: msplatform is not from this checkout")
        print("OA_REPLAY_SOURCE=" + str(actual), flush=True)
        suite = unittest.defaultTestLoader.loadTestsFromName(METHOD)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
    if sys.argv[1:] or not Path("tests/contracts/test_oa_two_zone_benchmark.py").is_file():
        sys.exit("Run from the clean pinned checkout, without arguments")
    if info["machine"].lower() not in ("amd64", "x86_64") or not all(info["cpu_features"].values()):
        sys.exit("OA_REFERENCE_NOT_ADMITTED: x86-64 SSE4.2 reference not verified")
    for key, version in (("numpy", "2.4.6"), ("scipy", "1.17.1")):
        if info[key][0] != version or "DYNAMIC_ARCH" not in info[key][1].get("config", ""):
            sys.exit("OA_REFERENCE_NOT_ADMITTED: locked dynamic OpenBLAS is not loaded")
    env = dict(os.environ, OPENBLAS_CORETYPE="Nehalem")
    sys.exit(subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--child"],
                            env=env, timeout=30, check=False).returncode)
