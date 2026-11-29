"""
Batch 2A regression tests (fix register: EVD-06 assembly canonicalisation, WRK-02 resume crash).

No network, no PostgreSQL. The orchestrator-level checks need the engine's heavy imports and are skipped (visibly)
where they are absent; the AST check and the validator checks always run.
"""

import ast
import pathlib
import unittest

from pipeline.assembly_validator import canonical_assembly, validate_assembly
from utils.exceptions import AssemblyMismatchError

GRCH37_HEADER = ["##fileformat=VCFv4.2", "##reference=GRCh37"]
GRCH38_HEADER = ["##fileformat=VCFv4.2", "##reference=GRCh38"]
NO_BUILD_HEADER = ["##fileformat=VCFv4.2"]


class TestCanonicalAssembly(unittest.TestCase):
    def test_every_accepted_spelling_collapses_to_exactly_two_values(self):
        for raw in ("GRCh37", "grch37", "GRCH37", "37", "hg19", "b37", "GRCh37.p13", " GRCh37 "):
            with self.subTest(raw=raw):
                self.assertEqual(canonical_assembly(raw), "GRCh37")
        for raw in ("GRCh38", "grch38", "38", "hg38", "b38", "GRCh38.p14"):
            with self.subTest(raw=raw):
                self.assertEqual(canonical_assembly(raw), "GRCh38")

    def test_unsupported_or_missing_values_are_none_never_a_guess(self):
        for raw in (None, "", "   ", "hg18", "GRCh36", "NCBI36", "T2T-CHM13", "mm10", "GRCh", 37, ["GRCh37"]):
            with self.subTest(raw=raw):
                self.assertIsNone(canonical_assembly(raw))


class TestValidateAssemblyReturnsTheCanonicalSpelling(unittest.TestCase):
    def test_an_explicit_nonstandard_spelling_is_canonicalised_even_when_the_header_agrees(self):
        for raw in ("37", "GRCh37.p13", "hg19", "b37", "grch37"):
            with self.subTest(raw=raw):
                self.assertEqual(validate_assembly(GRCH37_HEADER, raw), "GRCh37")
        self.assertEqual(validate_assembly(GRCH38_HEADER, "hg38"), "GRCh38")

    def test_the_detected_build_is_used_when_no_assembly_is_given(self):
        self.assertEqual(validate_assembly(GRCH37_HEADER, None), "GRCh37")
        self.assertEqual(validate_assembly(GRCH38_HEADER, None), "GRCh38")

    def test_an_explicit_value_is_used_when_the_header_declares_nothing(self):
        self.assertEqual(validate_assembly(NO_BUILD_HEADER, "37"), "GRCh37")

    def test_unrecognised_values_are_refused_not_passed_through(self):
        for raw in ("hg18", "GRCh36", "T2T-CHM13", "mm10"):
            for header in (GRCH37_HEADER, GRCH38_HEADER, NO_BUILD_HEADER):
                with self.subTest(raw=raw, header=header[-1]), self.assertRaises(AssemblyMismatchError) as ctx:
                    validate_assembly(header, raw)
                self.assertIn("Unsupported --assembly", str(ctx.exception))

    def test_a_genuine_mismatch_is_still_refused(self):
        with self.assertRaises(AssemblyMismatchError):
            validate_assembly(GRCH37_HEADER, "GRCh38")
        with self.assertRaises(AssemblyMismatchError):
            validate_assembly(GRCH38_HEADER, "hg19")

    def test_no_build_anywhere_is_still_refused(self):
        with self.assertRaises(AssemblyMismatchError):
            validate_assembly(NO_BUILD_HEADER, None)


class TestOrchestratorMethodsWithoutSelfAreStatic(unittest.TestCase):
    """WRK-02: `_variant_key_from_dict` had no @staticmethod, so `self._variant_key_from_dict(d)` raised TypeError on resume."""

    def _class_methods(self):
        path = pathlib.Path(__file__).resolve().parent.parent / "pipeline" / "orchestrator.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GeperPipeline")
        return [n for n in cls.body if isinstance(n, ast.FunctionDef)]

    @staticmethod
    def _decorators(fn):
        return [d.id for d in fn.decorator_list if isinstance(d, ast.Name)]

    def test_every_method_not_taking_self_is_a_staticmethod(self):
        offenders = []
        for fn in self._class_methods():
            first = fn.args.args[0].arg if fn.args.args else None
            if (
                first not in ("self", "cls")
                and "staticmethod" not in self._decorators(fn)
                and "classmethod" not in self._decorators(fn)
            ):
                offenders.append(fn.name)
        self.assertEqual(offenders, [], "methods without self must be @staticmethod")

    def test_no_method_carries_a_duplicated_staticmethod(self):
        for fn in self._class_methods():
            with self.subTest(method=fn.name):
                self.assertLessEqual(self._decorators(fn).count("staticmethod"), 1)

    def test_the_resume_key_function_is_callable_through_an_instance(self):
        try:
            from pipeline.orchestrator import GeperPipeline
        except Exception as exc:  # engine imports (Bio, torch...) absent: NOT RUN here, runs in CI
            self.skipTest(f"orchestrator not importable in this environment: {type(exc).__name__}")
        pipeline = GeperPipeline.__new__(GeperPipeline)
        key = pipeline._variant_key_from_dict({"chrom": "17", "pos": 5, "ref": "A", "alt": "G"})
        self.assertEqual(key, ("17", 5, "A", "G"))


if __name__ == "__main__":
    unittest.main()
