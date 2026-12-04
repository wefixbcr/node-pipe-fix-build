"""Check two node.exe files and compare them. Reads only: never runs them.

usage: compare_builds.py <one> <two>
exit 0 ACCEPTED, 3 NEEDS REVIEW (valid, but some data differs), 1 REJECTED
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

BS = chr(92).encode()
OLD_PIPE = BS * 2 + b"?" + BS + b"pipe" + BS + b"uv" + BS + b"%llu-%lu"
NEW_PIPE = BS * 2 + b"?" + BS + b"pipe" + BS + b"%suv" + BS + b"%llu-%lu"
LOCAL = b"LOCAL" + BS
MUST_HAVE = {".text", ".rdata", ".data", ".pdata", ".rsrc", ".reloc"}
EXEC, WRITE = 0x20000000, 0x80000000


class Bad(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Bad(why)


def inspect(b):
    """Full check of one file. Raises Bad for anything unexpected."""
    need(len(b) > 4096 and b[:2] == b"MZ", "not a Windows program")
    pe = struct.unpack_from("<I", b, 0x3C)[0]
    need(0x40 <= pe < len(b) - 264 and b[pe:pe + 4] == b"PE\0\0", "bad program header")
    machine, count = struct.unpack_from("<HH", b, pe + 4)
    opt_size, flags = struct.unpack_from("<HH", b, pe + 20)
    need(machine == 0x8664, "wrong processor type")
    need(flags & 0x2 and not flags & 0x2000, "not an executable")
    opt = pe + 24
    need(opt_size >= 240 and struct.unpack_from("<H", b, opt)[0] == 0x20B, "not 64-bit")
    file_align = struct.unpack_from("<I", b, opt + 36)[0]
    headers = struct.unpack_from("<I", b, opt + 60)[0]
    need(file_align == 512, "unexpected file alignment")
    need(struct.unpack_from("<H", b, opt + 68)[0] == 3, "not a console program")
    ndirs = struct.unpack_from("<I", b, opt + 108)[0]
    need(ndirs == 16, "bad directory count")
    dirs = [struct.unpack_from("<II", b, opt + 112 + 8 * i) for i in range(16)]
    need(dirs[4] == (0, 0), "signed, but must be unsigned")
    need(6 <= count <= 32, "bad section count")
    table = opt + opt_size
    need(table + 40 * count <= headers <= len(b), "section list does not fit")
    secs, spans, vspans = [], [], []
    for i in range(count):
        o = table + 40 * i
        raw = b[o:o + 8].rstrip(b"\0")
        need(raw and all(33 <= c < 127 for c in raw), "bad section name")
        vsize, va, size, at = struct.unpack_from("<IIII", b, o + 8)
        ch = struct.unpack_from("<I", b, o + 36)[0]
        need(size % file_align == 0 and at % file_align == 0 and (size == 0 or at >= headers), "section not aligned")
        need(at + size <= len(b), "section goes past the end")
        need(not (ch & EXEC and ch & WRITE), "section is both writable and executable")
        need(va > 0 and va + max(vsize, size) < 2 ** 32, "bad section address")
        if size:
            spans.append((at, at + size))
        vspans.append((va, va + max(vsize, 1)))
        secs.append({"name": raw.decode(), "va": va, "vsize": vsize, "at": at, "size": size, "exec": bool(ch & EXEC), "flags": ch})
    names = [s["name"] for s in secs]
    need(len(set(names)) == len(names), "duplicate section name")
    need(MUST_HAVE <= set(names), f"missing sections {sorted(MUST_HAVE - set(names))}")
    for lst, what in ((spans, "file"), (vspans, "memory")):
        lst.sort()
        need(all(x[1] <= y[0] for x, y in zip(lst, lst[1:])), f"sections overlap in {what}")
    ex = [s for s in secs if s["exec"]]
    need(".text" in [s["name"] for s in ex] and all(s["size"] for s in ex), "bad executable sections")
    need(not any(s["exec"] for s in secs if s["name"] in MUST_HAVE - {".text"}), "data section is executable")
    entry = struct.unpack_from("<I", b, opt + 16)[0]
    need(any(s["va"] <= entry < s["va"] + s["vsize"] for s in ex), "start point is outside executable code")
    need(max(e for _, e in spans) == len(b), "extra data after the last section")
    gaps = [(x[1], y[0]) for x, y in zip(spans, spans[1:])] + [(headers, spans[0][0])]
    need(all(x == y for x, y in gaps), "hidden gap between sections")
    need(b.count(OLD_PIPE) == 0, "old pipe text is present")
    need(b.count(NEW_PIPE) == 1, "new pipe text is not present exactly once")
    need(LOCAL in b, "LOCAL text is missing")
    return {"sha256": hashlib.sha256(b).hexdigest(), "size": len(b), "headers": headers, "pe": pe, "opt": opt,
            "debug": dirs[6], "sections": secs}


def allowed_build_marks(b, info):
    """Byte ranges that may differ: build times, checksum and the debug record, nothing else."""
    ok = [(info["pe"] + 8, info["pe"] + 12), (info["opt"] + 64, info["opt"] + 68)]
    va, size = info["debug"]
    if size:
        s = next((s for s in info["sections"] if s["va"] <= va and va + size <= s["va"] + s["size"]), None)
        need(s is not None and not s["exec"] and size % 28 == 0 and size <= 28 * 16, "bad debug record")
        base = s["at"] + va - s["va"]
        for i in range(size // 28):
            e = base + 28 * i
            ok.append((e + 4, e + 8))
            kind, dsize, _, at = struct.unpack_from("<IIII", b, e + 12)
            if kind == 2:  # debug file ID: 4 letters, 16-byte ID, age, path
                need(24 <= dsize <= 1024 and at + dsize <= len(b) and b[at:at + 4] == b"RSDS", "bad debug ID")
                need(any(x["at"] <= at and at + dsize <= x["at"] + x["size"] and not x["exec"] for x in info["sections"]), "bad debug ID place")
                ok.append((at + 4, at + 20))
    return ok


def compare(a, b):
    out = {"result": "REJECTED", "reason": "", "one": None, "two": None, "different": []}
    try:
        ia, ib = inspect(a), inspect(b)  # both must be valid, even when identical
        out["one"], out["two"] = ia, ib
        marks = allowed_build_marks(a, ia)
        need(marks == allowed_build_marks(b, ib), "debug records have different layouts")
        shape = lambda i: [(s["name"], s["va"], s["vsize"], s["at"], s["size"], s["flags"]) for s in i["sections"]]
        need(len(a) == len(b) and shape(ia) == shape(ib) and ia["headers"] == ib["headers"], "different layout")
        blank = [bytearray(a), bytearray(b)]
        for s, e in marks:
            for x in blank:
                x[s:e] = bytes(e - s)
        areas = [("(headers)", 0, ia["headers"], False)] + [(s["name"], s["at"], s["at"] + s["size"], s["exec"]) for s in ia["sections"]]
        for name, s, e, code in areas:
            x, y = bytes(blank[0][s:e]), bytes(blank[1][s:e])
            if x != y:
                out["different"].append({"area": name, "executable": code, "bytes": sum(p != q for p, q in zip(x, y)),
                                         "sha256": [hashlib.sha256(x).hexdigest(), hashlib.sha256(y).hexdigest()]})
        need(not any(d["executable"] or d["area"] == "(headers)" for d in out["different"]), "executable code or headers differ")
        out["result"] = "NEEDS REVIEW" if out["different"] else "ACCEPTED"
        out["identical_files"] = ia["sha256"] == ib["sha256"]
    except (Bad, struct.error) as exc:
        out["reason"] = str(exc)
    return out


CODES = {"ACCEPTED": 0, "NEEDS REVIEW": 3, "REJECTED": 1}


def main(argv):
    if len(argv) != 2:
        print("usage: compare_builds.py <one> <two>")
        return 2
    r = compare(Path(argv[0]).read_bytes(), Path(argv[1]).read_bytes())
    print(json.dumps(r, indent=1))
    return CODES[r["result"]]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
