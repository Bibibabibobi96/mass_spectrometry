"""Test-only checks for retiring a module and its former package tree."""

from importlib.util import find_spec


def module_is_retired(name: str) -> bool:
    """Check absence without executing the target module.

    A missing former parent also proves absence, but the top-level package
    must still be installed. Do not mask unrelated dependency import errors.
    """
    try:
        return find_spec(name) is None
    except ModuleNotFoundError as error:
        missing = error.name
        if missing and "." in missing and (missing == name or name.startswith(missing + ".")):
            return True
        raise