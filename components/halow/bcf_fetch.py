"""Build-time provisioning of BCF files that Morse's SDK does not ship (PATCHES.md item 25).

A BCF (board config file) holds RF calibration and regulatory data for one radio module.
The Heltec HT-HC33 needs ``bcf_mf08551.mbin``, which is not in the pinned MM-IoT-SDK. It is
embedded in Heltec's ``libbcf_mf08551.a`` (HelTecAutomation/ESP_HaLow). The SDK folder is
wiped whenever ESPHome re-downloads it, so a hand-copied file does not survive.

Lookup order for a requested BCF name (first hit wins, never overwrites an existing file):

1. already in the SDK's ``bcfs`` folder;
2. a copy the user keeps in the config directory (``<config>/bcf/<name>``), which survives
   SDK re-downloads and is included in Home Assistant backups;
3. for names in ``KNOWN_BCFS`` only: download the vendor archive, cut the BCF out, and
   verify its full SHA-256 before using it.

Nothing is committed to this repository on purpose: Morse's Binary Distribution License
allows redistribution only "complete, unmodified, and as provided by Morse Micro", and a
slice cut out of a Heltec library is not clearly that.

This module must not import esphome, so tools/test_bcf_fetch.py can exercise it alone.
"""

import hashlib
import os
import urllib.request

# Heltec commit whose tools/bcf/libbcf_mf08551.a was checked (the latest commit touching it
# when this was written; message "update to 2.10.4").
HELTEC_COMMIT = "8ff917891fdcadb4ac6cf07448931363ea0ff69a"
_HELTEC_RAW = "https://raw.githubusercontent.com/HelTecAutomation/ESP_HaLow/"
# The maintainer's unmodified fork of the same repo; the pinned commit exists there too.
_FORK_RAW = "https://raw.githubusercontent.com/daniel-bergamini/ESP_HaLow/"

KNOWN_BCFS = {
    "bcf_mf08551.mbin": {
        "size": 352,
        "sha256": "dd44f6b976d88ef6a83f657dec5f0cc282a23d1cb45096c72ac74354e10dac22",
        # Unique byte pattern that starts the BCF inside the archive member.
        "marker": b"\x00\x80\x04\x00MMBC",
        # 1. An unmodified fork of Heltec's repo (keeps the file if Heltec deletes theirs),
        # 2. Heltec's own repo at the same pinned commit, 3. Heltec's main in case the pinned
        # path is gone. Every source is size- and hash-checked, so the order only affects
        # which one answers first, never what is accepted.
        "archive_urls": [
            _FORK_RAW + HELTEC_COMMIT + "/tools/bcf/libbcf_mf08551.a",
            _HELTEC_RAW + HELTEC_COMMIT + "/tools/bcf/libbcf_mf08551.a",
            _HELTEC_RAW + "main/tools/bcf/libbcf_mf08551.a",
        ],
    },
}

# Safety cap on a download; the real archive is about 1 KB.
MAX_DOWNLOAD_BYTES = 1024 * 1024


class BcfError(Exception):
    """A BCF could not be provided, or a candidate failed verification."""


def _urlopen_bytes(url, timeout=30):
    if not url.startswith("https://"):
        raise BcfError(f"refusing non-HTTPS URL {url}")
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (https only, checked above)
        data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise BcfError(f"{url} is larger than {MAX_DOWNLOAD_BYTES} bytes, not using it")
    return data


def verify_bcf(data, spec, label):
    """Raise BcfError unless data has the expected size and SHA-256."""
    if len(data) != spec["size"]:
        raise BcfError(f"{label}: expected {spec['size']} bytes, got {len(data)}")
    got = hashlib.sha256(data).hexdigest()
    if got != spec["sha256"]:
        raise BcfError(f"{label}: SHA-256 mismatch (got {got[:16]}..., want {spec['sha256'][:16]}...)")


def extract_bcf(archive, spec, label="archive"):
    """Cut the BCF out of a vendor archive and verify it. The marker must occur exactly once."""
    marker = spec["marker"]
    count = archive.count(marker)
    if count != 1:
        raise BcfError(f"{label}: BCF marker found {count} times, expected exactly once")
    start = archive.find(marker)
    data = archive[start:start + spec["size"]]
    verify_bcf(data, spec, label)
    return data


def _write_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def provision_bcf(bcf_dir, name, local_dirs=(), fetch=_urlopen_bytes):
    """Make sure ``bcf_dir/name`` exists. Returns a short description of where it came from,
    or None when the name is unknown and nowhere to be found (caller reports the error).

    Raises BcfError when a candidate exists but fails verification, or when a known BCF
    cannot be downloaded and no local copy exists. A bad local copy is an error rather than
    a silent fall-through, so a corrupted file is noticed.
    """
    # Reject path tricks: name must be a bare file name.
    if os.path.basename(name) != name or not name:
        raise BcfError(f"bcf_file must be a bare file name, got {name!r}")

    dest = os.path.join(bcf_dir, name)
    if os.path.isfile(dest):
        return "sdk"

    spec = KNOWN_BCFS.get(name)

    for d in local_dirs:
        candidate = os.path.join(d, name)
        if os.path.isfile(candidate):
            with open(candidate, "rb") as f:
                data = f.read()
            if spec is not None:
                verify_bcf(data, spec, candidate)
                how = f"local copy {candidate} (verified)"
            else:
                how = f"local copy {candidate} (NOT verified: not a known BCF)"
            _write_atomic(dest, data)
            return how

    if spec is None:
        return None

    errors = []
    for url in spec["archive_urls"]:
        try:
            data = extract_bcf(fetch(url), spec, url)
        except (BcfError, OSError, ValueError) as err:  # URLError/timeouts are OSError
            errors.append(f"{url}: {err}")
            continue
        _write_atomic(dest, data)
        return f"downloaded from {url} (verified)"

    where = ", ".join(local_dirs) if local_dirs else "<config>/bcf"
    raise BcfError(
        f"could not obtain {name}. Tried: " + "; ".join(errors)
        + f". Put a verified copy at {where}/{name} (SHA-256 {spec['sha256']}) and rebuild."
    )
