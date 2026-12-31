#!/usr/bin/env python3
"""Check that the recorder can load its capture backends: check_backends.py BUILD_DIR

They are libraries that use functions of the recorder, so the linker accepts a name that
nobody has. On the TV that ends the recorder when the function is first called, which has
left the graphics engine locked until the TV was restarted.
"""
import glob
import re
import subprocess
import sys

NM = "arm-linux-nm"


def names(path, which):
    out = subprocess.run([NM, "-D", which, path], check=True, stdout=subprocess.PIPE, universal_newlines=True).stdout
    # "00015aad T name" or "         U name@GLIBC_2.4"; w and v may stay missing.
    return {m.group(2) for m in re.finditer(r"^\s*[0-9a-f]*\s+(\w) (\S+)$", out, re.M) if m.group(1) not in "wv"}


def main(build):
    known = names(build + "/hyperion-webos", "--defined-only")
    for lib in glob.glob(build + "/tv-native-apis/**/*.so*", recursive=True):
        known |= names(lib, "--defined-only")
    backends = sorted(glob.glob(build + "/lib*_backend.so"))
    if not backends:
        sys.exit("no backends in " + build)
    missing = ["%s: nobody has %s" % (b, n) for b in backends for n in sorted(names(b, "--undefined-only"))
               if "@" not in n and n not in known]
    if missing:
        sys.exit("\n".join(missing))
    print("ok   %d backends find all their functions" % len(backends))


if __name__ == "__main__":
    main(sys.argv[1])
