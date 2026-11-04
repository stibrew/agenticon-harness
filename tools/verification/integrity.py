"""Content hashes of output sets, so a reference cannot change unnoticed.

A baseline names its reference outputs by path. If those files are later
overwritten (a rerun into the same experiment directory, a copy of the
candidate's output over the reference), every comparison against the
baseline becomes a comparison against something else. The baseline stores a
manifest (relative path -> size and sha256) when it is set, and `icon verify
--baseline` recomputes it before comparing.
"""
import hashlib
import os
from pathlib import Path

CHUNK = 1 << 20


def _hash_file(path, h):
    with open(path, 'rb') as f:
        while True:
            block = f.read(CHUNK)
            if not block:
                break
            h.update(block)


def digest(path):
    """sha256 of a file, or of a directory tree (zarr store) in path order."""
    path = Path(path)
    h = hashlib.sha256()
    if path.is_dir():
        for sub in sorted(p for p in path.rglob('*') if p.is_file()):
            h.update(str(sub.relative_to(path)).encode() + b'\0')
            _hash_file(sub, h)
    else:
        _hash_file(path, h)
    return h.hexdigest()


def size(path):
    path = Path(path)
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob('*') if p.is_file())
    return path.stat().st_size


def manifest(files):
    """{relative path: {'size': n, 'sha256': hex}} for an output set."""
    return {rel: {'size': size(p), 'sha256': digest(p)}
            for rel, p in sorted(files.items())}


def check(files, expected):
    """Differences between an output set and a stored manifest, as text."""
    problems = []
    for rel, entry in sorted((expected or {}).items()):
        if rel not in files or not os.path.exists(files[rel]):
            problems.append(f'{rel}: missing')
            continue
        if size(files[rel]) != entry.get('size'):
            problems.append(f'{rel}: size changed')
        elif digest(files[rel]) != entry.get('sha256'):
            problems.append(f'{rel}: content changed')
    return problems
