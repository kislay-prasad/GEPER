"""
PIPE-05: genome-build detection must read what the header DECLARES, not any substring that happens to look like a build.

THE DEFECT (reproduced before the fix): `detect_vcf_assembly` lowercased the whole header and tested `"b38" in joined`
before any GRCh37 marker. `b37`/`b38` are three characters, so any hex MD5 on a `##contig` line containing them, or an
unrelated note mentioning hg38, made an explicit `##reference=GRCh37` VCF come back as GRCh38. With no `--assembly` (the
default) every Ensembl, ClinVar, dbSNP, gnomAD and splice lookup then ran on the wrong build for the whole sample, and
nothing raised.

WHAT THESE ROWS PIN: whole-token matching only; the declaring lines win over free text; a header that names both builds,
or whose declared build contradicts its chr1 length, is UNDETERMINABLE (None), which `validate_assembly` already refuses
without an explicit `--assembly`; every spelling the previous implementation accepted still works.
"""

import pytest

from pipeline.assembly_validator import detect_vcf_assembly, validate_assembly
from utils.exceptions import AssemblyMismatchError

CHR1_37 = "##contig=<ID=1,length=249250621>"
CHR1_38 = "##contig=<ID=chr1,length=248956422>"


class TestAStrayTokenInsideAnotherWordNeverDecidesTheBuild:
    def test_an_md5_containing_b38_does_not_turn_an_explicit_grch37_header_into_grch38(self):
        header = ["##fileformat=VCFv4.2", "##reference=GRCh37", "##contig=<ID=1,length=249250621,md5=0b38c1d2e3f4a5b6>"]
        assert detect_vcf_assembly(header) == "GRCh37"

    def test_an_md5_containing_b37_does_not_turn_an_explicit_grch38_header_into_grch37(self):
        header = ["##reference=GRCh38", "##contig=<ID=chr1,length=248956422,md5=ab37ff00>"]
        assert detect_vcf_assembly(header) == "GRCh38"

    def test_a_note_that_mentions_the_other_build_does_not_override_the_reference_line(self):
        header = ["##reference=file:///ref/GRCh37.fa", "##liftoverNote=originally called on hg38, lifted over"]
        assert detect_vcf_assembly(header) == "GRCh37"

    def test_a_marker_inside_a_longer_word_is_ignored_when_nothing_else_declares_the_build(self):
        header = ["##source=pipeline_b38x_run", CHR1_37]
        assert detect_vcf_assembly(header) == "GRCh37"  # falls through to the chr1 length fingerprint


class TestEverySpellingTheOldDetectorAcceptedStillWorks:
    @pytest.mark.parametrize(
        "line,expected",
        [
            ("##reference=GRCh37", "GRCh37"),
            ("##reference=GRCh37.p13", "GRCh37"),
            ("##reference=file:///data/hg19.fa", "GRCh37"),
            ("##reference=b37", "GRCh37"),
            ("##reference=GRCh38", "GRCh38"),
            ("##reference=GRCh38p14", "GRCh38"),
            ("##reference=hg38", "GRCh38"),
            ("##reference=/ref/Homo_sapiens_GRCh38_full_analysis_set.fna", "GRCh38"),
            ("##contig=<ID=1,length=249250621,assembly=b37>", "GRCh37"),
            ("##contig=<ID=chr1,length=248956422,assembly=hg38>", "GRCh38"),
            ('##INFO=<ID=X,Number=1,Type=String,Description="annotated against GRCh38">', "GRCh38"),
        ],
    )
    def test_spellings(self, line, expected):
        assert detect_vcf_assembly(["##fileformat=VCFv4.2", line]) == expected

    def test_the_chr1_length_fingerprint_still_works_alone(self):
        assert detect_vcf_assembly([CHR1_37]) == "GRCh37"
        assert detect_vcf_assembly([CHR1_38]) == "GRCh38"
        assert detect_vcf_assembly(["##fileformat=VCFv4.2"]) is None


class TestAContradictoryHeaderIsUndeterminableNotGuessed:
    def test_both_builds_declared_returns_none(self):
        assert detect_vcf_assembly(["##reference=GRCh37", "##contig=<ID=1,length=1,assembly=GRCh38>"]) is None

    def test_a_declared_build_contradicting_the_chr1_length_returns_none(self):
        assert detect_vcf_assembly(["##reference=GRCh37", CHR1_38]) is None

    def test_validate_assembly_refuses_a_contradictory_header_without_an_explicit_assembly(self):
        with pytest.raises(AssemblyMismatchError):
            validate_assembly(["##reference=GRCh37", CHR1_38], None)

    def test_an_explicit_assembly_still_decides_an_otherwise_undeterminable_run(self):
        assert validate_assembly(["##reference=GRCh37", CHR1_38], "GRCh37") == "GRCh37"

    def test_the_original_failing_case_now_resolves_grch37_end_to_end(self):
        header = ["##reference=GRCh37", "##contig=<ID=1,length=249250621,md5=0b38c1>"]
        assert validate_assembly(header, None) == "GRCh37"
