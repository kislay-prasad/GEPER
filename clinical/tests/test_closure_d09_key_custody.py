"""
D-09, FOUNDER DECISION (final): two DISTINCT custodians for key access, neither acting alone. This file is the KEY-ACCESS half (the
MFA-recovery half is test_closure_d09_two_custodian.py).

The TOTP secret-encryption key (a Fernet key list) is accepted ONLY as TWO SHARES in two separately mounted files
(CLINICAL_TOTP_KEY_SHARE_A_FILE / _B_FILE). Proved here, without a database unless stated:

  * split / combine round trip, many keys, the CLI;
  * ONE SHARE ALONE REVEALS NOTHING: statistically uniform, independent of the key, and useless as a key (a stored token is not
    decryptable with it); each is a one-time-pad share;
  * wrong / swapped / mismatched / tampered / truncated shares are refused (the tag), the same file twice is refused;
  * the CLI writes mode 0600, never overwrites, never prints key material;
  * the service refuses ONE share, mismatched shares, the old single key, both forms at once; it starts and encrypts with two good shares;
    `/readyz` fails by name; start-up is refused for a partial configuration;
  * no key material in logs, exceptions or audit; the legacy pin defaults to OFF and is set only by the two conftests.

WHAT SOFTWARE CANNOT ENFORCE: that the two files are held by two different PEOPLE. See docs/CLINICAL_DEPLOYMENT.md.
"""

import base64
import logging
import os
import pathlib
import re
import stat
import subprocess
import sys

import pytest

from clinical import key_custody
from clinical.data_access import BcryptHasher, ConfigurationError, DataAccess, FernetSecretCipher, default_secret_cipher
from clinical.key_custody import KeyCustodyError, combine, split
from clinical.tests.test_privilege_boundary import conn, dao, seeded, tenant  # noqa: F401  (fixtures)
from clinical.tests.test_stab_data11_tenant_isolation import world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def _write(path: pathlib.Path, text: str) -> str:
    path.write_text(text, encoding="ascii")
    os.chmod(path, 0o600)
    return str(path)


def _field(share: str, name: str) -> str:
    return re.search(rf"^{name}=(.*)$", share, re.M).group(1)


def _data(share: str) -> bytes:
    return base64.urlsafe_b64decode(_field(share, "data"))


def _with_data(share: str, data: bytes) -> str:
    return re.sub(r"^data=.*$", "data=" + base64.urlsafe_b64encode(data).decode("ascii"), share, flags=re.M)


@pytest.fixture()
def shares_env(tmp_path, monkeypatch):
    """Two good share files and the environment pointing at them; the legacy pin is OFF (the production state)."""
    monkeypatch.setattr(key_custody, "LEGACY_SINGLE_KEY_ACCEPTED", False)
    key = _key()
    a, b = split(key)
    pa, pb = _write(tmp_path / "share_a", a), _write(tmp_path / "share_b", b)
    monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_A_FILE", pa)
    monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", pb)
    monkeypatch.delenv("CLINICAL_TOTP_SECRET_KEYS", raising=False)
    monkeypatch.delenv("CLINICAL_TOTP_SECRET_KEYS_FILE", raising=False)
    return {"key": key, "a": a, "b": b, "pa": pa, "pb": pb, "dir": tmp_path}


# ═══════════════════════════════════════════════════════════════════════════
# 1. THE SPLIT
# ═══════════════════════════════════════════════════════════════════════════


class TestSplitAndCombine:
    def test_round_trip_for_one_and_for_several_keys(self):
        for count in (1, 2, 5):
            keys = ",".join(_key() for _ in range(count))
            a, b = split(keys)
            assert combine(a, b) == keys
            assert key_custody.parse_key_list(combine(a, b)) == keys.split(",")

    def test_the_combined_key_really_decrypts_what_the_original_encrypted(self):
        key = _key()
        token = FernetSecretCipher([key]).encrypt("JBSWY3DPEHPK3PXP")
        a, b = split(key)
        assert FernetSecretCipher(combine(a, b).split(",")).decrypt(token) == "JBSWY3DPEHPK3PXP"

    def test_a_key_that_is_not_a_fernet_key_cannot_be_split(self):
        for bad in ("", "   ", "not-a-key", base64.urlsafe_b64encode(b"x" * 31).decode(), _key() + ",broken"):
            with pytest.raises(KeyCustodyError) as refused:
                split(bad)
            assert bad.strip() == "" or bad not in str(refused.value)

    def test_the_share_format_is_ascii_and_names_no_key(self):
        key = _key()
        a, b = split(key)
        for share, letter in ((a, "A"), (b, "B")):
            assert share.isascii() and share.startswith("GEPER-KEY-SHARE v1\n") and f"share={letter}" in share
            assert key not in share
        assert _field(a, "set") == _field(b, "set") and _field(a, "tag") == _field(b, "tag") and _field(a, "set") != _field(split(key)[0], "set")


class TestOneShareAloneRevealsNothing:
    def test_a_share_is_uniform_random_bytes_whatever_the_key(self):
        """Chi-square on the byte values of share A and share B over many splits of the SAME key (255 degrees of freedom; 330 is the
        0.1% critical value). A one-time-pad share is uniform; a share that leaked the key's own (base64) byte pattern would not be."""
        key = ",".join([_key(), _key()])
        counts_a, counts_b = [0] * 256, [0] * 256
        rounds = 600
        for _ in range(rounds):
            a, b = split(key)
            for byte in _data(a):
                counts_a[byte] += 1
            for byte in _data(b):
                counts_b[byte] += 1
        total = rounds * len(key)
        expected = total / 256
        for counts in (counts_a, counts_b):
            chi2 = sum((c - expected) ** 2 / expected for c in counts)
            assert chi2 < 330, chi2
            assert max(counts) / expected < 1.6 and min(counts) / expected > 0.5  # no byte value is missing or dominant (base64 text would be)

    def test_a_share_is_independent_of_the_key_the_same_pad_fits_every_key_and_the_other_share_carries_the_difference(self):
        pad_source = iter([bytes(range(44)), bytes(16), bytes(range(44)), bytes(16)])
        k1, k2 = _key(), _key()
        a1, b1 = split(k1, random_bytes=lambda n: next(pad_source))
        a2, b2 = split(k2, random_bytes=lambda n: next(pad_source))
        assert _data(a1) == _data(a2)  # share A is exactly the pad: it does not depend on the key at all
        assert _data(b1) != _data(b2)  # and share B is where the key is
        assert combine(a1, b1) == k1 and combine(a2, b2) == k2

    def test_a_share_alone_decrypts_nothing_and_is_not_even_a_usable_key(self):
        key = _key()
        token = FernetSecretCipher([key]).encrypt("a-totp-secret")
        a, b = split(key)
        for share in (a, b):
            data = _data(share)
            candidates = [
                base64.urlsafe_b64encode(data[:32]).decode("ascii"),  # its first 32 bytes as a Fernet key
                data.decode("latin-1"),
                share,
            ]
            decrypted = False
            for candidate in candidates:
                try:
                    decrypted = FernetSecretCipher([candidate]).decrypt(token) == "a-totp-secret" or decrypted
                except Exception:  # noqa: BLE001 -- refused as a key, or the token does not verify: both mean "nothing decrypted"
                    pass
            assert not decrypted
            with pytest.raises(KeyCustodyError):
                combine(share, share)  # and one share cannot be combined with itself
        with pytest.raises(KeyCustodyError):
            key_custody.parse_key_list(a)

    def test_the_service_will_not_run_on_one_share(self, shares_env, monkeypatch):
        monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_B_FILE")
        with pytest.raises(ConfigurationError) as refused:
            default_secret_cipher()
        assert "Both key shares are required" in str(refused.value)
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", shares_env["pb"])
        monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_A_FILE")
        with pytest.raises(ConfigurationError):
            default_secret_cipher()


class TestWrongMismatchedAndTamperedSharesAreRefused:
    def test_swapped_roles(self):
        a, b = split(_key())
        for bad in ((b, a), (a, a), (b, b)):
            with pytest.raises(KeyCustodyError):
                combine(*bad)

    def test_shares_from_two_different_splits(self):
        key = _key()
        a1, b1 = split(key)
        a2, b2 = split(key)  # the SAME key, a different split: still not a pair
        for bad in ((a1, b2), (a2, b1)):
            with pytest.raises(KeyCustodyError) as refused:
                combine(*bad)
            assert "not from the same split" in str(refused.value)

    def test_every_single_bit_flip_of_either_share_is_refused(self):
        a, b = split(_key() + "," + _key())
        for which in (0, 1):
            share = (a, b)[which]
            data = bytearray(_data(share))
            for position in range(len(data)):
                for bit in (0, 7):
                    tampered = bytearray(data)
                    tampered[position] ^= 1 << bit
                    altered = _with_data(share, bytes(tampered))
                    with pytest.raises(KeyCustodyError) as refused:
                        combine(*((altered, b) if which == 0 else (a, altered)))
                    assert "do not combine to the key" in str(refused.value)

    def test_tampered_metadata_truncation_garbage_and_oversize(self):
        a, b = split(_key())
        broken = [
            a.replace("GEPER-KEY-SHARE v1", "GEPER-KEY-SHARE v2"),
            a.replace("share=A", "share=C"),
            re.sub(r"^len=.*$", "len=999", a, flags=re.M),
            re.sub(r"^tag=.*$", "tag=" + "0" * 64, a, flags=re.M),
            re.sub(r"^set=.*$", "set=" + "0" * 32, a, flags=re.M),
            a + "extra=1\n",
            a.rsplit("\n", 2)[0] + "\n",  # the data line removed
            a[: len(a) // 2],
            "",
            "garbage",
            a + "x" * 20000,
            a.replace("\n", "\r\n"),
        ]
        for share in broken:
            with pytest.raises(KeyCustodyError):
                combine(share, b)
        with pytest.raises(KeyCustodyError):
            combine(a, "")

    def test_errors_never_contain_share_data_or_the_key(self):
        key = _key()
        a, b = split(key)
        data_a, data_b = _field(a, "data"), _field(b, "data")
        for left, right in ((b, a), (a, split(key)[1]), (_with_data(a, bytes(len(_data(a)))), b), ("garbage", b)):
            with pytest.raises(KeyCustodyError) as refused:
                combine(left, right)
            text = str(refused.value)
            assert key not in text and data_a not in text and data_b not in text and _field(a, "tag") not in text

    def test_the_service_refuses_mismatched_and_tampered_files_and_the_same_file_twice(self, shares_env, monkeypatch):
        other_a, other_b = split(shares_env["key"])
        _write(shares_env["dir"] / "other_b", other_b)
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", str(shares_env["dir"] / "other_b"))
        with pytest.raises(ConfigurationError) as refused:
            default_secret_cipher()
        assert "not from the same split" in str(refused.value)
        pathlib.Path(shares_env["pb"]).write_text(_with_data(shares_env["b"], bytes(len(_data(shares_env["b"])))))
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", shares_env["pb"])
        with pytest.raises(ConfigurationError):
            default_secret_cipher()
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", shares_env["pa"])
        with pytest.raises(ConfigurationError) as same:
            default_secret_cipher()
        assert "same file" in str(same.value)
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", str(shares_env["dir"] / "absent"))
        with pytest.raises(ConfigurationError):
            default_secret_cipher()


# ═══════════════════════════════════════════════════════════════════════════
# 2. THE COMMAND LINE
# ═══════════════════════════════════════════════════════════════════════════


def _cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, "-m", "clinical.key_custody", *args],
        capture_output=True, text=True, cwd=str(cwd or ROOT), env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=60,
    )


class TestTheCommandLine:
    def test_generate_writes_two_0600_files_and_prints_no_key_material(self, tmp_path):
        a, b = tmp_path / "a.share", tmp_path / "b.share"
        result = _cli("split", "--generate", "--share-a", str(a), "--share-b", str(b))
        assert result.returncode == 0, result.stderr
        for path in (a, b):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
        combined = combine(a.read_text(), b.read_text())
        key_custody.parse_key_list(combined)
        output = result.stdout + result.stderr
        for secret in (combined, _field(a.read_text(), "data"), _field(b.read_text(), "data")):
            assert secret not in output
        assert result.stdout == ""  # nothing at all on stdout: no key, no share

    def test_split_of_an_existing_key_file_round_trips_through_combine(self, tmp_path):
        key = _key() + "," + _key()
        keys_file = _write(tmp_path / "keys", key + "\n")
        a, b, out = tmp_path / "a", tmp_path / "b", tmp_path / "combined"
        assert _cli("split", "--keys-file", keys_file, "--share-a", str(a), "--share-b", str(b)).returncode == 0
        done = _cli("combine", "--share-a", str(a), "--share-b", str(b), "--out", str(out))
        assert done.returncode == 0 and out.read_text().strip() == key
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
        assert key not in done.stdout + done.stderr

    def test_it_never_overwrites_and_never_writes_the_same_path_twice(self, tmp_path):
        a, b = tmp_path / "a", tmp_path / "b"
        assert _cli("split", "--generate", "--share-a", str(a), "--share-b", str(a)).returncode == 2
        assert not a.exists()
        assert _cli("split", "--generate", "--share-a", str(a), "--share-b", str(b)).returncode == 0
        before = (a.read_bytes(), b.read_bytes())
        again = _cli("split", "--generate", "--share-a", str(a), "--share-b", str(b))
        assert again.returncode == 2 and "already exists" in again.stderr and (a.read_bytes(), b.read_bytes()) == before
        link = tmp_path / "link"
        os.symlink(a, link)
        assert _cli("split", "--generate", "--share-a", str(link), "--share-b", str(tmp_path / "c")).returncode == 2
        assert not (tmp_path / "c").exists()

    def test_exactly_one_of_generate_and_keys_file(self, tmp_path):
        assert _cli("split", "--share-a", str(tmp_path / "a"), "--share-b", str(tmp_path / "b")).returncode == 2
        keys_file = _write(tmp_path / "k", _key())
        assert _cli("split", "--generate", "--keys-file", keys_file, "--share-a", str(tmp_path / "a"), "--share-b", str(tmp_path / "b")).returncode == 2
        assert not (tmp_path / "a").exists()

    def test_verify_one_share_and_two(self, tmp_path):
        a, b = tmp_path / "a", tmp_path / "b"
        _cli("split", "--generate", "--share-a", str(a), "--share-b", str(b))
        single = _cli("verify", "--share-a", str(a))
        assert single.returncode == 0 and "well-formed share A" in single.stderr and "cannot be used without the other" in single.stderr
        both = _cli("verify", "--share-a", str(a), "--share-b", str(b))
        assert both.returncode == 0 and "combine to 1 valid key" in both.stderr
        os.chmod(a, 0o644)
        assert "group/world access" in _cli("verify", "--share-a", str(a), "--share-b", str(b)).stderr
        other_a, other_b = tmp_path / "oa", tmp_path / "ob"
        _cli("split", "--generate", "--share-a", str(other_a), "--share-b", str(other_b))
        mismatch = _cli("verify", "--share-a", str(a), "--share-b", str(other_b))
        assert mismatch.returncode == 2 and "not from the same split" in mismatch.stderr

    def test_rotate_puts_the_new_key_first_keeps_the_old_and_resplits(self, tmp_path):
        a, b = tmp_path / "a", tmp_path / "b"
        _cli("split", "--generate", "--share-a", str(a), "--share-b", str(b))
        old_key = combine(a.read_text(), b.read_text())
        old_token = FernetSecretCipher(old_key.split(",")).encrypt("an-old-secret")
        a2, b2 = tmp_path / "a2", tmp_path / "b2"
        done = _cli("rotate", "--share-a", str(a), "--share-b", str(b), "--out-a", str(a2), "--out-b", str(b2))
        assert done.returncode == 0, done.stderr
        new_list = combine(a2.read_text(), b2.read_text()).split(",")
        assert len(new_list) == 2 and new_list[1] == old_key and new_list[0] != old_key
        cipher = FernetSecretCipher(new_list)
        assert cipher.decrypt(old_token) == "an-old-secret"  # the old secret is still readable
        new_token = cipher.encrypt("a-new-secret")
        with pytest.raises(Exception):  # the OLD key alone cannot read what is encrypted under the new first key
            FernetSecretCipher([old_key]).decrypt(new_token)
        assert _field(a2.read_text(), "set") != _field(a.read_text(), "set")  # a fresh split
        with pytest.raises(KeyCustodyError):
            combine(a.read_text(), b2.read_text())  # old and new shares do not mix
        dropped = _cli("rotate", "--share-a", str(a), "--share-b", str(b), "--out-a", str(tmp_path / "a3"), "--out-b", str(tmp_path / "b3"), "--drop-old")
        assert dropped.returncode == 0 and len(combine((tmp_path / "a3").read_text(), (tmp_path / "b3").read_text()).split(",")) == 1
        assert old_key not in done.stdout + done.stderr + dropped.stdout + dropped.stderr


# ═══════════════════════════════════════════════════════════════════════════
# 3. THE SERVICE
# ═══════════════════════════════════════════════════════════════════════════


class TestTheServiceAcceptsTheKeyOnlyAsTwoShares:
    def test_two_good_shares_give_a_working_cipher_and_no_single_key_is_needed(self, shares_env):
        cipher = default_secret_cipher()
        token = cipher.encrypt("a-totp-secret")
        assert FernetSecretCipher([shares_env["key"]]).decrypt(token) == "a-totp-secret"

    def test_nothing_configured_still_means_none_not_an_error(self, monkeypatch):
        monkeypatch.setattr(key_custody, "LEGACY_SINGLE_KEY_ACCEPTED", False)
        for name in ("CLINICAL_TOTP_KEY_SHARE_A_FILE", "CLINICAL_TOTP_KEY_SHARE_B_FILE", "CLINICAL_TOTP_SECRET_KEYS"):
            monkeypatch.delenv(name, raising=False)
        assert default_secret_cipher() is None

    def test_the_old_single_key_is_refused_in_production_and_accepted_only_under_the_legacy_pin(self, shares_env, monkeypatch):
        monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_A_FILE")
        monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_B_FILE")
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", shares_env["key"])
        with pytest.raises(ConfigurationError) as refused:
            default_secret_cipher()
        assert "no longer accepted" in str(refused.value) and shares_env["key"] not in str(refused.value)
        monkeypatch.setattr(key_custody, "LEGACY_SINGLE_KEY_ACCEPTED", True)  # the explicit legacy pin (what the older suites carry)
        assert default_secret_cipher() is not None

    def test_the_shares_and_the_old_key_together_are_refused_even_under_the_legacy_pin(self, shares_env, monkeypatch):
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", shares_env["key"])
        for pin in (False, True):
            monkeypatch.setattr(key_custody, "LEGACY_SINGLE_KEY_ACCEPTED", pin)
            with pytest.raises(ConfigurationError) as refused:
                default_secret_cipher()
            assert "exactly one" in str(refused.value) and shares_env["key"] not in str(refused.value)

    def test_a_replaced_share_file_is_picked_up_without_a_restart_cache_is_keyed_on_the_files(self, shares_env):
        first = default_secret_cipher()
        key2 = _key()
        a2, b2 = split(key2)
        pathlib.Path(shares_env["pa"]).write_text(a2)
        pathlib.Path(shares_env["pb"]).write_text(b2)
        second = default_secret_cipher()
        assert FernetSecretCipher([key2]).decrypt(second.encrypt("x")) == "x"
        with pytest.raises(Exception):
            FernetSecretCipher([shares_env["key"]]).decrypt(second.encrypt("x"))
        assert first is not second

    def test_no_key_material_reaches_a_log_an_exception_or_the_audit_log(self, shares_env, monkeypatch, caplog):
        caplog.set_level(logging.DEBUG)
        key = shares_env["key"]
        secrets_in_play = [key, _field(shares_env["a"], "data"), _field(shares_env["b"], "data"), _field(shares_env["a"], "tag")]
        messages = []
        default_secret_cipher()  # a good configuration
        for tamper in ("one-share", "mismatch", "garbage"):
            if tamper == "one-share":
                monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_B_FILE")
            elif tamper == "mismatch":
                monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", shares_env["pb"])
                _write(shares_env["dir"] / "x", split(key)[1])
                monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", str(shares_env["dir"] / "x"))
            else:
                _write(shares_env["dir"] / "y", "garbage" + key)
                monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", str(shares_env["dir"] / "y"))
            with pytest.raises(ConfigurationError) as refused:
                default_secret_cipher()
            messages.append(str(refused.value))
            problem = key_custody.configuration_problem()
            assert problem
            messages.append(problem)
        text = "\n".join(messages) + "\n".join(r.getMessage() for r in caplog.records)
        for secret in secrets_in_play:
            assert secret not in text

    def test_configuration_problem_names_the_check_never_a_value(self, shares_env, monkeypatch):
        assert key_custody.configuration_problem() is None
        monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_A_FILE")
        assert "Both key shares are required" in key_custody.configuration_problem()
        monkeypatch.delenv("CLINICAL_TOTP_KEY_SHARE_B_FILE")
        assert "not configured" in key_custody.configuration_problem()
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", shares_env["key"])
        text = key_custody.configuration_problem()
        assert "no longer accepted" in text and shares_env["key"] not in text
        monkeypatch.setattr(key_custody, "LEGACY_SINGLE_KEY_ACCEPTED", True)
        assert key_custody.configuration_problem() is None  # the legacy pin silences the check (older suites)


class TestTheKeyReachesTheRealPathAndLeavesNoTrace:
    def test_an_enrolment_under_two_shares_stores_a_ciphertext_and_the_audit_log_holds_no_key_material(self, shares_env, conn, world):
        """The whole path on a real database: the service builds its cipher from the two files (no injected cipher), enrols a second
        factor, stores a Fernet token (not the secret), and neither the key, a share nor the secret is in any audit row."""
        a = world["a"]
        service = DataAccess(conn, password_hasher=BcryptHasher(rounds=4))  # no secret_cipher argument: the environment decides
        assert service._cipher is not None
        admin = service.login("priv@org.test", a, "password")
        user_id = world["user_a"]
        enrolled = service.enrol_totp(admin, user_id)
        stored = conn.execute("SELECT totp_secret FROM users WHERE user_id = %s", (user_id,)).fetchone()[0]
        conn.commit()
        assert stored != enrolled.secret and stored.startswith("gAAAA")  # a Fernet token, not the plaintext secret
        assert FernetSecretCipher([shares_env["key"]]).decrypt(stored) == enrolled.secret  # and it is under the combined key
        rows = conn.execute("SELECT coalesce(resource_id, '') || ' ' || coalesce(details::text, '') FROM audit_log").fetchall()
        conn.commit()
        log = "\n".join(r[0] for r in rows)
        for secret in (shares_env["key"], _field(shares_env["a"], "data"), _field(shares_env["b"], "data"), _field(shares_env["a"], "tag"), enrolled.secret):
            assert secret not in log
        # a service started with ONE share cannot read or write the stored secret at all
        os.environ.pop("CLINICAL_TOTP_KEY_SHARE_B_FILE")
        with pytest.raises(ConfigurationError):
            DataAccess(conn, password_hasher=BcryptHasher(rounds=4))


class TestStartupAndReadiness:
    def _import(self, env):
        return subprocess.run(
            [sys.executable, "-c", "import clinical.app"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=120,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", **env},
        )

    def test_the_service_refuses_to_start_on_a_partial_or_invalid_configuration(self, shares_env):
        good = {"CLINICAL_TOTP_KEY_SHARE_A_FILE": shares_env["pa"], "CLINICAL_TOTP_KEY_SHARE_B_FILE": shares_env["pb"]}
        ok = self._import(good)
        assert ok.returncode == 0, ok.stderr[-600:]
        one = self._import({"CLINICAL_TOTP_KEY_SHARE_A_FILE": shares_env["pa"]})
        assert one.returncode != 0 and "refusing to start" in one.stderr and "Both key shares are required" in one.stderr
        _write(shares_env["dir"] / "bad", "GEPER-KEY-SHARE v1\n")
        bad = self._import({"CLINICAL_TOTP_KEY_SHARE_A_FILE": shares_env["pa"], "CLINICAL_TOTP_KEY_SHARE_B_FILE": str(shares_env["dir"] / "bad")})
        assert bad.returncode != 0 and "refusing to start" in bad.stderr
        both = self._import({**good, "CLINICAL_TOTP_SECRET_KEYS": shares_env["key"]})
        assert both.returncode != 0 and "no longer accepted" in both.stderr
        for result in (one, bad, both):
            assert shares_env["key"] not in result.stdout + result.stderr and _field(shares_env["a"], "data") not in result.stdout + result.stderr

    @pytest.mark.key_custody_production
    def test_readyz_fails_by_name_without_two_valid_shares_and_passes_the_custody_check_with_them(self, monkeypatch, tmp_path):
        from fastapi.testclient import TestClient

        from clinical.app import app

        monkeypatch.delenv("CLINICAL_READYZ_MINIMAL", raising=False)
        monkeypatch.delenv("CLINICAL_TOTP_SECRET_KEYS", raising=False)
        for name in ("CLINICAL_TOTP_KEY_SHARE_A_FILE", "CLINICAL_TOTP_KEY_SHARE_B_FILE"):
            monkeypatch.delenv(name, raising=False)
        client = TestClient(app, base_url="https://testserver")
        missing = client.get("/readyz")
        assert missing.status_code == 503 and missing.json()["reason"] == "totp_key_custody_misconfigured"
        assert "not configured" in missing.json()["detail"]
        a, b = split(_key())
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_A_FILE", _write(tmp_path / "ra", a))
        one = client.get("/readyz")
        assert one.status_code == 503 and one.json()["reason"] == "totp_key_custody_misconfigured"
        assert "Both key shares are required" in one.json()["detail"]
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", _write(tmp_path / "rb", split(_key())[1]))  # a share from ANOTHER split
        mismatched = client.get("/readyz")
        assert mismatched.status_code == 503 and mismatched.json()["reason"] == "totp_key_custody_misconfigured"
        monkeypatch.setenv("CLINICAL_TOTP_KEY_SHARE_B_FILE", _write(tmp_path / "rb2", b))
        assert key_custody.configuration_problem() is None
        # with a good pair the custody check no longer fails readiness (whatever else the probe finds, e.g. no database DSN here)
        reason = client.get("/readyz").json().get("reason")
        assert reason != "totp_key_custody_misconfigured"

    @pytest.mark.key_custody_production
    def test_the_production_marker_really_switches_the_legacy_pin_off(self):
        assert key_custody.LEGACY_SINGLE_KEY_ACCEPTED is False


# ═══════════════════════════════════════════════════════════════════════════
# 4. THE PIN: PRODUCTION DEFAULT, NO ENVIRONMENT VARIABLE, ONLY THE CONFTESTS
# ═══════════════════════════════════════════════════════════════════════════


class TestTheLegacyPin:
    def test_the_shipped_default_is_off_in_a_clean_interpreter(self):
        out = subprocess.run(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import clinical.key_custody as k; print(k.LEGACY_SINGLE_KEY_ACCEPTED)"],
            capture_output=True, text=True, timeout=60, env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        assert out.stdout.strip() == "False", out.stdout + out.stderr
        assert re.search(r"^LEGACY_SINGLE_KEY_ACCEPTED = False$", (ROOT / "clinical" / "key_custody.py").read_text(), re.M)

    def test_no_environment_variable_or_deployment_file_can_turn_it_on(self):
        for path in sorted((ROOT / "clinical").glob("*.py")) + sorted((ROOT / "geper").rglob("*.py")):
            if "/tests/" in str(path):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if "LEGACY_SINGLE_KEY_ACCEPTED" in line:
                    assert not any(token in line for token in ("os.environ", "getenv", "environ.get")), (path.name, number)
        for name in ("docker-compose.clinical.yml", "docker-compose.processing.yml", ".env.example", ".env.clinical.example", "clinical/docker-entrypoint.sh", "clinical/Dockerfile"):
            path = ROOT / name
            if path.exists():
                assert "LEGACY_SINGLE_KEY" not in path.read_text(encoding="utf-8"), name

    def test_the_pins_live_only_in_the_two_conftests_each_with_its_own_monkeypatch(self):
        places = []
        for path in sorted(ROOT.glob("*/tests/*.py")) + sorted(ROOT.glob("*/api/tests/*.py")):
            text = path.read_text(encoding="utf-8")
            if re.search(r"""pin\.setattr\([^)]*"LEGACY_SINGLE_KEY_ACCEPTED\"""", text):
                places.append(str(path.relative_to(ROOT)))
                assert "pin = pytest.MonkeyPatch()" in text
        assert places == ["clinical/tests/conftest.py", "geper/api/tests/conftest.py"], places


class TestTheDeploymentFiles:
    def test_the_compose_file_mounts_two_shares_and_no_single_key(self):
        text = (ROOT / "docker-compose.clinical.yml").read_text(encoding="utf-8")
        assert "CLINICAL_TOTP_KEY_SHARE_A_FILE: /run/secrets/clinical_totp_key_share_a" in text
        assert "CLINICAL_TOTP_KEY_SHARE_B_FILE: /run/secrets/clinical_totp_key_share_b" in text
        assert "clinical_totp_secret_keys:" not in text and "CLINICAL_TOTP_SECRET_KEYS_FILE:" not in text
        assert "clinical_totp_key_share_a:\n    file:" in text and "clinical_totp_key_share_b:\n    file:" in text

    def test_the_docs_describe_the_two_custodians_the_rotation_and_the_limit(self):
        text = (ROOT / "docs" / "CLINICAL_DEPLOYMENT.md").read_text(encoding="utf-8")
        for needle in (
            "Multi-factor authentication key: two custodians",
            "python -m clinical.key_custody split --generate",
            "rotate --share-a",
            "WHAT SOFTWARE CANNOT ENFORCE",
            "two different *people*",
            "totp_key_custody_misconfigured",
        ):
            assert needle in text, needle

    def test_the_old_variable_is_gone_from_the_entrypoints_load_list_and_from_every_example_value(self):
        entrypoint = (ROOT / "clinical" / "docker-entrypoint.sh").read_text(encoding="utf-8")
        listed = re.search(r'SECRET_VARIABLES="\n(.*?)"', entrypoint, re.S).group(1).split()
        assert "CLINICAL_TOTP_SECRET_KEYS" not in listed
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        assert re.search(r"^CLINICAL_TOTP_SECRET_KEYS=", example, re.M) is None  # only a commented name remains
        assert "CLINICAL_TOTP_KEY_SHARE_A_FILE" in example
