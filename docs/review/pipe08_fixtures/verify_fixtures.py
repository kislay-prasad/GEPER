"""
PIPE-08 fixture verification (read-only; nothing in the repository is modified).

Run from the repository root with the geper dependencies installed:

    python docs/review/pipe08_fixtures/verify_fixtures.py

It loads `captured_records.json` (public dbSNP esummary records and Ensembl GRCh37/GRCh38 mappings for ten well-known rsIDs,
captured read-only with their SHA-256) and prints, per record:

  1. CROSS-CHECK. dbSNP's `chrpos_prev_assm` (the GRCh37 position), the GRCh37 HGVS in dbSNP's own docsum, and Ensembl's GRCh37
     mapping start are three independent representations. They must agree for the fixture to count as verified.
  2. BASELINE A. The repository's CURRENT `DbSNPClient._variant_match` with the GRCh38 VCF-style query: how often it attributes
     the rsID today on GRCh38.
  3. BASELINE B. The same CURRENT function with the GRCh37 VCF-style query (what a GRCh37 run holds): the defect.
  4. PROPOSED C. The proposed GRCh37 rule (compare against `chrpos_prev_assm`) on the GRCh37 query.
  5. NEGATIVE CONTROLS. The proposed rule must refuse a wrong alt allele, a position off by one, and a GRCh38 query on the GRCh37 rule.

Exit status 0 only if every cross-check holds, the proposed rule attributes every GRCh37 fixture query that the current rule
attributes on GRCh38, and every negative control is refused.
"""

import json
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "geper"))

from database.dbsnp_client import DbSNPClient  # noqa: E402
from pipeline.variant_normalization import bare_spdi  # noqa: E402

FIXTURES = pathlib.Path(__file__).with_name("captured_records.json")


def parse_vcf(text: str):
    chrom, pos, ref, alt = text.split("-", 3)
    return types.SimpleNamespace(chrom=chrom, pos=int(pos), ref=ref, alt=alt)


def proposed_match(entry, variant):
    """The proposed GRCh37 rule: the SPDI alleles, placed at dbSNP's own previous-assembly position, compared in bare form."""
    prev = entry.get("chrpos_prev_assm")
    spdi_field = entry.get("spdi")
    if not prev or not spdi_field or ":" not in str(prev):
        return None  # cannot check: report that, never 'position_only'
    prev_pos = int(str(prev).split(":")[1])
    query = bare_spdi(variant.pos, variant.ref.upper(), variant.alt.upper())
    checked = False
    for spdi in str(spdi_field).split(","):
        parts = spdi.strip().split(":", 3)
        if len(parts) != 4:
            continue
        checked = True
        if bare_spdi(prev_pos, parts[2].upper(), parts[3].upper()) == query:
            return True
    return False if checked else None


def main() -> int:
    data = json.loads(FIXTURES.read_text(encoding="utf-8"))
    failures = []
    known_limits = []
    totals = {"A": [0, 0], "B": [0, 0], "C": [0, 0]}
    print(f"captured {data['captured_at_utc']}; {len(data['records'])} records\n")
    header = f"{'rsID':<13}{'class':<7}{'cross-check':<13}{'A GRCh38 now':<14}{'B GRCh37 now':<14}{'C GRCh37 proposed':<19}{'neg ctrls refused'}"
    print(header)
    print("-" * len(header))
    for rec in data["records"]:
        rs = rec["rsid"]
        entry = rec["dbsnp_esummary_subset"]
        prev_pos = int(entry["chrpos_prev_assm"].split(":")[1])
        ens37 = rec["ensembl_grch37_mappings"][0]
        # cross-check: dbSNP previous-assembly position == Ensembl GRCh37 mapping start; and it appears in dbSNP's own GRCh37 HGVS
        cross = prev_pos == ens37["start"]
        grch37_hgvs = [
            h
            for h in rec["dbsnp_docsum_hgvs"]
            if "NC_0000" in h and h.split(":")[0].endswith((".9", ".10", ".11", ".12", ".13"))
        ]
        in_hgvs = any(str(prev_pos) in h or str(ens37["end"]) in h for h in grch37_hgvs)
        v38 = [parse_vcf(s) for s in rec["variant_recoder"]["GRCh38"]["vcf_strings"] if not s.startswith("LRG")]
        v37 = [parse_vcf(s) for s in rec["variant_recoder"]["GRCh37"]["vcf_strings"] if not s.startswith("LRG")]
        a = [DbSNPClient._variant_match(entry, v) for v in v38]
        b = [DbSNPClient._variant_match(entry, v) for v in v37]
        c = [proposed_match(entry, v) for v in v37]
        neg = []
        known_alts = {part.split(":", 3)[3].upper() for part in str(entry["spdi"]).split(",") if part.count(":") >= 3}
        for v in v37:
            # an alt that is NOT one of the rsID's alleles: for a single-base alt, a base that is neither the ref nor any listed
            # alt (multi-allelic rsIDs list several, so a fixed substitute could be a real allele); otherwise the alt plus a base
            if len(v.alt) == 1 and len(v.ref) == 1:
                unused = next((b for b in "ACGT" if b != v.ref.upper() and b not in known_alts), None)
                # a tri-allelic site (ref plus three alts) has no unused base: use a longer, non-matching alt instead
                wrong = unused if unused else v.alt + "A"
            else:
                wrong = v.alt + "A"
            wrong_alt = types.SimpleNamespace(**{**vars(v), "alt": wrong})
            off_by_one = types.SimpleNamespace(**{**vars(v), "pos": v.pos + 1})
            neg.append(proposed_match(entry, wrong_alt) is not True and proposed_match(entry, off_by_one) is not True)
        neg += [proposed_match(entry, v) is not True for v in v38]  # a GRCh38 query on the GRCh37 rule
        # a row that compares nothing must FAIL, never pass: no GRCh37 or GRCh38 query means the capture is incomplete
        if not v37 or not v38:
            failures.append(
                f"{rs}: no VCF-style queries captured (GRCh37: {len(v37)}, GRCh38: {len(v38)}); the check would be vacuous"
            )
        ok_cross = cross and in_hgvs
        # PARITY, not perfection: the proposed GRCh37 rule must attribute at least what the CURRENT rule already attributes on
        # GRCh38 for the same record. A record the current rule cannot attribute even on GRCh38 (a duplication inside a
        # homopolymer run written right-aligned by the capture source: rs80357906) is a pre-existing comparator limit that this
        # proposal neither introduces nor claims to fix; it is listed, not hidden.
        ok_c = sum(x is True for x in c) >= sum(x is True for x in a)
        if sum(a) == 0 and not any(x is True for x in a):
            known_limits.append(rs)
        ok_neg = all(neg)
        for key, results in (("A", a), ("B", b), ("C", c)):
            totals[key][0] += sum(x is True for x in results)
            totals[key][1] += len(results)
        print(
            f"{rs:<13}{entry['snp_class']:<7}{'agree' if ok_cross else 'DISAGREE':<13}{sum(x is True for x in a)}/{len(a):<12}{sum(x is True for x in b)}/{len(b):<12}{sum(x is True for x in c)}/{len(c):<17}{'yes' if ok_neg else 'NO'}"
        )
        if not ok_cross:
            failures.append(f"{rs}: cross-check disagrees (prev {prev_pos}, ensembl {ens37['start']})")
        if not ok_c:
            failures.append(f"{rs}: proposed rule did not attribute every GRCh37 query {c}")
        if not ok_neg:
            failures.append(f"{rs}: a negative control was NOT refused")
    print()
    print(
        "TOTALS (queries attributed / queries): "
        f"A GRCh38 current {totals['A'][0]}/{totals['A'][1]}, B GRCh37 current {totals['B'][0]}/{totals['B'][1]}, "
        f"C GRCh37 proposed {totals['C'][0]}/{totals['C'][1]}"
    )
    if known_limits:
        print(f"known pre-existing comparator limit (not attributed on GRCh38 either): {', '.join(known_limits)}")
    print("\n".join(failures) if failures else "ALL FIXTURE CHECKS HOLD")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
