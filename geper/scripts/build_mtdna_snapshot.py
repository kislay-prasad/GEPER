#!/usr/bin/env python3
"""Build the local mtDNA population snapshot from gnomAD's own chrM sites VCF (GRCh38, v3.1).

    python scripts/build_mtdna_snapshot.py OUT_DIR [--vcf LOCAL.vcf.bgz]

Downloads (or reads --vcf), verifies the file against the pinned SHA-256 below (a changed upstream file is refused, not silently re-pinned), and writes
OUT_DIR/gnomad_v3.1_chrM_snapshot.tsv.gz. The output is a generated artefact: do NOT commit it. Point GEPER_MTDNA_GNOMAD_SNAPSHOT at it.
gnomAD primary data is CC0 1.0 (geper/DATA_SOURCE_LICENSE_AUDIT.md).
"""

import gzip
import hashlib
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.mtdna.population import build_snapshot_text, parse_gnomad_chrm_vcf_record  # noqa: E402

URL = "https://storage.googleapis.com/gcp-public-data--gnomad/release/3.1/vcf/genomes/gnomad.genomes.v3.1.sites.chrM.vcf.bgz"
SHA256 = "507e4a1fab8c8d2dfb5d77239b0fb31e3db92634519f1d6cd9b9ff38df181f99"  # file last modified 2022-06-07, 5,150,029 bytes
RELEASE = "gnomAD v3.1 (chrM sites VCF, 2022-06-07)"


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    out_dir = Path(argv[0])
    out_dir.mkdir(parents=True, exist_ok=True)
    if "--vcf" in argv:
        src = Path(argv[argv.index("--vcf") + 1])
        data = src.read_bytes()
    else:
        with urllib.request.urlopen(URL, timeout=180) as r:  # noqa: S310 - fixed https URL
            data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != SHA256:
        raise SystemExit(f"refusing to build: source SHA-256 {got} != pinned {SHA256} (upstream file changed or download corrupt)")
    rows, skipped = [], 0
    for raw in gzip.decompress(data).decode("utf-8").splitlines():
        if raw.startswith("#") or not raw.strip():
            continue
        rec = parse_gnomad_chrm_vcf_record(raw)
        if rec is None:
            skipped += 1
        else:
            rows.append(rec)
    text = build_snapshot_text(rows, source_url=URL, source_sha256=got, release=RELEASE)
    target = out_dir / "gnomad_v3.1_chrM_snapshot.tsv.gz"
    with gzip.open(target, "wt", encoding="utf-8") as fh:
        fh.write(text)
    print(f"{target}: {len(rows)} rows, {skipped} records skipped (non-SNV / multi-allelic / unparseable)")


if __name__ == "__main__":
    main(sys.argv[1:])
