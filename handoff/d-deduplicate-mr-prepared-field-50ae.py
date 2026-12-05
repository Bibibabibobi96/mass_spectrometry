"""One-time lossless MR prepared field witness reduction on exact D 50ae bytes."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path


OLD = 'd65cd0b4f1983c6ed0a251baa99f13a273a93c7c71fa34bca241e19a78c5dce2'
NEW = '1e8e69ef5fbe96151ea6f19b38c21548832ae44ca2117f92468ae069dd675719'


def encode(record):
    return json.dumps(record, indent=2, allow_nan=False)


def overlapping(a, b):
    return a[:len(b)] == b or b[:len(a)] == a


def transform(original):
    if sha256(original).hexdigest() != OLD:
        raise ValueError('unexpected original historical witness bytes')
    record = json.loads(original)
    payload = record
    groups = defaultdict(list)

    def visit(value, path):
        if not isinstance(value, (dict, list)) or not value:
            return
        serialized = encode(value)
        if len(serialized.splitlines()) >= 16:
            groups[serialized].append(path)
        children = value.items() if isinstance(value, dict) else enumerate(value)
        for key, child in children:
            visit(child, (*path, key))

    def at(path):
        parent = payload
        for key in path:
            parent = parent[key]
        return parent

    visit(payload, ())
    reserved = []
    while True:
        candidates = []
        for serialized, paths in groups.items():
            free = [p for p in paths if not any(overlapping(p, q) for q in reserved)]
            if len(free) > 1:
                benefit = (len(free) - 1) * (len(serialized.splitlines()) - 3)
                candidates.append((benefit, free))
        if not candidates:
            break
        _, free = max(candidates, key=lambda match: match[0])
        reserved.extend(free)
        donor, *references = free
        for path in references:
            at(path[:-1])[path[-1]] = {'$subtree': '/'.join(map(str, donor))}
    reduced = (encode(record) + '\n').encode()
    if sha256(reduced).hexdigest() != NEW:
        raise ValueError('unexpected reduced historical witness bytes')
    return reduced


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    reduced = transform(args.source.read_bytes())
    with args.destination.open('xb') as handle:
        handle.write(reduced)


if __name__ == '__main__':
    main()
