"""
Deterministic minimiser for the C3 GRCh37 capture (documentation + reproducibility artefact; not a test).

    python3 minimize_capture.py --geper-root <repo>/geper --original <capture_log.jsonl> --out <dir>

Reads the ORIGINAL capture (22 real responses, kept outside the repository, never modified) and writes two files into
--out: `capture_minimized.jsonl.gz` (the fixture) and `minimization_summary.json` (hashes and sizes of the original and the
minimised capture, the kept and omitted records, and the efetch reduction). It does NOT write `provenance.json`: the shipped
`provenance.json` was assembled once from this script's `minimization_summary.json` plus the retrieval metadata, external
data stamps and privacy-check results recorded at capture time, and was then edited by hand twice (the wording of the e-mail
note; the corrected original `Citation` element count). Without the original capture (not in the repository) this script
cannot be re-run, so the repository can only check the shipped fixture against its pinned hashes, not regenerate it. Procedure:

1. Records that no test or engine path reads are left out, their URL/status/size/SHA-256 stay listed in provenance.json:
   `/info/ping` (x2), `/info/assembly/homo_sapiens`, ClinVar `einfo`.
2. Per record, the wrapper keeps captured_at, method, url, params, status, content_type, body_sha256, body_bytes and body;
   `elapsed_s` and `final_url` are dropped (redundant timing/URL metadata).
3. Every body is kept byte for byte EXCEPT the ClinVar `efetch` VCV XML, which is reduced to exactly what the only code that
   reads it consumes (`utils.ncbi_eutils.parse_vcv_submitters`, called from `ClinVarClient._fetch_submitters` and
   `ClinVarCodonLookup._fetch_submitters`): per `VariationArchive` (all 26 kept, all attributes verbatim) the path
   `ClassifiedRecord/ClinicalAssertionList/ClinicalAssertion` (attributes verbatim) with its `ClinVarAccession` child
   (attributes verbatim: Accession, Version, Type, OrgID, SubmitterName, ...). Everything else is removed: submitter
   free-text `Comment` elements, `Classification` blocks, `ClinVarSubmissionID`, `SubmissionNameList`, observations,
   citations, traits, alleles, HGVS expressions, `RCVList`, `Classifications`, `TraitMappingList`, `DeletedSCVList`,
   `RecordStatus`, `Species`.
4. Safety checks (the script stops on any failure): the original XML has ClinicalAssertion elements only under
   ClassifiedRecord/ClinicalAssertionList; `parse_vcv_submitters(minimised) == parse_vcv_submitters(original)`; the minimised
   XML has no `Comment`/`Citation` element and no `@`.
5. The output is gzip level 9, mtime 0, empty filename. Its CONTENT is fully determined by the procedure; its compressed
   bytes depend on the zlib implementation (e.g. zlib-ng produces different deflate output), so a re-run elsewhere can give
   a file with a different SHA-256 but the same decompressed SHA-256.
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

DROP_URL_PARTS = ("/info/ping", "/info/assembly/", "einfo.fcgi")
WRAPPER_KEEP = ("captured_at", "method", "url", "params", "status", "content_type")
PROLOG = '<?xml version="1.0" encoding="UTF-8" ?>\n'


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def attrs(element):
    return "".join(f" {k}={quoteattr(v)}" for k, v in element.attrib.items())


def minimize_vcv_xml(xml_text):
    root = ET.fromstring(xml_text)
    out = [PROLOG, "<ClinVarResult-Set>"]
    for archive in root.findall("VariationArchive"):
        found = list(archive.iter("ClinicalAssertion"))
        under = [a for a in archive.findall("ClassifiedRecord/ClinicalAssertionList/ClinicalAssertion")]
        if len(found) != len(under):
            raise SystemExit("STOP: ClinicalAssertion elements exist outside ClassifiedRecord/ClinicalAssertionList")
        out.append(f"<VariationArchive{attrs(archive)}>")
        if under:
            out.append("<ClassifiedRecord><ClinicalAssertionList>")
            for assertion in under:
                accession = assertion.find("ClinVarAccession")
                if accession is None:
                    raise SystemExit("STOP: a ClinicalAssertion without ClinVarAccession")
                out.append(
                    f"<ClinicalAssertion{attrs(assertion)}><ClinVarAccession{attrs(accession)}/></ClinicalAssertion>"
                )
            out.append("</ClinicalAssertionList></ClassifiedRecord>")
        out.append("</VariationArchive>")
    out.append("</ClinVarResult-Set>")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--geper-root", required=True)
    ap.add_argument("--original", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    sys.path.insert(0, a.geper_root)
    from utils.ncbi_eutils import parse_vcv_submitters

    with open(a.original, "rb") as fh:
        original_bytes = fh.read()
    records = [json.loads(line) for line in original_bytes.decode("utf-8").splitlines()]
    kept, omitted, efetch_info = [], [], None
    for rec in records:
        if any(part in rec["url"] for part in DROP_URL_PARTS):
            omitted.append({k: rec[k] for k in ("captured_at", "url", "params", "status", "body_bytes", "body_sha256")})
            continue
        new = {k: rec[k] for k in WRAPPER_KEEP}
        body = rec["body"]
        if "efetch.fcgi" in rec["url"]:
            small = minimize_vcv_xml(body)
            before, after = parse_vcv_submitters(body), parse_vcv_submitters(small)
            if before != after:
                raise SystemExit("STOP: parse_vcv_submitters differs after minimisation")
            if "<Comment" in small or "<Citation" in small or "@" in small:
                raise SystemExit("STOP: free text or an address survived minimisation")
            parsed = json.dumps(before, sort_keys=True)
            efetch_info = {
                "original_body_sha256": rec["body_sha256"],
                "original_body_bytes": rec["body_bytes"],
                "minimised_body_sha256": sha(small),
                "minimised_body_bytes": len(small.encode("utf-8")),
                "variation_archives": len(before),
                "clinical_assertions": sum(len(v) for v in before.values()),
                "parse_vcv_submitters_result_sha256": sha(parsed),
            }
            new["minimization"] = {
                k: efetch_info[k]
                for k in ("original_body_sha256", "original_body_bytes", "parse_vcv_submitters_result_sha256")
            }
            body = small
        new["body_sha256"], new["body_bytes"], new["body"] = sha(body), len(body.encode("utf-8")), body
        kept.append(new)
    raw = ("\n".join(json.dumps(r) for r in kept) + "\n").encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=9, mtime=0) as g:
        g.write(raw)
    gz = buf.getvalue()
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "capture_minimized.jsonl.gz"), "wb") as fh:
        fh.write(gz)
    summary = {
        "original_capture_sha256": hashlib.sha256(original_bytes).hexdigest(),
        "original_capture_bytes": len(original_bytes),
        "minimized_fixture_sha256": hashlib.sha256(gz).hexdigest(),
        "minimized_fixture_bytes": len(gz),
        "minimized_uncompressed_sha256": hashlib.sha256(raw).hexdigest(),
        "minimized_uncompressed_bytes": len(raw),
        "kept_records": [
            {k: r[k] for k in ("captured_at", "url", "params", "status", "body_bytes", "body_sha256")} for r in kept
        ],
        "omitted_records": omitted,
        "efetch": efetch_info,
    }
    with open(os.path.join(a.out, "minimization_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("kept_records", "omitted_records")}, indent=1))


if __name__ == "__main__":
    main()
