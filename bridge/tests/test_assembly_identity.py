"""Regression tests for bridge/assembly_identity.py: the bridge declares ``##assembly=GRCh38`` only when GRCh38 is
established, and refuses a missing, unknown, conflicting or unsupported build."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bridge.assembly_identity import (  # noqa: E402
    AssemblyIdentityError,
    declare_vcf_assembly,
    resolve_assembly_identity,
)

_VCF_NO_ASSEMBLY = "##fileformat=VCFv4.2\n##contig=<ID=MT,length=16569>\n#CHROM\tPOS\tID\tREF\tALT\nMT\t3243\t.\tA\tG\n"


def _vcf(tmp_path, text=_VCF_NO_ASSEMBLY):
    p = tmp_path / "in.vcf"
    p.write_text(text)
    return str(p)


def _fasta(tmp_path, contigs):
    p = tmp_path / "ref.fasta"
    p.write_text("".join(f">{name}\n" + "A" * n + "\n" for name, n in contigs.items()))
    return str(p)


class TestValidDeclarations:
    def test_mt_only_reference_with_operator_declaration_is_accepted_and_labelled_operator_declared(self, tmp_path):
        ref = _fasta(tmp_path, {"MT": 16569})
        identity = resolve_assembly_identity("GRCh38", None, ref, _vcf(tmp_path))
        assert identity.build == "GRCh38"
        assert identity.evidence == {"operator_declared": "GRCh38"}
        assert "Operator-declared only" in identity.verification
        assert "mitochondrial-only" in identity.verification

    @pytest.mark.parametrize("spelling", ["GRCh38", "hg38", "b38", "grch38"])
    def test_spellings_are_canonicalised(self, tmp_path, spelling):
        ref = _fasta(tmp_path, {"MT": 16569})
        assert resolve_assembly_identity(spelling, None, ref, _vcf(tmp_path)).build == "GRCh38"

    def test_kim_detection_alone_is_enough(self, tmp_path):
        identity = resolve_assembly_identity(None, "GRCh38", None, _vcf(tmp_path))
        assert identity.build == "GRCh38"
        assert "independent evidence" in identity.verification

    def test_chr1_length_in_reference_verifies_grch38_independently(self, tmp_path):
        # A sparse FASTA with the real GRCh38 chr1 length, via .fai so the test does not write 249 Mbp.
        ref = tmp_path / "ref.fasta"
        ref.write_text(">chr1\nA\n")
        Path(str(ref) + ".fai").write_text("chr1\t248956422\t6\t60\t61\n")
        identity = resolve_assembly_identity(None, None, str(ref), _vcf(tmp_path))
        assert identity.build == "GRCh38"
        assert identity.evidence == {"reference_fasta_chr1_length": "GRCh38"}

    def test_agreeing_sources_are_accepted(self, tmp_path):
        vcf = _vcf(tmp_path, _VCF_NO_ASSEMBLY.replace("#CHROM", "##assembly=GRCh38\n#CHROM"))
        identity = resolve_assembly_identity("hg38", "GRCh38", None, vcf)
        assert identity.build == "GRCh38"
        assert set(identity.evidence) == {"operator_declared", "kim_detected", "vcf_assembly_header"}

    def test_header_is_written_to_a_copy_before_the_chrom_line_and_kim_file_is_untouched(self, tmp_path):
        vcf = _vcf(tmp_path)
        identity = resolve_assembly_identity("GRCh38", None, _fasta(tmp_path, {"MT": 16569}), vcf)
        out = declare_vcf_assembly(vcf, identity, str(tmp_path / "out.vcf"))
        lines = Path(out).read_text().splitlines()
        assert lines.index("##assembly=GRCh38") < next(i for i, ln in enumerate(lines) if ln.startswith("#CHROM"))
        assert "##assembly" not in Path(vcf).read_text()
        assert lines[-1] == "MT\t3243\t.\tA\tG"

    def test_existing_matching_declaration_is_not_duplicated(self, tmp_path):
        vcf = _vcf(tmp_path, _VCF_NO_ASSEMBLY.replace("#CHROM", "##assembly=GRCh38\n#CHROM"))
        identity = resolve_assembly_identity(None, "GRCh38", None, vcf)
        assert declare_vcf_assembly(vcf, identity, str(tmp_path / "out.vcf")) == vcf
        assert not (tmp_path / "out.vcf").exists()


class TestInvalidDeclarations:
    def test_missing_build_is_refused_even_for_a_mt_only_reference(self, tmp_path):
        with pytest.raises(AssemblyIdentityError, match="No genome build could be established") as exc:
            resolve_assembly_identity(None, None, _fasta(tmp_path, {"MT": 16569}), _vcf(tmp_path))
        assert "mitochondrial-only" in str(exc.value)

    def test_missing_build_with_no_reference_is_refused(self, tmp_path):
        with pytest.raises(AssemblyIdentityError, match="No genome build could be established"):
            resolve_assembly_identity(None, None, None, _vcf(tmp_path))

    @pytest.mark.parametrize("bad", ["hg99", "GRCh39", "T2T-CHM13", "human", "38"])
    def test_unknown_spelling_is_refused(self, tmp_path, bad):
        with pytest.raises(AssemblyIdentityError, match="Unknown genome build"):
            resolve_assembly_identity(bad, None, None, _vcf(tmp_path))

    def test_unknown_kim_detection_is_refused(self, tmp_path):
        with pytest.raises(AssemblyIdentityError, match="Unknown genome build"):
            resolve_assembly_identity("GRCh38", "weird", None, _vcf(tmp_path))

    def test_operator_vs_kim_conflict_is_refused(self, tmp_path):
        with pytest.raises(AssemblyIdentityError, match="Conflicting genome build evidence"):
            resolve_assembly_identity("GRCh38", "GRCh37", None, _vcf(tmp_path))

    def test_operator_vs_reference_chr1_conflict_is_refused(self, tmp_path):
        ref = tmp_path / "ref.fasta"
        ref.write_text(">chr1\nA\n")
        Path(str(ref) + ".fai").write_text("chr1\t249250621\t6\t60\t61\n")  # GRCh37's chr1
        with pytest.raises(AssemblyIdentityError, match="Conflicting genome build evidence"):
            resolve_assembly_identity("GRCh38", None, str(ref), _vcf(tmp_path))

    def test_operator_vs_vcf_header_conflict_is_refused(self, tmp_path):
        vcf = _vcf(tmp_path, _VCF_NO_ASSEMBLY.replace("#CHROM", "##assembly=GRCh37\n#CHROM"))
        with pytest.raises(AssemblyIdentityError, match="Conflicting genome build evidence"):
            resolve_assembly_identity("GRCh38", None, None, vcf)

    def test_contradictory_vcf_assembly_lines_are_refused(self, tmp_path):
        vcf = _vcf(tmp_path, _VCF_NO_ASSEMBLY.replace("#CHROM", "##assembly=GRCh37\n##assembly=GRCh38\n#CHROM"))
        with pytest.raises(AssemblyIdentityError, match="name different builds"):
            resolve_assembly_identity("GRCh38", None, None, vcf)

    def test_grch37_only_is_refused_as_unsupported(self, tmp_path):
        with pytest.raises(AssemblyIdentityError, match="supports GRCh38 only"):
            resolve_assembly_identity("GRCh37", None, None, _vcf(tmp_path))

    def test_unrecognised_chr1_length_is_refused(self, tmp_path):
        ref = tmp_path / "ref.fasta"
        ref.write_text(">chr1\nA\n")
        Path(str(ref) + ".fai").write_text("chr1\t248387328\t6\t60\t61\n")  # T2T-CHM13 chr1
        with pytest.raises(AssemblyIdentityError, match="matches neither GRCh37 nor GRCh38"):
            resolve_assembly_identity("GRCh38", None, str(ref), _vcf(tmp_path))

    def test_vcf_without_chrom_line_cannot_be_declared(self, tmp_path):
        vcf = _vcf(tmp_path, "##fileformat=VCFv4.2\n")
        identity = resolve_assembly_identity("GRCh38", None, None, vcf)
        with pytest.raises(AssemblyIdentityError, match="no #CHROM"):
            declare_vcf_assembly(vcf, identity, str(tmp_path / "out.vcf"))
