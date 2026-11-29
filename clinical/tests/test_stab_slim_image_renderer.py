"""
RPT-01 deployment (founder decision "Option A"): the slim clinical image carries the final-report renderer.

No Docker daemon is needed here. What is checked instead is what the image is BUILT FROM and what the renderer DOES from exactly
that content:

  * `clinical/Dockerfile.slim` copies the renderer's geper files BY NAME, and the build-context allow-list
    (`Dockerfile.slim.dockerignore`) admits exactly those files and no others;
  * every file the renderer actually imports is on that list (a new import in the report stack fails here, not in production);
  * the lock files pin reportlab, Pillow and requests (and what they pull in) at exact versions, consistently in both locks;
  * a tree built from exactly the listed files renders the SAME signed JSON and the same PDFs as the full repository tree, and the
    comparison is sensitive (dropping the logo changes the PDF);
  * the renderer writes nothing under its own tree (the hardened container's root filesystem is read-only): its log directory is
    inside the per-render temporary directory.

What is NOT proved here: that `docker build` succeeds, the image size, and behaviour on the container's read-only filesystem. Those
need a Docker daemon (see docs/CLINICAL_DEPLOYMENT.md).
"""

import datetime
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

from clinical import final_report

REPO = pathlib.Path(__file__).resolve().parents[2]
DOCKERFILE = REPO / "clinical" / "Dockerfile.slim"
IGNORE = REPO / "clinical" / "Dockerfile.slim.dockerignore"
GEPER = REPO / "geper"

_COPY = re.compile(r"^COPY\s+(?P<sources>.+?)\s+(?P<dest>/app/geper/\S*)\s*$", re.MULTILINE)


def _copied_geper_files() -> set:
    """The repository-relative geper files the Dockerfile copies, each checked to land at the SAME path under /app."""
    found = set()
    for match in _COPY.finditer(DOCKERFILE.read_text(encoding="utf-8")):
        sources = match.group("sources").split()
        dest = match.group("dest")
        for source in sources:
            assert source.startswith("geper/"), source
            expected = "/app/" + source
            if dest.endswith("/"):
                assert dest + os.path.basename(source) == expected, f"{source} would land at {dest}, not at {expected}"
            else:
                assert len(sources) == 1 and dest == expected, f"{source} would land at {dest}, not at {expected}"
            found.add(source)
    return found


def _allow_listed_geper_files() -> set:
    return {line[1:].strip() for line in IGNORE.read_text(encoding="utf-8").splitlines() if line.startswith("!geper/")}


def _lock(path: pathlib.Path) -> dict:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, sep, version = line.partition("==")
        assert sep == "==" and version and " " not in line, f"{path.name}: not an exact pin: {line!r}"
        out[name.strip().lower().replace("_", "-")] = version.strip()
    return out


class TestTheImageDefinition:
    def test_the_dockerfile_copies_exactly_the_allow_listed_files(self):
        copied, allowed = _copied_geper_files(), _allow_listed_geper_files()
        assert copied and allowed
        assert copied == allowed, (
            f"Dockerfile-only: {sorted(copied - allowed)}; allow-list-only: {sorted(allowed - copied)}"
        )

    def test_every_listed_file_exists_and_the_set_is_small_and_has_no_tests(self):
        copied = _copied_geper_files()
        assert all((REPO / f).is_file() for f in copied), sorted(f for f in copied if not (REPO / f).is_file())
        assert "geper/report/final_render_cli.py" in copied
        assert "geper/assets/logo.png" in copied, (
            "the header logo is part of the final PDF; omitting it silently changes the report"
        )
        assert not any("/tests/" in f or f.endswith("conftest.py") for f in copied)
        total = sum((REPO / f).stat().st_size for f in copied)
        assert total < 4 * 1024 * 1024, f"the renderer subset has grown to {total} bytes; it is meant to be small"

    def test_the_dockerfile_makes_the_renderer_findable_by_the_service(self):
        # clinical/final_report.py looks for the "geper" directory beside "clinical" unless GEPER_REPORT_ROOT says otherwise: the
        # image puts the clinical package at /app/clinical, so the renderer must be at /app/geper/report/final_render_cli.py
        assert "geper/report/final_render_cli.py" in _copied_geper_files()
        assert "COPY clinical/*.py /app/clinical/" in DOCKERFILE.read_text(encoding="utf-8")
        assert "compileall -q /app/clinical /app/geper" in DOCKERFILE.read_text(encoding="utf-8")


class TestTheLocks:
    PACKAGES = ("reportlab", "pillow", "requests", "urllib3", "certifi", "charset-normalizer", "boto3", "botocore", "s3transfer", "jmespath", "python-dateutil", "six")

    def test_both_locks_pin_the_renderer_stack_exactly_and_agree(self):
        runtime = _lock(REPO / "clinical" / "requirements.lock")
        dev = _lock(REPO / "clinical" / "requirements-dev.lock")
        for name in self.PACKAGES:
            assert name in runtime, f"{name} is not locked for the service image"
            assert name in dev, f"{name} is not locked for the test image"
            assert runtime[name] == dev[name], f"{name}: runtime {runtime[name]} != dev {dev[name]}"
        # the dev lock is the runtime lock plus the test tools: no runtime package may differ in version
        assert all(dev[name] == version for name, version in runtime.items())

    def test_the_direct_pins_are_declared_in_requirements_txt_at_the_locked_versions(self):
        declared = {}
        for line in (REPO / "clinical" / "requirements.txt").read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith(("#", " ")):
                name, sep, version = line.partition("==")
                if sep:
                    declared[name.split("[")[0].strip().lower()] = version.strip()
        runtime = _lock(REPO / "clinical" / "requirements.lock")
        for name in ("reportlab", "pillow", "requests"):
            assert declared.get(name) == runtime[name], (
                f"{name}: requirements.txt {declared.get(name)} vs lock {runtime[name]}"
            )

    def test_the_lock_header_still_states_it_is_not_hash_pinned(self):
        # the integrity position is unchanged and must stay stated: version-pinned, not hash-verified
        for name in ("requirements.lock", "requirements-dev.lock"):
            assert "NOT HASH-PINNED" in (REPO / "clinical" / name).read_text(encoding="utf-8")


_NEEDS_STACK = pytest.mark.skipif(
    not (importlib.util.find_spec("reportlab") and importlib.util.find_spec("PIL")),
    reason="reportlab and Pillow are needed to run the renderer",
)


def _import_closure() -> set:
    """Every geper file loaded by importing the renderer, in a clean interpreter started in the real tree."""
    code = (
        "import sys, os\n"
        "sys.path.insert(0, os.getcwd())\n"
        "import report.final_render_cli\n"
        "root = os.getcwd()\n"
        "for m in list(sys.modules.values()):\n"
        "    f = getattr(m, '__file__', None)\n"
        "    if f and f.startswith(root):\n"
        "        print(os.path.relpath(f, root))\n"
    )
    with tempfile.TemporaryDirectory(prefix="closure-logs-") as logs:
        out = subprocess.run(
            [sys.executable, "-I", "-c", code],
            cwd=str(GEPER),
            capture_output=True,
            timeout=120,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "GEPER_LOG_DIR": logs},
        )
    assert out.returncode == 0, out.stderr.decode()[-500:]
    return {"geper/" + line for line in out.stdout.decode().split() if line}


@_NEEDS_STACK
class TestTheRendererFromTheTrimmedTree:
    def test_everything_the_renderer_imports_is_in_the_image_list(self):
        missing = _import_closure() - _copied_geper_files()
        assert not missing, f"the renderer now imports files the slim image does not copy: {sorted(missing)}"

    def test_the_image_list_has_no_dead_weight(self):
        # a listed .py file that the renderer never imports is image size for nothing (the logo is data, not an import)
        extra = {f for f in _copied_geper_files() if f.endswith(".py")} - _import_closure()
        assert not extra, f"copied but never imported: {sorted(extra)}"

    @staticmethod
    def _tree(tmp_path, *, drop=()):
        root = tmp_path / "app"
        for rel in _copied_geper_files():
            if rel in drop:
                continue
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, target)
        return root / "geper"

    @staticmethod
    def _payload():
        checkout_geper = str(GEPER)
        sys.path.insert(0, checkout_geper)
        try:
            from tests.test_signoff import _make_document

            document = _make_document()
        finally:
            sys.path.remove(checkout_geper)
        return {
            "document": document,
            "signer": {
                "full_name": "Dr Image Check",
                "registration_number": "REG-1",
                "hospital": "Test Hospital",
                "user_id": "u-1",
            },
            "reviewed_at": "2026-01-02T03:04:05+00:00",
            "overrides": [],
        }

    @staticmethod
    def _normalised(pdf: bytes) -> bytes:
        pdf = re.sub(rb"/(CreationDate|ModDate)\s*\(D:[^)]*\)", b"/\\1 ()", pdf)
        return re.sub(rb"/ID\s*\[[^\]]*\]", b"/ID []", pdf)

    def _render(self, root, monkeypatch):
        monkeypatch.setenv(final_report.GEPER_ROOT_ENV, str(root))
        return final_report.render_final_report(self._payload())

    @staticmethod
    def _wall_minute() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M")

    def _renders_within_one_minute(self, monkeypatch, *roots_and_drops):
        """
        ROOT CAUSE OF THE INTERMITTENT FAILURE (investigated, not hidden): both PDFs print a "PDF Rendered" row with the WALL-CLOCK time
        at MINUTE resolution (`summary.py` / `summary_short.py`: `format_ist(datetime.now(timezone.utc))`, format `%Y-%m-%d %H:%M IST`).
        Two renders that happen on either side of a minute boundary therefore differ by that one row, which the comparison below reads as a
        difference between the trees. The PDF is not made deterministic (the row is correct and wanted in a real report); instead the renders
        that are COMPARED are required to fall inside ONE wall-clock minute, and are repeated when a boundary is crossed. Nothing is
        ignored: within one minute the two PDFs must be byte-identical (modulo the PDF date/ID fields already normalised), and
        `test_the_documented_cause_is_still_the_cause` pins the facts this explanation rests on, so it cannot go stale silently.
        """
        for _attempt in range(5):
            started = self._wall_minute()
            results = [self._render(root, monkeypatch) for root in roots_and_drops]
            if self._wall_minute() == started:
                return results
        raise AssertionError("could not complete the renders inside one wall-clock minute in 5 attempts")

    def test_the_trimmed_tree_renders_the_same_report_as_the_full_tree(self, tmp_path, monkeypatch):
        trimmed = self._tree(tmp_path)
        full, small = self._renders_within_one_minute(monkeypatch, GEPER, trimmed)
        assert small.results_json == full.results_json
        assert small.content_hash == full.content_hash
        assert self._normalised(small.full_pdf) == self._normalised(full.full_pdf)
        assert self._normalised(small.short_pdf) == self._normalised(full.short_pdf)
        assert small.full_pdf.startswith(b"%PDF") and small.short_pdf.startswith(b"%PDF")

    def test_the_documented_cause_is_still_the_cause(self):
        """The intermittent difference between two renders is the minute-resolution wall-clock "PDF Rendered" row. If that row
        changes (made deterministic, or given seconds), `_renders_within_one_minute` must be revisited, not left in place."""
        for module in ("report/summary.py", "report/summary_short.py"):
            text = (GEPER / module).read_text(encoding="utf-8")
            assert "PDF Rendered" in text and "format_ist(datetime.now(timezone.utc))" in text, module
        assert '_DEFAULT_FORMAT = "%Y-%m-%d %H:%M IST"' in (GEPER / "utils/timezone_utils.py").read_text(encoding="utf-8")

    def test_the_comparison_is_sensitive_dropping_the_logo_changes_the_pdf(self, tmp_path, monkeypatch):
        full, without_logo = self._renders_within_one_minute(
            monkeypatch, GEPER, self._tree(tmp_path, drop={"geper/assets/logo.png"})
        )  # one minute: otherwise the "PDF Rendered" row alone could make this pass
        assert self._normalised(without_logo.full_pdf) != self._normalised(full.full_pdf)

    def test_the_renderer_writes_nothing_under_its_own_tree(self, tmp_path, monkeypatch):
        trimmed = self._tree(tmp_path)
        before = sorted(p.relative_to(trimmed).as_posix() for p in trimmed.rglob("*"))
        self._render(trimmed, monkeypatch)
        after = sorted(p.relative_to(trimmed).as_posix() for p in trimmed.rglob("*"))
        assert after == before, f"new paths under the renderer tree: {sorted(set(after) - set(before))}"

    def test_without_the_log_directory_override_the_logger_would_write_into_the_tree(self, tmp_path):
        # negative control for the test above: the report stack's logger creates <cwd>/logs unless GEPER_LOG_DIR is set, which is
        # exactly what failed on a read-only root filesystem. If this stops being true the override is no longer needed.
        trimmed = self._tree(tmp_path)
        env = {k: v for k, v in os.environ.items() if k != "GEPER_LOG_DIR"}
        env.update(PYTHONPATH=str(trimmed), PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run(
            [sys.executable, "-c", "import utils.logger as l; l.get_logger('x')"],
            cwd=str(trimmed),
            env=env,
            capture_output=True,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr.decode()[-300:]
        assert (trimmed / "logs").is_dir()

    def test_the_service_passes_the_renderer_a_private_log_directory(self, monkeypatch, tmp_path):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["env"] = kwargs["env"]
            seen["cwd"] = kwargs["cwd"]
            out_dir = cmd[-1]
            os.makedirs(out_dir, exist_ok=True)
            for name, data in (("signed_results.json", b"{}"), ("full.pdf", b"%PDF-1"), ("short.pdf", b"%PDF-1")):
                pathlib.Path(out_dir, name).write_bytes(data)
            pathlib.Path(out_dir, "render_meta.json").write_text(
                json.dumps({"content_hash": "h", "content_hash_version": 2})
            )
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        monkeypatch.setenv(final_report.GEPER_ROOT_ENV, str(GEPER))
        monkeypatch.setattr(final_report.subprocess, "run", fake_run)
        final_report.render_final_report({"document": {}})
        log_dir = seen["env"]["GEPER_LOG_DIR"]
        assert os.path.basename(log_dir) == "logs"
        assert os.path.basename(os.path.dirname(log_dir)).startswith("final-report-")
        assert not str(log_dir).startswith(str(GEPER)), "the log directory must not be inside the renderer tree"
