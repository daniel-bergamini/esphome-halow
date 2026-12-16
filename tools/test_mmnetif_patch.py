#!/usr/bin/env python3
"""Check that the mmnetif.c patch (PATCHES.md item 24) applies to an MM-IoT-SDK.

    python tools/test_mmnetif_patch.py /path/to/mm-iot-esp32/framework

Works on a temporary copy of src/mmipal/lwip/mmnetif.c, so the SDK is not changed.
Pass the framework folder of the SDK at the pinned commit (MM_IOT_SDK_COMMIT).
"""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "components" / "halow"))
from mmnetif_patch import MARKER, RELATIVE_PATH, patch_mmnetif  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    source = Path(sys.argv[1]) / RELATIVE_PATH
    if not source.is_file():
        sys.exit(f"{source} not found")

    with tempfile.TemporaryDirectory() as tmp:
        fw = Path(tmp) / "framework"
        target = fw / RELATIVE_PATH
        target.parent.mkdir(parents=True)
        shutil.copy(source, target)

        assert patch_mmnetif(fw) is True, "first run should change the file"
        patched = target.read_text()
        assert MARKER in patched
        assert "netif->state = state;" not in patched
        assert "mmosal_calloc(1, sizeof(*state))" not in patched
        assert patch_mmnetif(fw) is False, "second run should be a no-op"

        target.write_text("int unrelated;\n")
        try:
            patch_mmnetif(fw)
        except ValueError:
            pass
        else:
            sys.exit("FAIL: a non-matching file must raise ValueError")

    print("ok: patch applies once, is idempotent, and fails loudly on a mismatch")


if __name__ == "__main__":
    main()
