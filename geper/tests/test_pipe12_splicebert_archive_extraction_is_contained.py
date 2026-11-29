"""PIPE-12: a downloaded SpliceBERT archive cannot write outside the extraction directory."""

import io
import tarfile

from pipeline.models.splicebert.loader import _safe_checkpoint_members

PREFIX = "models/SpliceBERT.1024nt/"


def _tar(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "file":
                data = b"x"
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
    buf.seek(0)
    return tarfile.open(fileobj=buf, mode="r:gz")


def test_ordinary_checkpoint_files_are_kept():
    tar = _tar([(PREFIX + "config.json", "file"), (PREFIX + "sub/pytorch_model.bin", "file")])
    assert {m.name for m in _safe_checkpoint_members(tar, PREFIX)} == {
        PREFIX + "config.json",
        PREFIX + "sub/pytorch_model.bin",
    }


def test_traversal_absolute_links_and_other_prefixes_are_dropped():
    tar = _tar(
        [
            (PREFIX + "config.json", "file"),
            (PREFIX + "../../escape.txt", "file"),
            (PREFIX + "a/../../../escape2.txt", "file"),
            ("/abs/path.txt", "file"),
            ("models/other/config.json", "file"),
            (PREFIX + "link", "symlink"),
        ]
    )
    assert [m.name for m in _safe_checkpoint_members(tar, PREFIX)] == [PREFIX + "config.json"]
