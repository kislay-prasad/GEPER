"""
AUTH-14 (founder decision, Option A): the PASSWORD POLICY, in one place, with no database and no network.

THE POLICY (every path that sets a password applies it; see `DataAccess._enforce_password_policy`):

  * MINIMUM LENGTH: 12 characters. WHAT IS COUNTED: Unicode CODE POINTS of the password after NFKC normalisation (so a composed and a
    decomposed "e with acute" count the same, and a full-width letter counts as the letter it folds to). Bytes are not counted for the
    minimum, and nothing is trimmed: a space is a character like any other.
  * LONG PASSPHRASES: up to 1024 BYTES of UTF-8 are accepted (`MAX_PASSWORD_BYTES`). bcrypt reads only 72 bytes, so a longer password
    is stored under a versioned pre-hash scheme (`clinical.data_access.BcryptHasher`, prefix `$gs256$`); nothing is silently truncated.
  * COMMON / COMPROMISED PASSWORDS ARE REFUSED against a LOCAL blocklist (`clinical/blocked_credentials.txt`, provenance in its header,
    ~99,000 entries, loaded once, integrity-checked against the digest in its own header). NO OUTBOUND CALL IS EVER MADE: a patient's or a
    staff member's password never leaves the process (this is why a "breached-password API" was not used). Matching is on the NFKC +
    case-folded form, and ALSO on the form with whitespace removed and with a trailing run of digits and punctuation removed, so
    "Password1234!" and "i love you 99" are refused with the words they are made of.
  * A password may not BE the account e-mail address, its local part (before the "@"), or the organisation's name (same matching
    forms, so "jane.doe2024" is refused for jane.doe@...); and may not be one character repeated.
  * NO EXPIRY. Nothing in this repository reads `password_changed_at` to age a credential out (pinned by a structural test). The only
    forced change is `password_reset_required`: a password an Administrator chose for someone must be replaced by that person before
    any other use of the account (enforced centrally in the session dependencies).

WHAT IS NORMALISED AND WHAT IS NOT. NFKC and case folding are applied ONLY to the comparison and counting forms above. The bytes that
are HASHED are the password exactly as sent (UTF-8), unchanged, so every stored hash keeps verifying. The consequence, stated rather
than hidden: two different encodings of the same visible passphrase are different secrets.

THE SWITCH. `PASSWORD_POLICY_ENFORCED` is a module-level constant, True, readable by no environment variable, setting or role. It exists
only so that the older test suites, which create users with throw-away passwords and are about something else, can be pinned OFF in the
two conftests (exactly as the AUTH-15 mandatory-second-factor switch); a structural test proves the default is True and that the pins live only
there. Only the POLICY (length, blocklist, identity, repetition) is switchable: the structural checks (not empty, at most 1024 bytes)
and the long-passphrase storage are always on.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import pathlib
import re
import sys
import unicodedata
from typing import Iterable, Optional, Sequence

PASSWORD_POLICY_ENFORCED = True

MIN_PASSWORD_CODE_POINTS = 12
MAX_PASSWORD_BYTES = 1024

BLOCKLIST_PATH = pathlib.Path(__file__).resolve().parent / "blocked_credentials.txt"
_BODY_DIGEST_PREFIX = "# body-sha256: "

# The fixed texts. None of them can contain the password, the e-mail address or the organisation name.
MESSAGE_EMPTY = "The password must not be empty."
MESSAGE_TOO_LONG = f"The password must not be longer than {MAX_PASSWORD_BYTES} bytes."
MESSAGE_TOO_SHORT = f"The password must be at least {MIN_PASSWORD_CODE_POINTS} characters long."
MESSAGE_COMMON = "That password is too common or appears in lists of compromised passwords; choose a longer passphrase."
MESSAGE_IDENTITY = "The password must not be based on the account e-mail address or the organisation name."
MESSAGE_REPEATED = "The password must not be one character repeated."
MESSAGE_RULES = (
    f"A password needs at least {MIN_PASSWORD_CODE_POINTS} characters, must not be a common or compromised password, "
    "and must not be based on the e-mail address or the organisation name."
)


class InvalidPasswordError(ValueError):
    """A password this service cannot store or will not accept. The message is fixed text and never contains the password."""


class PasswordPolicyError(InvalidPasswordError):
    """A password refused by the AUTH-14 policy (length, blocklist, identity, repetition)."""


class PasswordPolicyUnavailableError(RuntimeError):
    """The blocklist is missing or fails its integrity check. FAIL CLOSED: no password is set while the policy cannot be applied."""


def normalise(text: str) -> str:
    """NFKC: the form in which length is counted."""
    return unicodedata.normalize("NFKC", text)


def comparison_form(text: str) -> str:
    """NFKC, case-folded, NFKC again (case folding can denormalise). The form in which blocklist and identity matches are made."""
    return unicodedata.normalize("NFKC", normalise(text).casefold())


def code_point_count(password: str) -> int:
    return len(normalise(password))


_TRAILING = re.compile(r"[\W\d_]+$")
_WHITESPACE = re.compile(r"\s+")


def candidate_forms(text: str) -> frozenset[str]:
    """The forms of `text` a match is attempted on: the comparison form, without whitespace, and each without a trailing run of
    digits/punctuation (when something is left)."""
    base = comparison_form(text)
    forms = {base}
    squeezed = _WHITESPACE.sub("", base)
    if squeezed:
        forms.add(squeezed)
    for form in tuple(forms):
        stripped = _TRAILING.sub("", form)
        if stripped:
            forms.add(stripped)
    forms.discard("")
    return frozenset(forms)


def _read_blocklist(path: pathlib.Path) -> frozenset[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PasswordPolicyUnavailableError(f"the password blocklist cannot be read ({type(exc).__name__})") from None
    lines = text.split("\n")
    marker = next((i for i, line in enumerate(lines) if line.startswith(_BODY_DIGEST_PREFIX)), None)
    if marker is None:
        raise PasswordPolicyUnavailableError("the password blocklist fails its integrity check")
    declared = lines[marker][len(_BODY_DIGEST_PREFIX) :].strip()
    body = lines[marker + 1 :]  # everything after the digest line is an entry (an entry may itself begin with '#')
    if body and body[-1] == "":
        body.pop()
    actual = hashlib.sha256(("\n".join(body) + "\n").encode("utf-8")).hexdigest()
    if declared != actual or not body:
        raise PasswordPolicyUnavailableError("the password blocklist fails its integrity check")
    return frozenset(body)


@functools.lru_cache(maxsize=1)
def blocklist() -> frozenset[str]:
    """The blocklist: loaded once, integrity-checked on load (fail closed)."""
    return _read_blocklist(BLOCKLIST_PATH)


def is_common_password(password: str) -> bool:
    common = blocklist()
    return any(form in common for form in candidate_forms(password))


def _identity_forms(email: Optional[str], org_name: Optional[str]) -> frozenset[str]:
    values: list[str] = []
    if isinstance(email, str) and email.strip():
        values.append(email)
        values.append(email.split("@", 1)[0])
    if isinstance(org_name, str) and org_name.strip():
        values.append(org_name)
    out: set[str] = set()
    for value in values:
        out.update(candidate_forms(value))
    return frozenset(f for f in out if len(f) >= 3)


def check_password(password: str, *, email: Optional[str] = None, org_name: Optional[str] = None) -> None:
    """Raise `PasswordPolicyError` (fixed text) if `password` breaks the policy. Applies nothing while the pin is OFF."""
    if not PASSWORD_POLICY_ENFORCED:
        return
    if code_point_count(password) < MIN_PASSWORD_CODE_POINTS:
        raise PasswordPolicyError(MESSAGE_TOO_SHORT)
    if len(set(password)) == 1:
        raise PasswordPolicyError(MESSAGE_REPEATED)
    identity = _identity_forms(email, org_name)
    if identity and candidate_forms(password) & identity:
        raise PasswordPolicyError(MESSAGE_IDENTITY)
    if is_common_password(password):
        raise PasswordPolicyError(MESSAGE_COMMON)


# ─── building the derived blocklist (reproducible; the sources are public and named in the file header) ─────────────────────────


def derive_entries(sources: Iterable[str]) -> list[str]:
    """Normalised (NFKC, case-folded), de-duplicated, sorted entries from raw source texts. Entries with control characters or longer
    than 128 code points are dropped."""
    entries: set[str] = set()
    for text in sources:
        for line in text.splitlines():
            word = comparison_form(line.strip())
            if word and len(word) <= 128 and not any(unicodedata.category(c).startswith("C") for c in word):
                entries.add(word)
    return sorted(entries)


def render_blocklist(entries: Sequence[str], header_lines: Sequence[str]) -> str:
    body = "\n".join(entries) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    head = "\n".join(h if h.startswith("#") else f"# {h}" for h in header_lines)
    return f"{head}\n{_BODY_DIGEST_PREFIX}{digest}\n{body}"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m clinical.password_policy",
        description="Rebuild clinical/blocked_credentials.txt from public source lists (operator tool; no network access).",
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--header", required=True, help="a text file whose lines become the provenance header")
    parser.add_argument("sources", nargs="+")
    args = parser.parse_args(argv)
    entries = derive_entries(pathlib.Path(p).read_text(encoding="utf-8") for p in args.sources)
    header = pathlib.Path(args.header).read_text(encoding="utf-8").splitlines()
    pathlib.Path(args.out).write_text(render_blocklist(entries, header), encoding="utf-8")
    print(f"wrote {len(entries)} entries", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
