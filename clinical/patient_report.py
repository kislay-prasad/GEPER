"""
clinical/patient_report.py
──────────────────────────
The patient-facing report: the rules for its wording templates, how it is assembled, and how it is printed.

It says nothing of its own. Every explanatory sentence comes from a template two Approvers of the hospital wrote and approved;
every patient detail comes from the hospital's records; every finding comes from the SIGNED results of the clinical report, with
the classification the signed report carries. Where anything is missing or unrecognised, `PatientReportError` is raised and no
report is made.

A report that is missing necessary information is not silently completed: it carries `review_flags`, which the draft prints and
which block its approval.

No database, no storage, no network (the one file read is the logo). `clinical.data_access` does the authorisation, the reads
and the writes.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import pathlib
import re
from typing import Any, Mapping, Optional, Sequence
from xml.sax.saxutils import escape

RENDERER_VERSION = "patient_report/4"
LANGUAGE = "en"

# The official GEPER logo, the file as supplied. It is only ever drawn whole-aspect, never edited.
LOGO_PATH = pathlib.Path(__file__).resolve().parent / "assets" / "geper_logo.jpg"
# where the artwork sits in that 1254 x 1254 file (left, top, right, bottom): the white surround is clipped when drawing
_LOGO_PIXELS, _LOGO_ARTWORK = 1254, (137, 309, 1103, 908)

# Order of the findings on the page.
FINDING_CATEGORIES = ("pathogenic", "likely_pathogenic", "vus", "benign", "likely_benign")
# these take a condition. A pathogenic or likely pathogenic finding cannot be released without one the signed results record for
# the variant. An uncertain one may have no established condition: see `_condition_problem`.
CONDITION_CATEGORIES = ("pathogenic", "likely_pathogenic", "vus")
# the ClinVar outcomes that mean the lookup was completed; anything else is missing information, not an answer
_CLINVAR_COMPLETED = ("matched", "position_only", "not_found")
SYNTHETIC_WATERMARK = "SYNTHETIC \u2014 NOT FOR CLINICAL USE"
# what synthetic content prints where a real report names a condition, and where it names who approved it
SYNTHETIC_NO_CONDITION = "Condition association not supplied in this synthetic test record."
SYNTHETIC_NO_APPROVAL = "Synthetic test record \u2014 no clinical approval."
CATEGORY_SECTIONS = FINDING_CATEGORIES + ("negative",)
SECTIONS = ("frame",) + CATEGORY_SECTIONS

CATEGORY_NAMES = {
    "pathogenic": "Pathogenic",
    "likely_pathogenic": "Likely pathogenic",
    "vus": "Uncertain significance",
    "benign": "Benign",
    "likely_benign": "Likely benign",
}
# dark enough to read on white; the name is always printed too, so colour carries nothing by itself
_CATEGORY_COLOURS = {
    "pathogenic": "#9b1c1c",
    "likely_pathogenic": "#9a4300",
    "vus": "#6d5200",
    "benign": "#1d6340",
    "likely_benign": "#1f6168",
}

# EXACT spellings only (case apart). A classification not listed here stops the report: it is never mapped to the nearest one.
_CLASSIFICATIONS = {
    "pathogenic": ("pathogenic", "Pathogenic"),
    "likely pathogenic": ("likely_pathogenic", "Likely pathogenic"),
    "uncertain significance": ("vus", "Uncertain significance"),
    "variant of uncertain significance": ("vus", "Uncertain significance"),
    "vus": ("vus", "Uncertain significance"),
    "likely benign": ("likely_benign", "Likely benign"),
    "benign": ("benign", "Benign"),
}

# The frame is also the laboratory's letterhead profile: its name and address are per hospital, two-person approved and versioned.
_FRAME_FIELDS = (
    "lab_name",
    "lab_address",
    "introduction",
    "limitations",
    "follow_up",
    "general_guidance",
    "full_report_note",
    "condition_label",
    "signature_statement",
)
_CATEGORY_FIELDS = ("heading", "meaning", "significance", "limitations", "follow_up")

# the approved sentence printed on an uncertain finding for which no condition is established
_VUS_FIELDS = _CATEGORY_FIELDS + ("no_condition_statement",)

_PLACEHOLDERS = {
    "frame": ("test_name",),
    **{category: ("test_name", "genes", "count") for category in FINDING_CATEGORIES},
    "negative": ("test_name",),
}
# an address holding any of these is a stand-in, not a verified address
_ADDRESS_PLACEHOLDER = re.compile(r"\[|\]|synthetic|placeholder|not configured|temporary", re.IGNORECASE)

# Marks the development and test data carry. A real report holding one of them is blocked. This catches that data being used by
# mistake; it cannot tell whether some other text is true. What makes a report truthful is that its facts are read only from the
# hospital's records and the signed results.
_SYNTHETIC_MARK = re.compile(
    r"synthetic[- ](?:sample|signer|clinician|patient|condition|hospital|test)|^synthetic\b.*\bhospital|not a real association"
    r"|\(sample\)|\bSYNTHETIC-|\bSAMPLE-?0|\bN[MC]_000000\.",
    re.IGNORECASE,
)


def holds_synthetic_data(values: Sequence[str]) -> bool:
    return any(_SYNTHETIC_MARK.search(value) for value in values if value)


_PLACEHOLDER = re.compile(r"\{([a-z_]*)\}")
_MAX_FIELD = 4000


class PatientReportError(ValueError):
    """The patient report cannot be made. The message says what is missing; it never carries patient data."""


def sha256_of(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _require_printable(text: str, what: str) -> str:
    """The built-in PDF font prints Windows-1252 only. Anything else would come out as boxes, so it is refused."""
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        raise PatientReportError(f"{what} contains characters this report cannot print correctly.") from None
    return text


def validate_template(section: str, body: Any) -> dict[str, str]:
    """The template body, checked: exactly the fields of its section, each non-empty, with only the permitted placeholders."""
    if section not in SECTIONS:
        raise PatientReportError(f"Unknown template section. Expected one of: {', '.join(SECTIONS)}.")
    fields = {"frame": _FRAME_FIELDS, "vus": _VUS_FIELDS}.get(section, _CATEGORY_FIELDS)
    if not isinstance(body, dict) or set(body) != set(fields):
        raise PatientReportError(f"A '{section}' template has exactly these fields: {', '.join(fields)}.")
    checked: dict[str, str] = {}
    for field in fields:
        text = body[field]
        if not isinstance(text, str) or not text.strip() or len(text) > _MAX_FIELD:
            raise PatientReportError(f"Template field '{field}' must be text of 1 to {_MAX_FIELD} characters.")
        remainder = _PLACEHOLDER.sub("", text)
        unknown = sorted(set(_PLACEHOLDER.findall(text)) - set(_PLACEHOLDERS[section]))
        if unknown or "{" in remainder or "}" in remainder:
            allowed = ", ".join("{" + name + "}" for name in _PLACEHOLDERS[section])
            raise PatientReportError(f"Template field '{field}' may only use these placeholders: {allowed}.")
        # one heading stands over every finding of a category, so it cannot name one of them
        if field == "heading" and set(_PLACEHOLDER.findall(text)) - {"test_name"}:
            raise PatientReportError("A heading may only use {test_name}.")
        checked[field] = _require_printable(text.strip(), f"Template field '{field}'")
    return checked


def _fill(text: str, values: Mapping[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], text)


def variant_key(variant: Mapping[str, Any]) -> str:
    return f"{variant.get('chrom')}:{variant.get('pos')}:{variant.get('ref')}>{variant.get('alt')}"


def _recorded_conditions(entry: Mapping[str, Any]) -> list[str]:
    """Condition names ClinVar records for THIS variant (records that matched it and are eligible to classify it)."""
    clinvar = entry.get("clinvar")
    if not isinstance(clinvar, dict):
        return []
    names: set[str] = set()
    for record in list(clinvar.get("matched_records") or []) + list(clinvar.get("records") or []):
        if not isinstance(record, dict) or record.get("variant_match") is not True:
            continue
        if record.get("eligible_for_variant_classification") is False:
            continue
        for name in record.get("condition") or []:
            if isinstance(name, str) and name.strip() and name.strip().lower() not in ("not provided", "not specified"):
                names.add(name.strip())
    return sorted(names)


def _technical_details(entry: Mapping[str, Any]) -> dict[str, str]:
    """HGVS names and transcript, only where the signed results carry them. Nothing is derived here."""
    details: dict[str, str] = {}
    normalised = entry.get("normalization")
    if isinstance(normalised, dict):
        for name in ("hgvs_c", "hgvs_p", "hgvs_g"):
            value = normalised.get(name)
            if isinstance(value, str) and value.strip():
                details[name] = value.strip()
    found = entry.get("transcript")
    if isinstance(found, dict) and found.get("found") is True and isinstance(found.get("transcript"), dict):
        value = found["transcript"].get("transcript_id")
        if isinstance(value, str) and value.strip():
            details["transcript"] = value.strip()
    return details


def _clinvar_completed(entry: Mapping[str, Any]) -> bool:
    clinvar = entry.get("clinvar")
    return isinstance(clinvar, dict) and clinvar.get("match_status") in _CLINVAR_COMPLETED


def _condition_problem(finding: Mapping[str, Any], names: Sequence[str], *, decided: bool, statement: Optional[str]) -> Optional[str]:
    """
    Why this finding's condition information blocks release, or None. Missing information and a genuinely unestablished
    association are different things. For an uncertain finding, no condition is an acceptable answer when the signed results
    show the ClinVar lookup was completed and it records none, or when the Approver states that none is established (an empty
    list for that variant). It is never inferred from the gene.
    """
    if finding["category"] not in CONDITION_CATEGORIES or names:
        return None
    available = finding["available_conditions"]
    if finding["category"] != "vus":
        if available:
            return "no condition has been chosen from those the signed results record"
        return "the signed results record no condition for this variant"
    if not finding.get("clinvar_completed"):
        return "the signed results do not show a completed ClinVar check, so it is not known whether a condition is recorded"
    if available and not decided:
        return "choose a condition the signed results record, or state that none is established"
    if not statement:
        return "the approved wording for an uncertain finding has no sentence for an unestablished condition"
    return None


def findings_from_signed_results(results: Mapping[str, Any]) -> list[dict[str, Any]]:
    """
    One entry per variant of the SIGNED results, in report order. An upheld clinician override supersedes the engine's
    classification, exactly as the signed report prints it. Any variant that cannot be read stops the whole report: leaving
    one out would change what the result means.
    """
    if results.get("run_complete") is not True:
        raise PatientReportError("The analysis run is not recorded as complete.")
    if results.get("review_status") != "reviewed":
        raise PatientReportError("The signed results are not recorded as reviewed.")
    variants = results.get("variants")
    if not isinstance(variants, list):
        raise PatientReportError("The signed results do not list their variants.")
    if results.get("variant_count") not in (None, len(variants)):
        raise PatientReportError("The signed results list fewer or more variants than they count.")

    findings: list[dict[str, Any]] = []
    for number, entry in enumerate(variants, start=1):
        entry = entry if isinstance(entry, dict) else {}
        report = entry.get("candidate_interpretation") or entry.get("clinical_report") or {}
        acmg = report.get("acmg_classification") if isinstance(report, dict) else None
        acmg = acmg if isinstance(acmg, dict) else {}
        override = acmg.get("clinician_override")
        recorded = override.get("new_classification") if isinstance(override, dict) else acmg.get("classification")
        known = _CLASSIFICATIONS.get(recorded.strip().lower()) if isinstance(recorded, str) else None
        if known is None:
            raise PatientReportError(f"Variant {number} of the signed results has no classification this report knows.")
        category, label = known
        gene = (entry.get("interpretation_result") or {}).get("gene_symbol")
        variant = entry.get("variant")
        if not isinstance(variant, dict) or any(variant.get(k) in (None, "") for k in ("chrom", "pos", "ref", "alt")):
            raise PatientReportError(f"Variant {number} of the signed results is not fully identified.")
        if not isinstance(gene, str) or not gene.strip():
            if category in CONDITION_CATEGORIES:
                raise PatientReportError(f"Variant {number} of the signed results names no gene.")
            gene = ""
        findings.append(
            {
                "key": variant_key(variant),
                "category": category,
                "classification": label,
                "gene": gene.strip(),
                "available_conditions": _recorded_conditions(entry),
                "clinvar_completed": _clinvar_completed(entry),
                "details": _technical_details(entry),
            }
        )
    order = {name: index for index, name in enumerate(FINDING_CATEGORIES)}
    findings.sort(key=lambda f: (order[f["category"]], f["gene"], f["key"]))
    return findings


def sections_needed(findings: Sequence[Mapping[str, Any]]) -> list[str]:
    present = {f["category"] for f in findings}
    return ["frame"] + ([c for c in FINDING_CATEGORIES if c in present] if present else ["negative"])


def build_content(
    *,
    reference: str,
    patient_name: str,
    patient_dob: str,
    test: Mapping[str, Any],
    assembly: str,
    findings: Sequence[Mapping[str, Any]],
    templates: Mapping[str, Mapping[str, str]],
    conditions: Optional[Mapping[str, Sequence[str]]] = None,
    allow_synthetic_data: bool = False,
    synthetic_records: bool = False,
) -> dict[str, Any]:
    """
    Everything the patient report will print, apart from who approved it and when. `conditions` is the Approver's own choice,
    per variant, FROM the names ClinVar records for that variant; nothing else is accepted. A finding that needs a condition and
    has none, a stand-in laboratory address, or marked synthetic data, is listed in `review_flags`, and a report with flags cannot
    be approved. `allow_synthetic_data` is for development and test environments only. Content built there, or from a record that
    is recorded as synthetic (`synthetic_records`), is marked `synthetic` and every page of it is watermarked. Synthetic content
    never names a condition: no association made up for testing can reach a page. Where synthetic data is allowed, a missing
    condition does not block the test record.
    """
    missing = [section for section in sections_needed(findings) if section not in templates]
    if missing:
        raise PatientReportError(f"No approved template for: {', '.join(missing)}.")
    if not patient_name.strip() or not patient_dob.strip() or not str(test.get("name") or "").strip():
        raise PatientReportError("The patient's name, date of birth and test name must all be recorded.")
    chosen = conditions or {}
    if not isinstance(chosen, Mapping) or not all(
        isinstance(names, (list, tuple)) and all(isinstance(n, str) for n in names) for names in chosen.values()
    ):
        raise PatientReportError("Conditions are given as lists of names for each variant.")
    listed = {f["key"] for f in findings if f["category"] in CONDITION_CATEGORIES}
    if set(chosen) - listed:
        raise PatientReportError("A condition was given for a variant that does not take one in this report.")

    test_name = str(test["name"]).strip()
    base = {"test_name": test_name}
    frame = {field: _fill(text, base) for field, text in templates["frame"].items()}
    laboratory = {"name": frame.pop("lab_name"), "address": frame.pop("lab_address")}
    synthetic = bool(allow_synthetic_data or synthetic_records)
    flags: list[str] = []
    if not allow_synthetic_data and _ADDRESS_PLACEHOLDER.search(laboratory["name"] + " " + laboratory["address"]):
        flags.append("The laboratory's verified name and address are not configured: the letterhead holds stand-in text.")

    sections: list[dict[str, Any]] = []
    for category in FINDING_CATEGORIES:
        members = [f for f in findings if f["category"] == category]
        if not members:
            continue
        genes = ", ".join(sorted({f["gene"] for f in members if f["gene"]})) or "none named"
        values = {**base, "genes": genes, "count": str(len(members))}
        entries = []
        for finding in members:
            names = list(dict.fromkeys(chosen.get(finding["key"], ())))
            if set(names) - set(finding["available_conditions"]):
                raise PatientReportError("A chosen condition is not one the signed results record for that variant.")
            statement = None
            if category == "vus" and not names:
                statement = templates[category].get("no_condition_statement")
                statement = _fill(statement, values) if statement else None
            problem = _condition_problem(finding, names, decided=finding["key"] in chosen, statement=statement)
            if problem and not allow_synthetic_data:
                flags.append(f"{finding['classification']} finding in {finding['gene']} ({finding['key']}): {problem}.")
            entries.append(
                {
                    "gene": finding["gene"],
                    "variant": finding["key"],
                    "classification": finding["classification"],
                    "conditions": [] if synthetic else names,
                    # printed instead of a condition. On real content, only when nothing about the condition is missing
                    "condition_statement": (SYNTHETIC_NO_CONDITION if category in CONDITION_CATEGORIES else None)
                    if synthetic
                    else (None if problem else statement),
                    "details": dict(finding.get("details") or {}),
                }
            )
        template = {k: _fill(v, values) for k, v in templates[category].items() if k != "no_condition_statement"}
        sections.append({"category": category, **template, "findings": entries})
    if not findings:
        sections.append(
            {"category": "negative", **{k: _fill(v, base) for k, v in templates["negative"].items()}, "findings": []}
        )

    if not allow_synthetic_data:
        facts = [patient_name, str(test.get("name") or "")]
        for section in sections:
            for entry in section["findings"]:
                facts += [*entry["conditions"], *entry["details"].values()]
        if holds_synthetic_data(facts):
            flags.append("Synthetic or sample data is present in the patient, test or finding details.")

    content = {
        "language": LANGUAGE,
        "reference": reference,
        "laboratory": laboratory,
        "patient": {"name": patient_name.strip(), "date_of_birth": patient_dob},
        "test": {
            "name": test_name,
            "ordered_on": test.get("ordered_on"),
            "sample_type": test.get("sample_type"),
            "sample_collected_on": test.get("sample_collected_on"),
            "genes": list(test.get("genes") or []),
            "assembly": assembly,
        },
        "counts": {c: sum(1 for f in findings if f["category"] == c) for c in FINDING_CATEGORIES},
        "frame": frame,
        "sections": sections,
        "review_flags": flags,
        "synthetic": synthetic,
    }
    _require_printable(json.dumps(content, ensure_ascii=False), "The patient or test record, or a finding,")
    return content


def verification_reference(content: Mapping[str, Any]) -> str:
    """A short fingerprint of exactly this content, to quote to the laboratory."""
    digest = sha256_of(content)[:16].upper()
    return "VR-" + "-".join(digest[i : i + 4] for i in range(0, 16, 4))


def render_pdf(content: Mapping[str, Any], *, version: int, approval: Optional[Mapping[str, str]]) -> bytes:
    """
    The PDF. Without `approval` every page is marked as an unapproved draft and no signature is printed. Synthetic content is
    watermarked on every page, names no clinician and says that it carries no clinical approval.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import CondPageBreak, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    if not LOGO_PATH.is_file():
        raise PatientReportError("The laboratory logo file is missing from this installation.")
    for value in (approval or {}).values():
        _require_printable(value, "The approving clinician's record")

    navy, blue = colors.HexColor("#14264f"), colors.HexColor("#b7daff")
    grey, line, wash = colors.HexColor("#5a6272"), colors.HexColor("#dfe6f0"), colors.HexColor("#f5f8fd")
    width_page, height_page = A4
    margin = 23 * mm
    width = width_page - 2 * margin
    header_height, footer_height = 37 * mm, 16.5 * mm

    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=12.4, textColor=colors.HexColor("#202838"), spaceAfter=3)
    label = ParagraphStyle("label", parent=body, fontSize=7.8, leading=11, textColor=grey, spaceAfter=0)
    value_style = ParagraphStyle("value", parent=body, fontSize=9.4, leading=12.5, textColor=navy, spaceAfter=0)
    h2 = ParagraphStyle(
        "h2", parent=body, fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=navy, spaceBefore=4, spaceAfter=3,
        keepWithNext=1,
    )
    h3 = ParagraphStyle(
        "h3", parent=body, fontName="Helvetica-Bold", fontSize=9.4, leading=12, textColor=navy, spaceBefore=2, spaceAfter=1,
        keepWithNext=1,
    )

    def text(value: str, style: ParagraphStyle = body) -> Any:
        # every value is data: escaped, so nothing in a record or a template is read as markup
        return Paragraph(escape(value).replace("\n", "<br/>"), style)

    class Heading(Paragraph):  # type: ignore[misc]
        def draw(self) -> None:
            self.canv.setFillColor(blue)
            self.canv.rect(-4.5 * mm, 1, 1.4 * mm, self.height - 2, stroke=0, fill=1)
            super().draw()

    def heading(value: str, room: float = 34 * mm) -> list[Any]:
        # room for the heading and the start of what follows it, or a new page
        return [CondPageBreak(room), Heading(escape(value), h2)]

    def grid(rows: Sequence[tuple[str, Optional[str]]], *, columns: int, shares: Optional[Sequence[float]] = None) -> Any:
        """Label over value, `columns` to a row."""
        cells = [[text(name, label), text(value, value_style)] for name, value in rows if value]
        cells += [[text("", label)] for _ in range(-len(cells) % columns)]
        widths = [width * share for share in (shares or [1 / columns] * columns)]
        table = Table([cells[i : i + columns] for i in range(0, len(cells), columns)], colWidths=widths, hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ("BACKGROUND", (0, 0), (-1, -1), wash),
                    ("LINEBELOW", (0, 0), (-1, -2), 0.5, line),
                ]
            )
        )
        return table

    detail = ParagraphStyle("detail", parent=body, fontSize=8.2, leading=10.4, textColor=navy, spaceAfter=0)
    # a table cell cannot break across pages, so anything longer than this is set below its card, where it can
    long_text = 600

    def detail_paragraph(name: str, value: str) -> Any:
        return Paragraph(f'<font color="#5a6272">{escape(name)}:</font> {escape(value)}', detail)

    def card(finding: Mapping[str, Any], category: str, condition_label: str) -> list[Any]:
        """One finding: its card, followed by anything too long to sit inside it."""
        colour = colors.HexColor(_CATEGORY_COLOURS[category])
        after: list[Any] = []
        title = Paragraph(
            f'<font name="Helvetica-Bold" size="11" color="#14264f">{escape(finding["gene"] or "Gene not named")}</font>'
            f'&nbsp;&nbsp;&nbsp;<font name="Helvetica-Bold" size="9" color="{_CATEGORY_COLOURS[category]}">'
            f'{escape(finding["classification"])}</font>',
            value_style,
        )
        rows: list[list[Any]] = [[title]]
        if finding["conditions"]:
            condition = f"{condition_label}: {'; '.join(finding['conditions'])}"
            if len(condition) > long_text:
                after.append(text(condition, value_style))
                condition = f"{condition_label}: listed below this box"
            rows.append([text(condition, value_style)])
        elif finding.get("condition_statement"):
            rows.append([text(f"{condition_label}: {finding['condition_statement']}", value_style)])
        elif category in CONDITION_CATEGORIES:
            rows.append([text(f"{condition_label}: MISSING - clinician review needed", value_style)])
        details = finding.get("details") or {}
        technical = [
            (name, value)
            for name, value in (
                ("Gene change", details.get("hgvs_c")),
                ("Transcript", details.get("transcript")),
                ("Genomic", details.get("hgvs_g")),
                ("Protein change", details.get("hgvs_p")),
                ("Position", finding["variant"]),
            )
            if value
        ]
        side = 26 * mm
        inner = width - side - 9
        if sum(len(value) for _name, value in technical) > long_text:
            rows.append([text("Technical details for your doctor are listed below this box.", label)])
            after += [detail_paragraph(name, value) for name, value in technical]
        else:
            pairs = [detail_paragraph(name, value) for name, value in technical]
            # two to a line, unless a value is long enough to need the whole width
            columns = 1 if any(len(value) > 80 for _name, value in technical) else 2
            pairs += [Paragraph("", detail)] * (-len(pairs) % columns)
            block = Table(
                [
                    [text("For your doctor", label) if i == 0 else "", *pairs[i : i + columns]]
                    for i in range(0, len(pairs), columns)
                ],
                colWidths=[side, inner] if columns == 1 else [side, inner * 0.54, inner * 0.46],
                hAlign="LEFT",
            )
            block.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                        ("TOPPADDING", (0, 0), (-1, -1), 0.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 0.5),
                    ]
                )
            )
            rows.append([block])
        table = Table(rows, colWidths=[width], hAlign="LEFT", spaceAfter=3)
        table.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.6, line),
                    ("LINEBEFORE", (0, 0), (0, -1), 2.2, colour),
                    ("LINEABOVE", (0, -1), (-1, -1), 0.5, line),
                    ("BACKGROUND", (0, -1), (-1, -1), wash),
                    ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("TOPPADDING", (0, 0), (-1, -1), 1),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                    ("TOPPADDING", (0, 0), (-1, 0), 2.5),
                    ("BOTTOMPADDING", (0, -2), (-1, -2), 3.5),
                    ("TOPPADDING", (0, -1), (-1, -1), 2.5),
                    ("BOTTOMPADDING", (0, -1), (-1, -1), 3),
                ]
            )
        )
        return [table, *after]

    frame, patient, test = content["frame"], content["patient"], content["test"]
    laboratory, reference = content["laboratory"], content["reference"]
    synthetic = bool(content.get("synthetic"))
    status = ("Synthetic test record" if synthetic else "Approved") if approval else "Draft - not approved"
    flags = content.get("review_flags") or []

    story: list[Any] = []
    if approval is None:
        story.append(text("DRAFT - NOT APPROVED. Not for the patient.", h3))
        if flags:
            story.append(text("Needs clinician review before this can be approved:", h3))
            story += [text(f"- {flag}") for flag in flags]
    genes = ", ".join(test.get("genes") or [])
    short_genes = genes if len(genes) <= 60 else ""
    story += [
        grid(
            [
                ("Patient", patient["name"]),
                ("Date of birth", patient["date_of_birth"]),
                ("Test", test["name"]),
                ("Test ordered", test.get("ordered_on")),
                ("Sample type", test.get("sample_type")),
                ("Sample collected", test.get("sample_collected_on")),
                ("Genome reference", test.get("assembly")),
                ("Report status", status),
                ("Report reference", reference),
                ("Patient report version", str(version)),
                ("Issue date", approval["issued_on"] if approval else "Not issued"),
                ("Genes examined", short_genes or None),
            ],
            columns=4,
            shares=(0.29, 0.21, 0.28, 0.22),
        ),
        Spacer(1, 2.5 * mm),
        *([text(f"Genes examined: {genes}", label), Spacer(1, 2 * mm)] if genes and not short_genes else []),
        text(frame["introduction"]),
        *heading("Summary of results"),
    ]
    counts = content["counts"]
    present = [c for c in FINDING_CATEGORIES if counts[c]]
    def summary_genes(category: str) -> str:
        genes = sorted({f["gene"] for s in content["sections"] if s["category"] == category for f in s["findings"] if f["gene"]})
        # a table cell cannot break across pages: a long list is left to the section below, which can
        listed = ", ".join(genes)
        return listed if len(genes) <= 12 and len(listed) <= 300 else f"{len(genes)} genes, listed below"

    if present:
        summary = Table(
            [
                [
                    Paragraph(
                        f'<font name="Helvetica-Bold" color="{_CATEGORY_COLOURS[c]}">{escape(CATEGORY_NAMES[c])}</font>', value_style
                    ),
                    text(str(counts[c]), value_style),
                    text(summary_genes(c), value_style),
                ]
                for c in present
            ],
            colWidths=[48 * mm, 12 * mm, width - 60 * mm],
            hAlign="LEFT",
        )
        summary.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.5, line),
                    ("LEFTPADDING", (0, 0), (0, -1), 2),
                    ("TOPPADDING", (0, 0), (-1, -1), 0.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )
        story.append(summary)
    else:
        story.append(text("No variants are listed in the signed results."))

    def two_columns(first: tuple[str, str], second: tuple[str, str]) -> list[Any]:
        """Two short passages side by side; stacked when either is too long for a cell that cannot break."""
        passages = [[text(title, h3), text(value)] for title, value in (first, second)]
        if len(first[1]) + len(second[1]) > 900:
            return [*passages[0], *passages[1]]
        table = Table([passages], colWidths=[width / 2] * 2, hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (0, -1), 12),
                    ("RIGHTPADDING", (1, 0), (1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        return [table]

    for section in content["sections"]:
        opening = [Heading(escape(section["heading"]), h2), text(section["meaning"])]
        cards = [card(finding, section["category"], frame["condition_label"]) for finding in section["findings"]]
        if section["category"] in ("benign", "likely_benign", "negative"):
            # the same three things, run on without their own subheadings: these need the least space
            closing = [text(section["significance"] + " " + section["limitations"]), text(section["follow_up"])]
        else:
            closing = [
                text(section["significance"]),
                *two_columns(
                    ("What it does not tell you", section["limitations"]), ("Recommended next steps", section["follow_up"])
                ),
            ]
        # A section of up to three findings moves to the next page whole. A longer one keeps its heading with the first finding
        # and its explanation with the last. (A block taller than a page is broken, never clipped.)
        if len(cards) <= 3:
            story.append(KeepTogether([*opening, *(part for one in cards for part in one), *closing]))
        else:
            story.append(KeepTogether([*opening, *cards[0]]))
            for one in cards[1:-1]:
                story.append(KeepTogether(one))
            story.append(KeepTogether([*cards[-1], *closing]))

    story += heading("What to do next")
    story.append(text(frame["follow_up"]))

    # the approval never stands alone on a page: the limitations and the general guidance go with it
    ending: list[Any] = [
        Heading("Limitations of this test", h2),
        text(frame["limitations"]),
        Heading("General guidance", h2),
        text(frame["general_guidance"]),
        text(frame["full_report_note"]),
    ]
    if approval is None:
        ending += [Heading("Approval", h2), text("Not approved. This draft carries no signature.")]
        if synthetic:
            ending.append(text(SYNTHETIC_NO_APPROVAL, h3))
    elif synthetic:
        # no clinician, registration number, hospital, approval time or signature wording: there was no clinical approval
        ending += [
            Heading("Test record", h2),
            text(SYNTHETIC_NO_APPROVAL, h3),
            grid(
                [
                    ("Report version and status", f"Version {version} - {status}"),
                    ("Test record reference", verification_reference(content)),
                ],
                columns=3,
            ),
        ]
    else:
        ending += [
            Heading("Approval and verification", h2),
            grid(
                [
                    ("Approved by", approval["full_name"]),
                    ("Registration number", approval["registration_number"]),
                    ("Hospital or laboratory", approval["hospital"]),
                    ("Approved at", approval["approved_at"]),
                    ("Report version and status", f"Version {version} - {status}"),
                    ("Verification reference", verification_reference(content)),
                ],
                columns=3,
            ),
            Spacer(1, 1.5 * mm),
            text(frame["signature_statement"]),
        ]
    story.append(KeepTogether(ending))

    logo = ImageReader(str(LOGO_PATH))

    def fitting(value: str, font: str, size: float, room: float) -> float:
        needed = stringWidth(value, font, size)
        return size if needed <= room else size * room / needed

    def patient_line(canvas: Any, rule: float) -> None:
        """Who the later pages belong to: a quiet band under the letterhead, the name never cut short."""
        parts = [("Patient", patient["name"]), ("Date of birth", patient["date_of_birth"]), ("Reference", reference)]
        gap, pad, size = 7 * mm, 2.5 * mm, 8.2
        used = sum(stringWidth(f"{n}  ", "Helvetica", size) + stringWidth(v, "Helvetica-Bold", size) for n, v in parts)
        room = width - 2 * pad - gap * (len(parts) - 1)
        size = size if used <= room else size * room / used
        canvas.setFillColor(wash)
        canvas.rect(margin, rule - 5.4 * mm, width, 4.8 * mm, stroke=0, fill=1)
        x, y = margin + pad, rule - 3.9 * mm
        for name, value in parts:
            canvas.setFillColor(grey)
            canvas.setFont("Helvetica", size)
            canvas.drawString(x, y, f"{name}  ")
            x += stringWidth(f"{name}  ", "Helvetica", size)
            canvas.setFillColor(navy)
            canvas.setFont("Helvetica-Bold", size)
            canvas.drawString(x, y, value)
            x += stringWidth(value, "Helvetica-Bold", size) + gap

    def letterhead(canvas: Any, page: int) -> None:
        canvas.setFillColor(blue)
        for x in (0, width_page - 2.4 * mm):
            canvas.rect(x, 0, 2.4 * mm, height_page, stroke=0, fill=1)
        # the logo, whole file at its own proportions, clipped to its artwork
        left, top, right, bottom = _LOGO_ARTWORK
        logo_height = 17 * mm
        scale = logo_height / (bottom - top)
        x, y = margin, height_page - 12 * mm - logo_height
        canvas.saveState()
        clip = canvas.beginPath()
        clip.rect(x, y, (right - left) * scale, logo_height)
        canvas.clipPath(clip, stroke=0, fill=0)
        side = _LOGO_PIXELS * scale
        canvas.drawImage(logo, x - left * scale, y - (_LOGO_PIXELS - bottom) * scale, width=side, height=side)
        canvas.restoreState()
        top_line = height_page - 16 * mm
        room = width - (right - left) * scale - 6 * mm  # what the logo leaves
        canvas.setFillColor(navy)
        canvas.setFont("Helvetica-Bold", fitting(laboratory["name"], "Helvetica-Bold", 12, room))
        canvas.drawRightString(width_page - margin, top_line, laboratory["name"])
        canvas.setFillColor(grey)
        for number, part in enumerate(laboratory["address"].splitlines()[:5], start=1):
            canvas.setFont("Helvetica", fitting(part.strip(), "Helvetica", 8.2, room))
            canvas.drawRightString(width_page - margin, top_line - 4 * mm * number, part.strip())
        rule = height_page - header_height + 4 * mm
        canvas.setStrokeColor(blue)
        canvas.setLineWidth(1.1)
        canvas.line(margin, rule, width_page - margin, rule)
        if page > 1:
            patient_line(canvas, rule)

    class Numbered(Canvas):  # type: ignore[misc]
        """Two passes, so that every footer can say how many pages there are."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            for state in self._pages:
                self.__dict__.update(state)
                self.saveState()
                self.setStrokeColor(line)
                self.setLineWidth(0.6)
                self.line(margin, 15 * mm, width_page - margin, 15 * mm)
                self.setFont("Helvetica", 7.6)
                self.setFillColor(grey)
                self.drawCentredString(
                    width_page / 2,
                    10.5 * mm,
                    f"{reference}  |  Version {version}  |  {status}  |  Page {self._pageNumber} of {len(self._pages)}",
                )
                self.restoreState()
                if synthetic:
                    # drawn last and see-through, so that no shaded box can hide it and the text under it stays readable
                    self.saveState()
                    self.setFillColor(colors.HexColor("#9b1c1c"))
                    self.setFillAlpha(0.12)
                    # corner to corner of every page, whatever its content
                    span = 0.82 * math.hypot(width_page, height_page)
                    size = span / stringWidth(SYNTHETIC_WATERMARK, "Helvetica-Bold", 1)
                    self.setFont("Helvetica-Bold", size)
                    self.translate(width_page / 2, height_page / 2)
                    self.rotate(math.degrees(math.atan2(height_page, width_page)))
                    self.drawCentredString(0, -size / 3, SYNTHETIC_WATERMARK)
                    self.restoreState()
                super().showPage()
            super().save()

    def furniture(canvas: Any, document: Any) -> None:
        canvas.saveState()
        if approval is None and not synthetic:  # synthetic pages carry the one watermark; the draft banner stays
            canvas.setFont("Helvetica-Bold", 54)
            canvas.setFillColor(colors.HexColor("#f0d4d4"))
            canvas.translate(width_page / 2, height_page / 2)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, "NOT APPROVED")
            canvas.restoreState()
            canvas.saveState()
        letterhead(canvas, document.page)
        canvas.restoreState()

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=margin - 6,  # the frame adds 6pt of padding on each side
        rightMargin=margin - 6,
        topMargin=header_height + 1 * mm,  # clear of the patient line on later pages
        bottomMargin=footer_height,
        title=f"Patient genetic report {reference}",
        author=laboratory["name"],
        subject=SYNTHETIC_WATERMARK if synthetic else "Genetic test results",
    ).build(story, onFirstPage=furniture, onLaterPages=furniture, canvasmaker=Numbered)
    return buffer.getvalue()
