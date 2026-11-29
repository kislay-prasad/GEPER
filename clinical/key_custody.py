"""
D-09 (founder decision, final): TWO DISTINCT CUSTODIANS for key access, neither acting alone.

WHAT IS PROTECTED. The Fernet key list that encrypts every staff member's stored TOTP secret (`CLINICAL_TOTP_SECRET_KEYS` until D-09).
Whoever holds that key and read access to the `users` table can generate every staff member's second-factor codes. In production the
service therefore accepts the key ONLY as TWO SHARES in two SEPARATELY MOUNTED files:

    CLINICAL_TOTP_KEY_SHARE_A_FILE   -> custodian 1's file        CLINICAL_TOTP_KEY_SHARE_B_FILE   -> custodian 2's file

THE SPLIT (2-of-2, information-theoretically secure, no cryptography of our own beyond XOR). P is the UTF-8 text of the Fernet key list
(comma-separated, as the service always read it). Share A is `len(P)` bytes from the operating system's CSPRNG (`secrets`); share B is
`P XOR A`. Either share ALONE is uniformly random bytes independent of P (a one-time pad): it carries no information about the key, so
neither custodian, nor anyone who steals one file, nor a backup of one volume, can decrypt anything. Both are needed. The shares carry
the length of P (about 44 bytes per key); that is the only thing either reveals, and it is not secret.

WHAT THE FILES CONTAIN (ASCII, one `name=value` per line): a header, a random 128-bit `set` id that ties the two files of one split
together, the `share` letter, `len`, a `tag` and the share's `data`. The tag is `SHA-256("geper-key-custody-v1" || set || P)`, the same
in both files. It exists so that a TAMPERED, TRUNCATED, SWAPPED or MISMATCHED share is REFUSED instead of silently producing a different
key (any 32 random bytes are a syntactically valid Fernet key, so without it a flipped bit would be accepted and every stored secret
would then fail to decrypt). It does not weaken the split: recovering P from the tag alone is a SHA-256 preimage search over a 256-bit
random key.

WHAT SOFTWARE CANNOT ENFORCE. That the two files are held by two different PEOPLE, on two different media, and are mounted from
different places. The service verifies that BOTH shares are present and combine to a valid key (it refuses to start, and fails
readiness, otherwise); it cannot know who put them there. That is an operating procedure with an audit trail, written in
docs/CLINICAL_DEPLOYMENT.md ("Multi-factor authentication key: two custodians"). The shares are mounted into the container as two files
(compose secrets); the deployer is expected to keep them in two separate secret stores.

NOTHING HERE PRINTS KEY MATERIAL. Errors name the check that failed and never a value. The command line writes shares only to files it
creates itself (mode 0600, refusing to overwrite, refusing the same path twice) and never to stdout or stderr.

    python -m clinical.key_custody split   --generate --share-a PATH_A --share-b PATH_B     # a NEW key; nobody ever sees it
    python -m clinical.key_custody split   --keys-file KEYFILE --share-a PATH_A --share-b PATH_B   # split an existing key list
    python -m clinical.key_custody combine --share-a PATH_A --share-b PATH_B --out KEYFILE  # both custodians, break-glass only
    python -m clinical.key_custody verify  --share-a PATH_A [--share-b PATH_B]              # one share: well-formed; both: they combine
    python -m clinical.key_custody rotate  --share-a A --share-b B --out-a A2 --out-b B2     # new key FIRST, old kept (MultiFernet), re-split
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import os
import pathlib
import secrets
import stat
import sys
from typing import Callable, Dict, List, Optional, Tuple

SHARE_A_FILE_ENV = "CLINICAL_TOTP_KEY_SHARE_A_FILE"
SHARE_B_FILE_ENV = "CLINICAL_TOTP_KEY_SHARE_B_FILE"

#: D-09: the old single-key setting is accepted ONLY while this is True. It is False in production, readable by no environment variable,
#: and exists only so that the older test suites, which configure `CLINICAL_TOTP_SECRET_KEYS` directly, run unchanged (pinned True in the
#: two conftests, each with its own MonkeyPatch). A structural test proves the default is False and that the pins live only there.
LEGACY_SINGLE_KEY_ACCEPTED = False

_HEADER = "GEPER-KEY-SHARE v1"
_TAG_DOMAIN = b"geper-key-custody-v1"
_MAX_SHARE_FILE_BYTES = 16384


class KeyCustodyError(Exception):
    """A share is missing, malformed, tampered, mismatched, or the two do not combine to a valid key. FIXED TEXT: it never contains share
    data, key material or a path's contents."""


def _fernet_key_problem(key: str) -> Optional[str]:
    try:
        raw = base64.urlsafe_b64decode(key.encode("ascii"))
    except Exception:  # noqa: BLE001
        return "is not url-safe base64"
    if len(raw) != 32:
        return "is not 32 bytes"
    return None


def parse_key_list(keys_text: str) -> List[str]:
    """The Fernet keys in a comma-separated list, each checked (never quoted back). Raises KeyCustodyError."""
    keys = [k.strip() for k in keys_text.split(",") if k.strip()]
    if not keys:
        raise KeyCustodyError("The key list holds no key.")
    for position, key in enumerate(keys, start=1):
        if _fernet_key_problem(key):
            raise KeyCustodyError(f"Key {position} in the list is not a valid Fernet key.")
    return keys


def _tag(set_id: bytes, payload: bytes) -> str:
    return hashlib.sha256(_TAG_DOMAIN + b"\x00" + set_id + b"\x00" + payload).hexdigest()


def _xor(left: bytes, right: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(left, right))


def _render(letter: str, set_id: bytes, length: int, tag: str, data: bytes) -> str:
    return (
        f"{_HEADER}\nset={set_id.hex()}\nshare={letter}\nlen={length}\ntag={tag}\n"
        f"data={base64.urlsafe_b64encode(data).decode('ascii')}\n"
    )


def split(keys_text: str, *, random_bytes: Callable[[int], bytes] = secrets.token_bytes) -> Tuple[str, str]:
    """Split a Fernet key list into (share A text, share B text). `random_bytes` is injectable for tests only; production uses `secrets`."""
    keys = parse_key_list(keys_text)
    payload = ",".join(keys).encode("utf-8")
    pad = random_bytes(len(payload))
    if len(pad) != len(payload):
        raise KeyCustodyError("The random source returned the wrong number of bytes.")
    set_id = random_bytes(16)
    tag = _tag(set_id, payload)
    return (
        _render("A", set_id, len(payload), tag, pad),
        _render("B", set_id, len(payload), tag, _xor(payload, pad)),
    )


def generate_key_list() -> str:
    """One new Fernet key (never printed by this module's command line)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def _parse_share(text: str) -> Dict[str, str]:
    if not isinstance(text, str) or len(text) > _MAX_SHARE_FILE_BYTES:
        raise KeyCustodyError("A key share is malformed.")
    lines = text.strip("\n").split("\n")
    if not lines or lines[0] != _HEADER:
        raise KeyCustodyError("A key share is malformed.")
    fields: Dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition("=")
        if not sep or name in fields or name not in ("set", "share", "len", "tag", "data"):
            raise KeyCustodyError("A key share is malformed.")
        fields[name] = value
    if set(fields) != {"set", "share", "len", "tag", "data"} or fields["share"] not in ("A", "B"):
        raise KeyCustodyError("A key share is malformed.")
    try:
        bytes.fromhex(fields["set"])
        int(fields["len"])
        base64.urlsafe_b64decode(fields["data"].encode("ascii"))
        bytes.fromhex(fields["tag"])
    except Exception:  # noqa: BLE001 -- every parse failure is the same refusal, never quoted
        raise KeyCustodyError("A key share is malformed.") from None
    if len(fields["set"]) != 32 or len(fields["tag"]) != 64 or int(fields["len"]) != len(
        base64.urlsafe_b64decode(fields["data"].encode("ascii"))
    ):
        raise KeyCustodyError("A key share is malformed.")
    return fields


def check_share(text: str) -> Tuple[str, str]:
    """(letter, set id) of a well-formed share. Reveals nothing about the key. Raises KeyCustodyError."""
    fields = _parse_share(text)
    return fields["share"], fields["set"]


def combine(share_a: str, share_b: str) -> str:
    """The Fernet key list text from the two shares, or KeyCustodyError: not an A and a B, different sets, different lengths or tags, a
    tampered share (the tag does not match), or a result that is not a list of valid Fernet keys."""
    first, second = _parse_share(share_a), _parse_share(share_b)
    if first["share"] != "A" or second["share"] != "B":
        raise KeyCustodyError("Share A and share B are both required, one of each.")
    if first["set"] != second["set"]:
        raise KeyCustodyError("The two key shares are not from the same split.")
    if first["len"] != second["len"] or first["tag"] != second["tag"]:
        raise KeyCustodyError("The two key shares do not match.")
    pad = base64.urlsafe_b64decode(first["data"].encode("ascii"))
    masked = base64.urlsafe_b64decode(second["data"].encode("ascii"))
    payload = _xor(pad, masked)
    if not hmac.compare_digest(_tag(bytes.fromhex(first["set"]), payload), first["tag"]):
        raise KeyCustodyError("The key shares do not combine to the key they were made from (a share is wrong, damaged or altered).")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        raise KeyCustodyError("The key shares do not combine to a valid key.") from None
    parse_key_list(text)
    return text


# ─── the service side ────────────────────────────────────────────────────────────────────────────────────────────────────────────


def _read_share_file(path: str) -> str:
    try:
        size = os.stat(path).st_size
        if size > _MAX_SHARE_FILE_BYTES:
            raise KeyCustodyError("A key share file is malformed.")
        with open(path, "r", encoding="ascii") as handle:
            return handle.read()
    except KeyCustodyError:
        raise
    except Exception as exc:  # noqa: BLE001 -- the path may be sensitive layout; name the failure class only
        raise KeyCustodyError(f"A key share file cannot be read ({type(exc).__name__}).") from None


_CACHE: Dict[Tuple[str, str], Tuple[Tuple[int, int, int, int], str]] = {}


def configured_paths(environ: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    env = os.environ if environ is None else environ
    return env.get(SHARE_A_FILE_ENV, "").strip(), env.get(SHARE_B_FILE_ENV, "").strip()


def key_list_from_environment(environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """
    The Fernet key list from the two configured share files, or None when NEITHER variable is set. Exactly one set, an unreadable or
    unequal pair, or shares that do not combine: KeyCustodyError (the caller fails closed). The combined key lives only in this
    process's memory (cached while both files are unchanged: the request path calls this per request).
    """
    path_a, path_b = configured_paths(environ)
    if not path_a and not path_b:
        return None
    if not path_a or not path_b:
        raise KeyCustodyError("Both key shares are required: exactly one of the two share files is configured.")
    if os.path.realpath(path_a) == os.path.realpath(path_b):
        raise KeyCustodyError("The two key share files are the same file.")
    stamp = []
    for path in (path_a, path_b):
        try:
            st = os.stat(path)
        except OSError as exc:
            raise KeyCustodyError(f"A key share file cannot be read ({type(exc).__name__}).") from None
        stamp.extend((st.st_mtime_ns, st.st_size))
    signature = (stamp[0], stamp[1], stamp[2], stamp[3])
    cached = _CACHE.get((path_a, path_b))
    if cached is not None and cached[0] == signature:
        return cached[1]
    keys_text = combine(_read_share_file(path_a), _read_share_file(path_b))
    _CACHE[(path_a, path_b)] = (signature, keys_text)
    return keys_text


def configuration_problem(environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """
    Why the key custody is not correctly configured, or None. A pure check (no network). PRODUCTION CONFIGURATION (the legacy pin off):
    both share files, combining to a valid key, and NOT ALSO the old single-key variable. While the legacy pin is on (older test suites)
    nothing is reported. Used by `/readyz` and, for the share cases, at start-up (`require_valid_configuration`). The text names the
    check and the variable, never a value.
    """
    env = os.environ if environ is None else environ
    if LEGACY_SINGLE_KEY_ACCEPTED:
        return None
    return _problem(env, require_shares=True)


def _problem(env: Dict[str, str], *, require_shares: bool) -> Optional[str]:
    path_a, path_b = configured_paths(env)
    legacy = env.get("CLINICAL_TOTP_SECRET_KEYS", "").strip() or env.get("CLINICAL_TOTP_SECRET_KEYS_FILE", "").strip()
    if legacy:
        return (
            "CLINICAL_TOTP_SECRET_KEYS is set: the single-key form is no longer accepted; the key must be two shares in "
            f"{SHARE_A_FILE_ENV} and {SHARE_B_FILE_ENV} (docs/CLINICAL_DEPLOYMENT.md, two custodians)."
        )
    if not path_a and not path_b:
        return (
            f"The TOTP key is not configured: {SHARE_A_FILE_ENV} and {SHARE_B_FILE_ENV} are both required."
            if require_shares
            else None
        )
    try:
        key_list_from_environment(env)
    except KeyCustodyError as exc:
        return str(exc)
    return None


def require_valid_configuration() -> None:
    """START-UP REFUSAL for a PARTIAL or INVALID share configuration (one share only, unreadable files, shares that do not combine, or
    both forms at once). An entirely absent key, or the old single key alone, is a readiness failure (and a refusal by the data layer and
    the container entrypoint), not an import-time one: importing the application must stay possible in a development shell that still
    exports the old variable. A no-op while the legacy pin is on."""
    if LEGACY_SINGLE_KEY_ACCEPTED:
        return
    if not any(configured_paths()):
        return  # no share configured: the old single key alone is refused by the DAO, `/readyz` and the entrypoint, not by an import
    problem = _problem(dict(os.environ), require_shares=False)
    if problem:
        raise SystemExit(f"clinical: refusing to start: {problem}")


# ─── command line ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


def _create_private_file(path: str, text: str) -> None:
    """Create `path` (mode 0600, never overwriting) holding `text`. Nothing is printed."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(text)
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def _read_text(path: str) -> str:
    return pathlib.Path(path).read_text(encoding="utf-8")


def _distinct(paths: List[str]) -> None:
    resolved = [os.path.realpath(p) for p in paths]
    if len(set(resolved)) != len(resolved):
        raise KeyCustodyError("The output paths must be different files.")
    for path in paths:
        if os.path.lexists(path):
            raise KeyCustodyError("An output path already exists; nothing is overwritten.")


def _cmd_split(args: argparse.Namespace) -> int:
    if bool(args.generate) == bool(args.keys_file):
        raise KeyCustodyError("Give exactly one of --generate and --keys-file.")
    _distinct([args.share_a, args.share_b])
    keys_text = generate_key_list() if args.generate else _read_text(args.keys_file)
    share_a, share_b = split(keys_text)
    assert combine(share_a, share_b) == ",".join(parse_key_list(keys_text))
    _create_private_file(args.share_a, share_a)
    try:
        _create_private_file(args.share_b, share_b)
    except BaseException:
        os.unlink(args.share_a)
        raise
    print(f"wrote share A and share B (mode 0600); keys: {len(parse_key_list(keys_text))}", file=sys.stderr)
    return 0


def _cmd_combine(args: argparse.Namespace) -> int:
    _distinct([args.out])
    keys_text = combine(_read_text(args.share_a), _read_text(args.share_b))
    _create_private_file(args.out, keys_text + "\n")
    print(f"wrote the key list to the --out file (mode 0600); keys: {len(parse_key_list(keys_text))}", file=sys.stderr)
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    modes = []
    for path in (args.share_a, args.share_b):
        if path:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if mode & 0o077:
                modes.append(f"{os.path.basename(path)} mode is {mode:o} (group/world access)")
    if args.share_b:
        keys_text = combine(_read_text(args.share_a), _read_text(args.share_b))
        print(f"ok: the two shares combine to {len(parse_key_list(keys_text))} valid key(s)", file=sys.stderr)
    else:
        letter, set_id = check_share(_read_text(args.share_a))
        print(f"ok: a well-formed share {letter} of set {set_id[:8]}; it cannot be used without the other share", file=sys.stderr)
    for note in modes:
        print(f"warning: {note}", file=sys.stderr)
    return 0


def _cmd_rotate(args: argparse.Namespace) -> int:
    _distinct([args.out_a, args.out_b])
    old = combine(_read_text(args.share_a), _read_text(args.share_b))
    rotated = generate_key_list() + "," + old if not args.drop_old else generate_key_list()
    share_a, share_b = split(rotated)
    _create_private_file(args.out_a, share_a)
    try:
        _create_private_file(args.out_b, share_b)
    except BaseException:
        os.unlink(args.out_a)
        raise
    print(
        f"wrote the re-split key list (new key first{'' if args.drop_old else ', old keys kept'}); keys: {len(parse_key_list(rotated))}",
        file=sys.stderr,
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m clinical.key_custody",
        description="Two-custodian split of the TOTP secret-encryption key (D-09). Never prints key material.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("split", help="split a key list into two share files")
    p.add_argument("--generate", action="store_true", help="make a NEW key (never shown) and write only its two shares")
    p.add_argument("--keys-file", help="a file holding the Fernet key list to split")
    p.add_argument("--share-a", required=True)
    p.add_argument("--share-b", required=True)
    p = sub.add_parser("combine", help="write the key list to a file (both custodians present; break-glass)")
    p.add_argument("--share-a", required=True)
    p.add_argument("--share-b", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("verify", help="check one share is well-formed, or that two shares combine")
    p.add_argument("--share-a", required=True)
    p.add_argument("--share-b")
    p = sub.add_parser("rotate", help="new key first, old keys kept, re-split to new share files (both custodians present)")
    p.add_argument("--share-a", required=True)
    p.add_argument("--share-b", required=True)
    p.add_argument("--out-a", required=True)
    p.add_argument("--out-b", required=True)
    p.add_argument("--drop-old", action="store_true", help="discard the old keys (only after every stored secret was re-encrypted)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    handlers = {"split": _cmd_split, "combine": _cmd_combine, "verify": _cmd_verify, "rotate": _cmd_rotate}
    try:
        return handlers[args.command](args)
    except KeyCustodyError as exc:
        print(f"clinical.key_custody: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"clinical.key_custody: file error ({type(exc).__name__})", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
