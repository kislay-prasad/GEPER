#!/usr/bin/env python3
"""PIPE-12 second-reviewer re-derivation (standard library only; Python 3.9 or newer; no GEPER import, no third-party package).

Purpose. A SECOND PERSON on ANOTHER machine and network runs this to re-derive, from the publishers' own hosts, every digest recorded in
`geper/pipeline/models/checkpoint_manifest.json`, and to compare each with (a) the pin in the manifest and (b) the digest the HOST itself
publishes for the same bytes (Hugging Face LFS oid / git blob id, GCS md5Hash, CRAN MD5sum, Zenodo md5, PyPI sha256, SourceForge sha256),
where the host publishes one. The script reads nothing from the original author's work except the manifest it is asked to check; the
manifest is the claim, the hosts are the evidence. It makes no claim of publisher authentication: a match proves "the bytes the host serves
today are the bytes GEPER pinned", not "the bytes the authors released" (see docs/review/PIPE12_SECOND_REVIEWER_PROTOCOL.md).

    python3 scripts/pipe12_rederive_manifest.py --manifest geper/pipeline/models/checkpoint_manifest.json --report rederive_report.json

Exit status: 0 when every selected artefact is MATCH (or an explicitly allowed NOT_REHASHED), 1 when any artefact is MISMATCH, HOST_DISAGREES
or ERROR, 2 for a usage problem. Nothing is written to disk except the report (downloads are streamed through the hash; the two archive
formats that need random access are held in memory).

Per-artefact statuses
  MATCH         computed SHA-256 and size equal the pin, and the host's own digest (when it publishes one) equals the computed value.
  MISMATCH      computed SHA-256 or size differs from the pin: the pin is wrong, or the host now serves other bytes.
  HOST_DISAGREES  computed equals the pin but the host's own published digest differs from it (host metadata and bytes disagree).
  NOT_REHASHED  not downloaded (size above --large-bytes without --include-large, or --no-download); the host metadata and two HTTP Range
                requests (first and last bytes, Content-Range total) are checked instead, and the reason is stated. This is weaker evidence.
  ERROR         the host could not be reached or the response was not usable. Never counted as a match.
"""

import argparse
import base64
import hashlib
import io
import json
import re
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import quote, urlparse

USER_AGENT = "pipe12-rederive/1 (second-reviewer; standard library)"
CHUNK = 1 << 20
SCRIPT_VERSION = 1

_MANIFEST_SCHEMA = 1


# ------------------------------------------------------------------------------------------------------------------------ HTTP helpers


def _open(url, headers=None, timeout=120, retries=3):
    last = None
    for attempt in range(retries):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            if error.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                last = error
                time.sleep(2 + 3 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last = error
            time.sleep(2 + 3 * attempt)
    raise last


def get_json(url):
    with _open(url) as response:
        return json.load(response)


def get_text(url):
    with _open(url) as response:
        return response.read().decode("utf-8", "replace")


class Meter:
    """Counts downloaded bytes against --max-download-gb."""

    def __init__(self, limit_bytes):
        self.limit, self.total = limit_bytes, 0

    def add(self, n):
        self.total += n
        if self.limit and self.total > self.limit:
            raise RuntimeError(f"download budget exceeded ({self.total} > {self.limit} bytes); raise --max-download-gb")


def stream_digests(url, meter, git_blob_size=None):
    """Streams `url` through SHA-256, MD5 and (when `git_blob_size` is given) the git blob SHA-1. Returns a dict."""
    sha256, md5 = hashlib.sha256(), hashlib.md5()
    blob = None
    if git_blob_size is not None:
        blob = hashlib.sha1(b"blob %d\0" % git_blob_size)
    size = 0
    with _open(url, timeout=300) as response:
        final = response.geturl()
        for chunk in iter(lambda: response.read(CHUNK), b""):
            sha256.update(chunk)
            md5.update(chunk)
            if blob is not None:
                blob.update(chunk)
            size += len(chunk)
            meter.add(len(chunk))
    return {
        "sha256": sha256.hexdigest(),
        "md5": md5.hexdigest(),
        "git_blob_sha1": blob.hexdigest() if blob is not None else None,
        "size": size,
        "final_host": urlparse(final).netloc,
    }


def range_probe(url, size):
    """First and last 1 KiB by HTTP Range: checks the server's idea of the total size equals the pin. Returns a dict."""
    out = {}
    for label, rng in (("first", "bytes=0-1023"), ("last", f"bytes={max(size - 1024, 0)}-{size - 1}")):
        try:
            with _open(url, headers={"Range": rng}, timeout=120) as response:
                content_range = response.headers.get("Content-Range", "")
                body = response.read(2048)
                out[label] = {"status": response.status, "content_range": content_range, "bytes": len(body)}
        except Exception as error:  # noqa: BLE001
            out[label] = {"error": f"{type(error).__name__}: {error}"}
    out["total_equals_pin"] = all(
        isinstance(v, dict) and v.get("content_range", "").endswith(f"/{size}") for v in (out["first"], out["last"])
    )
    return out


# ------------------------------------------------------------------------------------------------------------------ host metadata


class HostMeta:
    """Fetches (once) what each host says about its own files."""

    def __init__(self):
        self._cache = {}

    def _memo(self, key, fn):
        if key not in self._cache:
            try:
                self._cache[key] = fn()
            except Exception as error:  # noqa: BLE001
                self._cache[key] = {"__error__": f"{type(error).__name__}: {error}"}
        return self._cache[key]

    def hf(self, repo, revision):
        def fetch():
            data = get_json(f"https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true")
            files = {}
            for sibling in data.get("siblings", []):
                lfs = sibling.get("lfs") or {}
                files[sibling["rfilename"]] = {
                    "size": sibling.get("size"),
                    "lfs_sha256": lfs.get("sha256") or lfs.get("oid"),
                    "blob_id": sibling.get("blobId"),
                }
            return {"sha": data.get("sha"), "files": files}

        return self._memo(("hf", repo, revision), fetch)

    def gcs(self, bucket, name, generation):
        def fetch():
            url = (
                f"https://storage.googleapis.com/storage/v1/b/{bucket}/o/{quote(name, safe='')}?generation={generation}"
            )
            data = get_json(url)
            return {
                "generation": data.get("generation"),
                "size": int(data["size"]),
                "md5_hex": base64.b64decode(data["md5Hash"]).hex(),
            }

        return self._memo(("gcs", bucket, name, generation), fetch)

    def cran_md5s(self):
        def fetch():
            text = get_text("https://cran.r-project.org/src/contrib/PACKAGES")
            out = {}
            for block in text.split("\n\n"):
                package = re.search(r"^Package: (\S+)", block, re.M)
                version = re.search(r"^Version: (\S+)", block, re.M)
                md5 = re.search(r"^MD5sum: ([0-9a-f]{32})", block, re.M)
                if package and version and md5:
                    out[f"{package.group(1)}_{version.group(1)}"] = md5.group(1)
            return out

        return self._memo(("cran",), fetch)

    def zenodo(self, record):
        def fetch():
            data = get_json(f"https://zenodo.org/api/records/{record}")
            return {
                f["key"]: {"size": f["size"], "checksum": f["checksum"], "url": f["links"]["self"]}
                for f in data["files"]
            }

        return self._memo(("zenodo", record), fetch)

    def pypi(self, name, version):
        def fetch():
            data = get_json(f"https://pypi.org/pypi/{name}/{version}/json")
            return {
                f["filename"]: {"sha256": f["digests"]["sha256"], "url": f["url"], "size": f["size"]}
                for f in data["urls"]
            }

        return self._memo(("pypi", name, version), fetch)

    def sourceforge(self, project, folder):
        def fetch():
            page = get_text(f"https://sourceforge.net/projects/{project}/files/{folder}/")
            match = re.search(r"net\.sf\.files\s*=\s*(\{.*?\});\s*\n", page, re.S)
            if not match:
                raise RuntimeError("SourceForge listing has no net.sf.files block")
            return {
                name: {"sha256": item.get("sha256"), "md5": item.get("md5")}
                for name, item in json.loads(match.group(1)).items()
            }

        return self._memo(("sf", project, folder), fetch)


# ------------------------------------------------------------------------------------------------------------------------ artefacts


def _hf_parts(url):
    match = re.match(r"https://huggingface\.co/(?P<repo>[^/]+/[^/]+)/resolve/(?P<rev>[0-9a-f]{40})/(?P<file>.+)$", url)
    return (match["repo"], match["rev"], match["file"]) if match else None


def _record(artifact_id, entry, **extra):
    return {
        "artifact_id": artifact_id,
        "kind": entry.get("kind"),
        "source_url": entry.get("source_url"),
        "pinned_sha256": entry["sha256"],
        "pinned_size": entry["size_bytes"],
        "status": None,
        "notes": [],
        **extra,
    }


def _finish(rec, computed_sha256, computed_size, host_checks):
    """Sets the status from the computed digest, the size, and the host checks (list of (label, ok_or_None, detail))."""
    rec["computed_sha256"], rec["computed_size"] = computed_sha256, computed_size
    rec["host_checks"] = [{"check": label, "agrees": ok, "detail": detail} for label, ok, detail in host_checks]
    if computed_sha256 != rec["pinned_sha256"] or computed_size != rec["pinned_size"]:
        rec["status"] = "MISMATCH"
    elif any(ok is False for _label, ok, _detail in host_checks):
        rec["status"] = "HOST_DISAGREES"
    else:
        rec["status"] = "MATCH"
    rec["independent_host_digest_compared"] = any(ok is True for _label, ok, _detail in host_checks)


def verify_file_entry(artifact_id, entry, meta, meter, args):
    rec = _record(artifact_id, entry)
    url = entry["source_url"]
    hf = _hf_parts(url)
    host_checks = []
    expected_host = {}  # what the host says about THIS file
    if hf:
        info = meta.hf(hf[0], hf[1])
        if "__error__" in info:
            rec["status"], rec["notes"] = "ERROR", [f"HF API: {info['__error__']}"]
            return rec
        file_info = info["files"].get(hf[2])
        if file_info is None:
            rec["status"], rec["notes"] = "MISMATCH", [f"{hf[2]} is not listed by the host at revision {hf[1]}"]
            return rec
        expected_host = file_info
        host_checks.append(
            ("hf revision resolves to the pinned commit", info["sha"] == hf[1], f"host sha {info['sha']}")
        )
    if "alphamissense" in artifact_id:
        generation = entry["provenance"]["pinned_reference"]["identifier"]
        name = re.search(r"/dm_alphamissense/([^?]+)", url)[1]
        info = meta.gcs("dm_alphamissense", name, generation)
        if "__error__" in info:
            rec["status"], rec["notes"] = "ERROR", [f"GCS API: {info['__error__']}"]
            return rec
        expected_host = {"gcs_md5": info["md5_hex"], "size": info["size"]}
    if artifact_id.startswith("cran:"):
        ident = entry["provenance"]["pinned_reference"]["identifier"]
        md5s = meta.cran_md5s()
        expected_host = {"cran_md5": md5s.get(ident) if "__error__" not in md5s else None}
        if "__error__" in md5s:
            host_checks.append(("CRAN PACKAGES index reachable", None, md5s["__error__"]))
        elif ident not in md5s:
            host_checks.append(
                (
                    "package version is the CURRENT CRAN version",
                    None,
                    f"{ident} not in PACKAGES (superseded: it moved to the Archive)",
                )
            )
    if "sourceforge.net" in url:
        listing = meta.sourceforge("splicing-prediction-pipeline", "transcriptome")
        file_name = re.search(r"/(transcriptome_[^/]+\.RData)/download", url)[1]
        expected_host = (
            {"sf_sha256": (listing.get(file_name) or {}).get("sha256")} if "__error__" not in listing else {}
        )
        if "__error__" in listing:
            host_checks.append(("SourceForge listing reachable", None, listing["__error__"]))

    large = entry["size_bytes"] > args.large_bytes and not args.include_large
    if large or args.no_download:
        rec["status"] = "NOT_REHASHED"
        reason = "size above --large-bytes without --include-large" if large else "--no-download"
        rec["notes"].append(f"bytes NOT downloaded ({reason}); host metadata and Range probes only")
        if expected_host.get("lfs_sha256"):
            host_checks.append(
                (
                    "host LFS sha256 equals the pin",
                    expected_host["lfs_sha256"] == entry["sha256"],
                    expected_host["lfs_sha256"],
                )
            )
        if expected_host.get("size") is not None:
            host_checks.append(
                ("host size equals the pin", expected_host["size"] == entry["size_bytes"], expected_host["size"])
            )
        if "gcs_md5" in expected_host and entry.get("md5"):
            host_checks.append(
                (
                    "host GCS md5Hash equals the manifest md5",
                    expected_host["gcs_md5"] == entry["md5"],
                    expected_host["gcs_md5"],
                )
            )
        if expected_host.get("cran_md5") and entry.get("md5"):
            host_checks.append(
                (
                    "host CRAN MD5sum equals the manifest md5",
                    expected_host["cran_md5"] == entry["md5"],
                    expected_host["cran_md5"],
                )
            )
        if expected_host.get("sf_sha256"):
            host_checks.append(
                (
                    "host SourceForge sha256 equals the pin",
                    expected_host["sf_sha256"] == entry["sha256"],
                    expected_host["sf_sha256"],
                )
            )
        if expected_host.get("blob_id") and not expected_host.get("lfs_sha256"):
            host_checks.append(
                ("host git blob id recorded (cannot be compared without the bytes)", None, expected_host["blob_id"])
            )
        probe = range_probe(url, entry["size_bytes"])
        host_checks.append(("Range probes: Content-Range total equals the pin", probe["total_equals_pin"], probe))
        rec["host_checks"] = [{"check": a, "agrees": b, "detail": c} for a, b, c in host_checks]
        if any(c["agrees"] is False for c in rec["host_checks"]):
            rec["status"] = "HOST_DISAGREES"
        return rec

    try:
        digest = stream_digests(
            url, meter, git_blob_size=entry["size_bytes"] if hf and not expected_host.get("lfs_sha256") else None
        )
    except Exception as error:  # noqa: BLE001
        rec["status"], rec["notes"] = "ERROR", [f"download: {type(error).__name__}: {error}"]
        return rec
    rec["served_from"] = digest["final_host"]
    if expected_host.get("lfs_sha256"):
        host_checks.append(
            (
                "host LFS sha256 equals computed",
                expected_host["lfs_sha256"] == digest["sha256"],
                expected_host["lfs_sha256"],
            )
        )
    if expected_host.get("blob_id") and not expected_host.get("lfs_sha256"):
        host_checks.append(
            (
                "host git blob id equals computed blob sha1",
                expected_host["blob_id"] == digest["git_blob_sha1"],
                expected_host["blob_id"],
            )
        )
    if "gcs_md5" in expected_host:
        host_checks.append(
            ("GCS md5Hash equals computed md5", expected_host["gcs_md5"] == digest["md5"], expected_host["gcs_md5"])
        )
    if "cran_md5" in expected_host and expected_host["cran_md5"]:
        host_checks.append(
            ("CRAN MD5sum equals computed md5", expected_host["cran_md5"] == digest["md5"], expected_host["cran_md5"])
        )
    if "sf_sha256" in expected_host and expected_host["sf_sha256"]:
        host_checks.append(
            (
                "SourceForge listing sha256 equals computed",
                expected_host["sf_sha256"] == digest["sha256"],
                expected_host["sf_sha256"],
            )
        )
    if entry.get("md5"):
        host_checks.append(("manifest md5 equals computed md5", entry["md5"] == digest["md5"], entry["md5"]))
    second = (entry.get("provenance") or {}).get("second_host_crosscheck")
    if (
        second and "zenodo.org/api/records/" in second["source"]
    ):  # AlphaMissense: the same file as Zenodo record 10813168 (metadata md5)
        record = re.search(r"/records/(\d+)/files/([^/]+)/content", second["source"])
        files = meta.zenodo(record[1])
        listed = files.get(record[2]) if "__error__" not in files else None
        host_checks.append(
            (
                "second host (Zenodo) md5 equals computed md5",
                None if listed is None else listed["checksum"] == f"md5:{digest['md5']}",
                listed and listed["checksum"],
            )
        )
    elif (
        second and entry["size_bytes"] <= 50_000_000
    ):  # CRAN: the same tarball from the Debian archive (small: downloaded and hashed)
        try:
            other = stream_digests(second["source"], meter)
            host_checks.append(
                (
                    "second host (Debian archive) sha256 equals computed sha256",
                    other["sha256"] == digest["sha256"],
                    other["sha256"],
                )
            )
        except Exception as error:  # noqa: BLE001
            host_checks.append(("second host (Debian archive) reachable", None, f"{type(error).__name__}: {error}"))
    if not host_checks:
        rec["notes"].append(
            "no digest published by the host for this file: the only comparison is computed-vs-pin (same-host or trust-on-first-use evidence)"
        )
    _finish(rec, digest["sha256"], digest["size"], host_checks)
    return rec


def verify_splicebert(manifest, meta, meter, args):
    """The Zenodo archive and its 18 members: one streamed pass through the tar, nothing written."""
    archive_id = "splicebert.archive.models.tar.gz"
    archive = manifest["artifacts"][archive_id]
    members = {
        v["archive_member"]: (k, v) for k, v in manifest["artifacts"].items() if v.get("extracted_from") == archive_id
    }
    results = []
    rec = _record(archive_id, archive)
    zen = meta.zenodo("7995778").get("models.tar.gz")
    if args.no_download or archive["size_bytes"] > args.large_bytes and not args.include_large:
        rec["status"], rec["notes"] = "NOT_REHASHED", ["archive not downloaded"]
        return [rec] + [
            dict(_record(k, v), status="NOT_REHASHED", notes=["member of an archive that was not downloaded"])
            for k, v in members.values()
        ]
    sha256, md5 = hashlib.sha256(), hashlib.md5()
    size = 0
    unsafe, extra_members, member_results = [], [], {}

    class Tee:
        def __init__(self, raw):
            self.raw = raw

        def read(self, n=-1):
            data = self.raw.read(n)
            sha256.update(data)
            md5.update(data)
            nonlocal size
            size += len(data)
            meter.add(len(data))
            return data

    try:
        with _open(archive["source_url"], timeout=300) as response:
            tee = Tee(response)
            with tarfile.open(fileobj=tee, mode="r|gz") as tar:
                for member in tar:
                    name = member.name
                    if name.startswith("/") or ".." in name.split("/") or member.issym() or member.islnk():
                        unsafe.append(name)
                    if not member.isfile():
                        continue
                    data = tar.extractfile(member).read()
                    if name in members:
                        member_results[name] = (hashlib.sha256(data).hexdigest(), len(data))
                    else:
                        extra_members.append(name)
            while tee.read(CHUNK):  # drain the rest so the archive digest covers every byte
                pass
    except Exception as error:  # noqa: BLE001
        rec["status"], rec["notes"] = "ERROR", [f"download/parse: {type(error).__name__}: {error}"]
        return [rec]
    checks = []
    if zen:
        checks.append(("Zenodo md5 equals computed md5", zen["checksum"] == f"md5:{md5.hexdigest()}", zen["checksum"]))
        checks.append(("Zenodo size equals computed size", zen["size"] == size, zen["size"]))
    if unsafe:
        checks.append(("archive has no unsafe member names", False, unsafe[:5]))
    _finish(rec, sha256.hexdigest(), size, checks)
    results.append(rec)
    for name, (artifact_id, entry) in members.items():
        member_rec = _record(artifact_id, entry, archive_member=name)
        if name not in member_results:
            member_rec["status"], member_rec["notes"] = "MISMATCH", ["member not found in the archive"]
        else:
            _finish(member_rec, member_results[name][0], member_results[name][1], [])
            member_rec["notes"].append(
                "no per-member digest is published by any host: member digests are covered by the archive digest only"
            )
        results.append(member_rec)
    if extra_members:
        results[0]["notes"].append(f"archive members not in the manifest: {extra_members[:5]}")
    return results


def verify_mmsplice(manifest, meta, meter, args):
    """The mmsplice wheel (PyPI) and its six members."""
    entries = {k: v for k, v in manifest["artifacts"].items() if v["kind"] == "package_file"}
    first = next(iter(entries.values()))
    reference = first["provenance"]["pinned_reference"]
    wheel_name, version = reference["wheel_filename"], reference["version"]
    files = meta.pypi("mmsplice", version)
    if "__error__" in files:
        return [dict(_record(k, v), status="ERROR", notes=[files["__error__"]]) for k, v in entries.items()]
    info = files.get(wheel_name)
    if args.no_download or not info:
        return [dict(_record(k, v), status="NOT_REHASHED", notes=["wheel not downloaded"]) for k, v in entries.items()]
    sha = hashlib.sha256()
    buf = io.BytesIO()
    with _open(info["url"], timeout=300) as response:
        for chunk in iter(lambda: response.read(CHUNK), b""):
            sha.update(chunk)
            buf.write(chunk)
            meter.add(len(chunk))
    wheel_ok = sha.hexdigest() == info["sha256"] == reference["identifier"]
    out = []
    with zipfile.ZipFile(buf) as wheel:
        for artifact_id, entry in entries.items():
            rec = _record(artifact_id, entry, package_member=entry["package_member"])
            try:
                data = wheel.read(entry["package_member"])
            except KeyError:
                rec["status"], rec["notes"] = "MISMATCH", ["member not in the wheel"]
                out.append(rec)
                continue
            _finish(
                rec,
                hashlib.sha256(data).hexdigest(),
                len(data),
                [
                    (
                        "wheel sha256 == PyPI sha256 == pinned wheel hash",
                        wheel_ok,
                        {"computed": sha.hexdigest(), "pypi": info["sha256"], "pinned": reference["identifier"]},
                    )
                ],
            )
            out.append(rec)
    return out


def verify_spliceformer_second_source(manifest, meta, meter, args, results_by_id):
    """Category-2 cross-check: the same ten checkpoints inside the Zenodo 14019451 zip (a different host from the GitHub raw files)."""
    ids = sorted(k for k in manifest["artifacts"] if k.startswith("spliceformer."))
    zen = meta.zenodo("14019451")
    if args.no_download or "__error__" in zen:
        return
    key, info = next(iter(zen.items()))
    buf = io.BytesIO()
    md5 = hashlib.md5()
    with _open(info["url"], timeout=300) as response:
        for chunk in iter(lambda: response.read(CHUNK), b""):
            buf.write(chunk)
            md5.update(chunk)
            meter.add(len(chunk))
    zip_ok = f"md5:{md5.hexdigest()}" == info["checksum"]
    with zipfile.ZipFile(buf) as archive:
        names = {n.split("/")[-1]: n for n in archive.namelist()}
        for artifact_id in ids:
            rec = results_by_id.get(artifact_id)
            leaf = artifact_id.split(".", 1)[1]
            if rec is None or leaf not in names:
                continue
            same = hashlib.sha256(archive.read(names[leaf])).hexdigest() == manifest["artifacts"][artifact_id]["sha256"]
            rec.setdefault("host_checks", []).append(
                {
                    "check": "second host (Zenodo 14019451 zip member) sha256 equals the pin",
                    "agrees": same and zip_ok,
                    "detail": {"zip_md5_equals_zenodo": zip_ok},
                }
            )
            rec["independent_host_digest_compared"] = True
            if not (same and zip_ok) and rec["status"] == "MATCH":
                rec["status"] = "HOST_DISAGREES"


# ------------------------------------------------------------------------------------------------------------------------ driver


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", required=True, help="path to geper/pipeline/models/checkpoint_manifest.json")
    parser.add_argument("--report", help="write the JSON report here")
    parser.add_argument("--only", help="regular expression: only artefact ids that match")
    parser.add_argument(
        "--large-bytes",
        type=int,
        default=1_500_000_000,
        help="files above this are not downloaded unless --include-large (default 1.5 GB)",
    )
    parser.add_argument(
        "--include-large",
        action="store_true",
        help="also download and hash the files above --large-bytes (ESM-2 2.6 GB, Evo 2 13 GB)",
    )
    parser.add_argument("--no-download", action="store_true", help="host metadata and Range probes only (fast, weaker)")
    parser.add_argument(
        "--max-download-gb",
        type=float,
        default=12.0,
        help="abort when more than this many GB were downloaded (0 = no limit)",
    )
    parser.add_argument(
        "--allow-not-rehashed", action="store_true", help="exit 0 even when some artefacts are NOT_REHASHED"
    )
    args = parser.parse_args(argv)

    raw = open(args.manifest, "rb").read()
    manifest = json.loads(raw)
    if manifest.get("schema_version") != _MANIFEST_SCHEMA:
        print(f"unsupported manifest schema_version {manifest.get('schema_version')!r}", file=sys.stderr)
        return 2
    selector = re.compile(args.only) if args.only else None
    meter = Meter(int(args.max_download_gb * 1e9))
    meta = HostMeta()
    results = []
    started = time.time()
    artifacts = manifest["artifacts"]

    def selected(artifact_id):
        return selector is None or selector.search(artifact_id)

    done = set()
    # archive and wheel families are handled as groups (one download covers many members)
    if any(selected(k) for k in artifacts if k.startswith("splicebert.")):
        group = verify_splicebert(manifest, meta, meter, args)
        results += [r for r in group if selected(r["artifact_id"])]
        done |= {r["artifact_id"] for r in group}
    if any(selected(k) for k in artifacts if k.startswith("mmsplice.")):
        group = verify_mmsplice(manifest, meta, meter, args)
        results += [r for r in group if selected(r["artifact_id"])]
        done |= {r["artifact_id"] for r in group}
    for artifact_id, entry in artifacts.items():
        if artifact_id in done or not selected(artifact_id):
            continue
        print(f"[{len(results) + 1}] {artifact_id} ({entry['size_bytes']} bytes) ...", file=sys.stderr, flush=True)
        try:
            results.append(verify_file_entry(artifact_id, entry, meta, meter, args))
        except Exception as error:  # noqa: BLE001
            rec = _record(artifact_id, entry)
            rec["status"], rec["notes"] = "ERROR", [f"{type(error).__name__}: {error}"]
            results.append(rec)
    if any(r["artifact_id"].startswith("spliceformer.") for r in results):
        verify_spliceformer_second_source(manifest, meta, meter, args, {r["artifact_id"]: r for r in results})

    counts = {}
    for rec in results:
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    summary = {
        "script": "scripts/pipe12_rederive_manifest.py",
        "script_version": SCRIPT_VERSION,
        "run_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seconds": round(time.time() - started),
        "manifest_file": args.manifest,
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "manifest_artifact_count": len(artifacts),
        "artifacts_checked": len(results),
        "downloaded_bytes": meter.total,
        "counts": counts,
        "with_independent_host_digest": sum(1 for r in results if r.get("independent_host_digest_compared")),
        "options": {k: getattr(args, k) for k in ("only", "large_bytes", "include_large", "no_download")},
    }
    report = {"summary": summary, "artifacts": results}
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1)
    print(json.dumps(summary, indent=1))
    for rec in results:
        if rec["status"] != "MATCH":
            print(f"{rec['status']:15s} {rec['artifact_id']}  {rec.get('notes') or ''}")
    bad = [r for r in results if r["status"] in ("MISMATCH", "HOST_DISAGREES", "ERROR")]
    not_rehashed = [r for r in results if r["status"] == "NOT_REHASHED"]
    if bad or (not_rehashed and not args.allow_not_rehashed):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
