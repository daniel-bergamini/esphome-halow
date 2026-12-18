#!/usr/bin/env python3
"""Tests for components/halow/bcf_fetch.py (PATCHES.md item 25). No esphome needed.

    python3 tools/test_bcf_fetch.py          # offline, synthetic data
    python3 tools/test_bcf_fetch.py --live   # also download the real Heltec archive and
                                             # check the real SHA-256 (needs network)
"""

import hashlib
import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MOD_PATH = os.path.join(HERE, "..", "components", "halow", "bcf_fetch.py")
spec_ = importlib.util.spec_from_file_location("bcf_fetch", MOD_PATH)
bf = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(bf)

MARKER = b"\x00\x80\x04\x00MMBC"
BLOB = (MARKER + bytes(range(256)) * 2)[:352]
assert len(BLOB) == 352
SPEC = {
    "size": 352,
    "sha256": hashlib.sha256(BLOB).hexdigest(),
    "marker": MARKER,
    "archive_urls": ["https://example.invalid/a.a", "https://example.invalid/b.a"],
}
NAME = "bcf_test.mbin"
ARCHIVE = b"!<arch>\n" + b"x" * 20 + BLOB + b"y" * 30


def expect_raises(fn, text=None):
    try:
        fn()
    except bf.BcfError as err:
        if text and text not in str(err):
            raise AssertionError(f"error text {str(err)!r} lacks {text!r}")
        return
    raise AssertionError("expected BcfError")


def main():
    live = "--live" in sys.argv
    bf.KNOWN_BCFS[NAME] = SPEC

    with tempfile.TemporaryDirectory() as tmp:
        bcf_dir = os.path.join(tmp, "sdk", "bcfs")
        os.makedirs(bcf_dir)
        local = os.path.join(tmp, "config", "bcf")
        os.makedirs(local)
        dest = os.path.join(bcf_dir, NAME)

        # extract_bcf
        assert bf.extract_bcf(ARCHIVE, SPEC) == BLOB
        expect_raises(lambda: bf.extract_bcf(ARCHIVE + BLOB, SPEC), "2 times")
        expect_raises(lambda: bf.extract_bcf(b"nothing here", SPEC), "0 times")
        bad = ARCHIVE.replace(BLOB[300:310], b"\xff" * 10)
        expect_raises(lambda: bf.extract_bcf(bad, SPEC), "SHA-256")

        # path tricks
        expect_raises(lambda: bf.provision_bcf(bcf_dir, "../evil.mbin"), "bare file name")
        expect_raises(lambda: bf.provision_bcf(bcf_dir, ""), "bare file name")

        # unknown and absent -> None, nothing written
        assert bf.provision_bcf(bcf_dir, "bcf_unknown.mbin", [local]) is None
        assert not os.path.exists(os.path.join(bcf_dir, "bcf_unknown.mbin"))

        # download: first URL fails, second works
        calls = []

        def fetch(url):
            calls.append(url)
            if url.endswith("a.a"):
                raise OSError("network down")
            return ARCHIVE

        how = bf.provision_bcf(bcf_dir, NAME, [local], fetch=fetch)
        assert how.startswith("downloaded from") and calls == SPEC["archive_urls"], (how, calls)
        assert open(dest, "rb").read() == BLOB
        assert not os.path.exists(dest + ".tmp")

        # existing file is never touched or re-fetched
        open(dest, "wb").write(b"sentinel")
        calls.clear()
        assert bf.provision_bcf(bcf_dir, NAME, [local], fetch=fetch) == "sdk"
        assert calls == [] and open(dest, "rb").read() == b"sentinel"
        os.remove(dest)

        # all downloads fail, no local copy -> clear error naming the fallback
        def dead(url):
            raise OSError("offline")

        expect_raises(lambda: bf.provision_bcf(bcf_dir, NAME, [local], fetch=dead), "Put a verified copy")
        assert not os.path.exists(dest)

        # downloaded archive with wrong content is rejected, not used
        expect_raises(
            lambda: bf.provision_bcf(bcf_dir, NAME, [local], fetch=lambda u: b"junk"), "marker"
        )
        assert not os.path.exists(dest)

        # local copy wins over the network, and is verified
        open(os.path.join(local, NAME), "wb").write(BLOB)
        calls.clear()
        how = bf.provision_bcf(bcf_dir, NAME, [local], fetch=fetch)
        assert how.startswith("local copy") and "verified" in how and calls == [], (how, calls)
        assert open(dest, "rb").read() == BLOB
        os.remove(dest)

        # corrupt local copy is an error, not a silent fall-through to the network
        open(os.path.join(local, NAME), "wb").write(BLOB[:-1] + b"\x00")
        calls.clear()
        expect_raises(lambda: bf.provision_bcf(bcf_dir, NAME, [local], fetch=fetch), "SHA-256")
        assert calls == [] and not os.path.exists(dest)

        # unknown name with a local copy: copied, but flagged as unverified
        open(os.path.join(local, "bcf_custom.mbin"), "wb").write(b"custom")
        how = bf.provision_bcf(bcf_dir, "bcf_custom.mbin", [local])
        assert "NOT verified" in how
        assert open(os.path.join(bcf_dir, "bcf_custom.mbin"), "rb").read() == b"custom"

        # non-HTTPS is refused
        expect_raises(lambda: bf._urlopen_bytes("http://example.invalid/x"), "non-HTTPS")

    # The real table entry is well formed.
    real = bf.KNOWN_BCFS["bcf_mf08551.mbin"]
    assert real["size"] == 352 and len(real["sha256"]) == 64
    assert all(u.startswith("https://") for u in real["archive_urls"])
    assert real["archive_urls"][0].count(bf.HELTEC_COMMIT) == 1
    assert "daniel-bergamini/ESP_HaLow" in real["archive_urls"][0]  # fork first
    assert "HelTecAutomation/ESP_HaLow" in real["archive_urls"][1]  # then Heltec, same commit
    assert len(set(real["archive_urls"])) == len(real["archive_urls"])

    if live:
        # Every source on its own, so a dead fallback is noticed even though the first
        # working URL normally wins at build time.
        for url in real["archive_urls"]:
            data = bf.extract_bcf(bf._urlopen_bytes(url), real, url)
            assert hashlib.sha256(data).hexdigest() == real["sha256"]
            print("live ok:", url)
        with tempfile.TemporaryDirectory() as tmp:
            how = bf.provision_bcf(tmp, "bcf_mf08551.mbin", [])
            assert open(os.path.join(tmp, "bcf_mf08551.mbin"), "rb").read() is not None
            print("provision path:", how)

    print("ok: bcf_fetch behaves as specified" + (" (including live download)" if live else " (offline)"))


if __name__ == "__main__":
    main()
