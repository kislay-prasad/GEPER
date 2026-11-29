# b6_pipe08_comparison: tools and raw outputs behind `B6_CLINICAL_DECISION_REGISTER.md` (and two outputs for `B5_LEGAL_PRIVACY_DECISION_REGISTER.md`)

Created 2026-11-29 by worker W7 (closure mission). **New files only; no existing file was changed to create them.** Nothing here changes a default, a flag, an ACMG rule or a protected file.
**None of this is an approval or a clinical conclusion.** Every comparison runs the PIPE-08 flag (`GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`) **in its own process**: the OFF arm has the variable unset, the ON arm has it set to `1` for that process only.
The scripts never set, patch or read the variable themselves.

| Script | What it does | Needs |
|---|---|---|
| `proc_run.py OUT.json` | one arm: replays the 66 recorded NCBI responses of `docs/review/pipe08_fixtures/` through the real `DbSNPClient`, `ClinVarClient` and `InterpretationEngine`; writes rsID, ClinVar, every ACMG criterion, confidence and priority per query | the repository's Python environment; no network |
| `proc_diff.py OFF.json ON.json` | compares the two arms (criteria, classification, deltas, labels, categories) | none |
| `profile_sweep.py` | enumerates 1,440 synthetic evidence profiles through the real `ConfidenceEngine` / `PrioritizationEngine`; counts label and category crossings caused by dbSNP `position_only` to `matched` (an enumeration, **not** a patient prevalence) | the repository's Python environment |
| `live_run.py OUTDIR LIST.txt` | one arm: runs the **real** `GeperPipeline` on GRCh37 (or GRCh38 with `W7_ASSEMBLY=GRCh38`) with the network live; `LIST.txt` has one `chrom-pos-ref-alt` per line; model weights are stubbed out except those named in `W7_KEEP_MODELS` | a temporary venv with CPU torch 2.7.1 and the repository's requirements; network |
| `parity_diff.py G37_OFF G37_ON G38_DIR` | GRCh38 parity control: pairs the GRCh37 arms with a GRCh38 run of the same variants (`W7_ASSEMBLY=GRCh38 live_run.py ...`) by (rsID, variant type, alt) and compares confidence and labels | none |
| `fullrun_diff.py OFF_DIR ON_DIR` | compares two `OUTDIR/run/geper_results.json` per variant (rsID, every criterion, labels, categories, other stages with timestamps scrubbed) | none |

Reproduce (from the repository root, repository venv):
```
env -u GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH PYTHONPATH=. python docs/review/b6_pipe08_comparison/proc_run.py /tmp/arm_off.json
GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=1       PYTHONPATH=. python docs/review/b6_pipe08_comparison/proc_run.py /tmp/arm_on.json
python docs/review/b6_pipe08_comparison/proc_diff.py /tmp/arm_off.json /tmp/arm_on.json
PYTHONPATH=. python docs/review/b6_pipe08_comparison/profile_sweep.py
```
Live full-engine arms (temporary venv; delete it afterwards):
```
python -m venv /tmp/venv && /tmp/venv/bin/pip install torch==2.7.1 torchvision==0.22.1 torchaudio==2.7.1 --index-url https://download.pytorch.org/whl/cpu
/tmp/venv/bin/pip install "transformers==4.56.2" einops==0.8.1 omegaconf==2.3.1 "biopython>=1.83" requests numpy pandas tqdm safetensors pyyaml "pydantic>=2,<3" reportlab Pillow pypdf accelerate cryptography
# optional, real AlphaMissense (622,293,310 bytes; SHA-256 4404a165...569 = the manifest pin): download AlphaMissense_hg19.tsv.gz, then  tabix -s 1 -b 2 -e 2 -f -S 3 AlphaMissense_hg19.tsv.gz
PYTHONPATH=. /tmp/venv/bin/python docs/review/b6_pipe08_comparison/live_run.py /tmp/live_off list.txt      # OFF arm: variable unset
GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=1 PYTHONPATH=. /tmp/venv/bin/python docs/review/b6_pipe08_comparison/live_run.py /tmp/live_on list.txt
python docs/review/b6_pipe08_comparison/fullrun_diff.py /tmp/live_off /tmp/live_on
# with AlphaMissense and HyenaDNA real: GEPER_ALPHAMISSENSE_HG19_LOCAL=/path/AlphaMissense_hg19.tsv.gz W7_KEEP_MODELS=alphamissense,hyenadna
```
`outputs/` holds the raw text of each run described in the registers (their dates are in the registers). The two outputs `identifier_render_examples_output.txt`, `platform_sample_id_submitted_shape_output.txt` are real-renderer
renderings (synthetic data); `grants_matrix_output.txt` and `store_interface.txt` are the evidence for `B5_LEGAL_PRIVACY_DECISION_REGISTER.md` section LP-4.
