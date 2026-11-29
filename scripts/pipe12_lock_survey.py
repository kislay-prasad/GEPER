#!/usr/bin/env python3
"""PIPE-12 / OPS-N04: survey a hashed lock against PyPI (standard library only).

For every `name==version` requirement of a pip `--require-hashes` lock file this script asks PyPI's JSON API for the release's files and reports:
  * `hash_in_index`: the lock lists at least one SHA-256 that PyPI itself publishes for that release (a lock hash that PyPI does not know would
    mean the lock was not derived from PyPI, or the release was altered since);
  * `unknown_hashes`: lock hashes PyPI does NOT list for that release (expected only for the packages served by another index, for example the PyTorch
    CPU wheels `torch==2.7.1+cpu`, which PyPI does not host);
  * `attestation`: whether PyPI serves a PEP 740 provenance object (`/integrity/<project>/<version>/<filename>/provenance`) for the file that Python
    3.12 on linux x86_64 would install, plus the publisher repository it names.

It does not verify any signature: for that, see docs/review/PIPE12_SECOND_REVIEWER_PROTOCOL.md (`pypi-attestations verify pypi`). Output: JSON on stdout.

    python3 scripts/pipe12_lock_survey.py geper/requirements-model-stack.lock > survey.json
"""

import json
import re
import sys
import urllib.error
import urllib.request

REQ = re.compile(r"^(?P<name>[A-Za-z0-9_.\-]+)==(?P<version>[^\s\\]+)")
HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")


def parse_lock(path):
    requirements, current = {}, None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = REQ.match(stripped)
            if match:
                current = (match["name"], match["version"])
                requirements[current] = set()
            if current:
                requirements[current].update(HASH.findall(stripped))
    return requirements


def fetch_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "geper-lock-survey/1"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def installable(filename):
    """The file pip would pick on CPython 3.12, linux x86_64 (wheel tags), else an sdist."""
    if filename.endswith(".tar.gz") or filename.endswith(".zip"):
        return "sdist"
    tags = filename[:-4].split("-")[-3:]
    py, abi, platform = tags
    if platform == "any" and (py.startswith("py3") or py in ("py2.py3", "cp312")):
        return "wheel"
    if (
        py in ("cp312", "cp3", "py3", "cp38", "cp39", "cp310", "cp311")
        and ("x86_64" in platform)
        and ("manylinux" in platform)
        and (abi in ("cp312", "abi3", "none") or py == "cp312")
    ):
        return "wheel"
    return None


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    report = []
    for (name, version), hashes in sorted(parse_lock(argv[1]).items()):
        if "+" in version:  # a local version (e.g. 2.7.1+cpu) lives on another index
            report.append(
                {"name": name, "version": version, "note": "local version; not on PyPI", "lock_hashes": len(hashes)}
            )
            continue
        release = fetch_json(f"https://pypi.org/pypi/{name}/{version}/json")
        if release is None:
            report.append({"name": name, "version": version, "note": "not on PyPI", "lock_hashes": len(hashes)})
            continue
        published = {f["digests"]["sha256"]: f for f in release["urls"]}
        picked = [f for f in release["urls"] if installable(f["filename"]) == "wheel"] or [
            f for f in release["urls"] if installable(f["filename"]) == "sdist"
        ]
        entry = {
            "name": name,
            "version": version,
            "lock_hashes": len(hashes),
            "hash_in_index": bool(hashes & set(published)),
            "unknown_hashes": sorted(hashes - set(published)),
            "installable_files": [],
        }
        for f in picked:
            attestation = fetch_json(f"https://pypi.org/integrity/{name}/{version}/{f['filename']}/provenance")
            item = {
                "filename": f["filename"],
                "sha256": f["digests"]["sha256"],
                "in_lock": f["digests"]["sha256"] in hashes,
            }
            if attestation:
                bundles = attestation.get("attestation_bundles", [])
                item["attestation"] = [b.get("publisher") for b in bundles]
            else:
                item["attestation"] = None
            entry["installable_files"].append(item)
        report.append(entry)
    json.dump(report, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
