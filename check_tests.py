"""Judge the two test runs (official Node and ours). Nothing missing, cut short or unexplained can pass.

usage: check_tests.py <folder>   (needs official.tap/.txt/.code and ours.tap/.txt/.code, plus the lists beside this file)
exit 0 ACCEPTED, 3 NEEDS REVIEW (existing failure without an approved reason), 1 REJECTED
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUS = re.compile(r"(not ok|ok) (\d+) (\S+)(?: # (skip|TODO)\b *:? *(.*))?")


class Infra(Exception):
    """The run itself is not trustworthy. This is different from a test failing."""


def names(path):
    out = [x.strip() for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    if not out or len(set(out)) != len(out):
        raise Infra(f"bad list {Path(path).name}")
    return set(out)


def read_tap(text):
    """Strict reader for the exact layout written by Node's tools/test.py. Returns {name: pass|fail|skip|flaky...}."""
    if not text.endswith("\n"):
        raise Infra("output is cut short")
    lines = text.split("\n")[:-1]
    if len(lines) < 2 or lines[0] != "TAP version 13":
        raise Infra("bad first line")
    m = re.fullmatch(r"1\.\.(\d+)", lines[1])
    if not m:
        raise Infra("no test count")
    plan, i, got = int(m[1]), 2, {}
    while i < len(lines):
        m = STATUS.fullmatch(lines[i])
        if not m:
            raise Infra(f"unexpected line {i + 1}")
        word, num, name, note, _ = m.groups()
        if int(num) != len(got) + 1:
            raise Infra("test numbers out of order")
        if name in got:
            raise Infra(f"duplicate test {name}")
        if i + 2 >= len(lines) or lines[i + 1] != "  ---" or not re.fullmatch(r"  duration_ms: \d+\.\d+", lines[i + 2]):
            raise Infra(f"incomplete result for {name}")
        i += 3
        while i < len(lines) and lines[i] != "  ...":
            if not (lines[i].startswith("    ") or re.match(r"  (severity|exitcode|stack): ", lines[i]) or lines[i].strip() == ""):
                raise Infra(f"unexpected line {i + 1}")
            i += 1
        if i >= len(lines):
            raise Infra(f"cut short inside {name}")
        i += 1
        if note == "TODO":  # only "flaky" tests carry this; none of ours should
            raise Infra(f"unexpected flaky mark on {name}")
        got[name] = "skip" if note == "skip" else "pass" if word == "ok" else "fail"
        if note == "skip" and word != "ok":
            raise Infra(f"bad skip on {name}")
    if len(got) != plan:
        raise Infra(f"planned {plan} tests, found {len(got)}")
    return got


def read_run(folder, who):
    f = Path(folder)
    for ext in ("tap", "txt", "code"):
        if not (f / f"{who}.{ext}").is_file():
            raise Infra(f"{who}.{ext} is missing")
    got = read_tap((f / f"{who}.tap").read_text(encoding="utf-8"))
    code = (f / f"{who}.code").read_text(encoding="utf-8").strip()
    text = (f / f"{who}.txt").read_text(encoding="utf-8", errors="replace")
    failed = any(v == "fail" for v in got.values())
    said_ok, said_fail = "\nAll tests passed." in text, "\nFailed tests:" in text
    if "Test aborted." in text or "Interrupted" in text or "Traceback (most recent call last)" in text and not failed:
        raise Infra(f"{who}: test runner broke")
    if code not in ("0", "1") or (code == "1") != failed or said_ok == failed or said_fail != failed:
        raise Infra(f"{who}: exit code {code} does not agree with the results")
    return got


def judge(folder, lists=HERE):
    r = {"result": "REJECTED", "reason": "", "existing_failures": [], "new_failures": [], "fixed": []}
    try:
        lists = Path(lists)
        want, skips = names(lists / "expected-tests.txt"), names(lists / "expected-skips.txt")
        approved = json.loads((lists / "approved-existing-failures.json").read_text(encoding="utf-8"))
        if not isinstance(approved, dict) or not set(approved) <= want or not all(isinstance(v, str) and len(v) > 20 for v in approved.values()):
            raise Infra("bad approved list: each test needs a written reason")
        runs = {w: read_run(folder, w) for w in ("official", "ours")}
        for w, got in runs.items():
            if set(got) != want:
                raise Infra(f"{w}: missing {sorted(want - set(got))[:5]} extra {sorted(set(got) - want)[:5]}")
            if {n for n, v in got.items() if v == "skip"} != skips:
                now = {n for n, v in got.items() if v == "skip"}
                raise Infra(f"{w}: unexpected skips {sorted(now - skips)[:5]}, skip expected but ran {sorted(skips - now)[:5]}")
        off = {n for n, v in runs["official"].items() if v == "fail"}
        our = {n for n, v in runs["ours"].items() if v == "fail"}
        r.update(total=len(want), skipped=len(skips), existing_failures=sorted(off & our), new_failures=sorted(our - off), fixed=sorted(off - our))
        if our - off:
            r["reason"] = "new failure in our build"
        elif off - set(approved):
            r["result"], r["reason"] = "NEEDS REVIEW", "official Node also fails a test without an approved reason"
        else:
            r["result"] = "ACCEPTED"
    except Infra as exc:
        r["reason"] = f"TEST RUN NOT TRUSTED: {exc}"
    except (OSError, ValueError) as exc:
        r["reason"] = f"TEST RUN NOT TRUSTED: {type(exc).__name__}"
    return r


CODES = {"ACCEPTED": 0, "NEEDS REVIEW": 3, "REJECTED": 1}


def main(argv):
    if len(argv) != 1:
        print("usage: check_tests.py <folder>")
        return 2
    r = judge(argv[0])
    print(json.dumps(r, indent=1))
    return CODES[r["result"]]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
