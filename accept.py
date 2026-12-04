"""Final gate. Makes the ACCEPTED folder only if both builds pass every check.

usage: accept.py <build one> <build two> <new output folder>
Each build folder holds: candidate/node.exe, candidate/build.json, evidence/*
exit 0 ACCEPTED, 3 NEEDS REVIEW, 1 REJECTED. On 1 or 3 no output folder is made.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

import check_tests
import compare_builds

HERE = Path(__file__).resolve().parent
FIXED = {
    "source_sha256": "48ca3aa8a9b02133356922ef4fc80200e00598c80a4ef446f7c39a459222593d",
    "patch_sha256": "e9020b399c1a586574f2e165f455185fa18b5e5cda20f4774a570d672ac6c05d",
    "pipe_after_sha256": "6375fa10b714e4e0e0b76fa58e33e936e1ad3d70ddf5b44b325baf2ee20aafb0",
    "nasm_sha256": "657e1252676cfb26a008835c20a760f731c8e0414469a4ed0f83f0fb059cdd35",
}
SAME = ("ImageOS", "ImageVersion", "VisualStudio", "ClangCl", "Msvc", "Sdks", "Nasm", "Python")
RECIPE = ("build.ps1", "check_tests.py", "compare_builds.py", "accept.py", "expected-tests.txt", "expected-skips.txt",
          "approved-existing-failures.json", "libuv-2cadaa40-pipe.patch", ".github/workflows/build-node.yml")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def evidence_hashes(folder):
    return {p.relative_to(folder).as_posix(): sha(p) for p in sorted(Path(folder).rglob("*")) if p.is_file()}


def one(folder, commit, run_id, attempt):
    """Problems with a single build. Empty list means it passed."""
    bad, f = [], Path(folder)
    try:
        info = json.loads((f / "candidate" / "build.json").read_text(encoding="utf-8-sig"))
        bad += [f"{k} is wrong" for k, v in FIXED.items() if info.get(k) != v]
        if info.get("result") != "BUILD CHECKS PASSED":
            bad.append("build did not pass")
        if sorted(p.name for p in (f / "candidate").iterdir()) != ["build.json", "node.exe"]:
            bad.append("unexpected candidate files")
        if info.get("node_sha256") != sha(f / "candidate" / "node.exe"):
            bad.append("node.exe is not the file that was tested")
        if info.get("version") != "v24.22.3,1.52.1,137,x64":
            bad.append("wrong version")
        if (info.get("commit"), info.get("run_id"), info.get("attempt")) != (commit, run_id, attempt):
            bad.append("from another commit or run")
        if info.get("runner_environment") != "github-hosted":
            bad.append("not a GitHub computer")
        if info.get("evidence") != evidence_hashes(f / "evidence") or not info.get("evidence"):
            bad.append("evidence changed or missing")
        if any(not info.get("tools", {}).get(k) for k in SAME):
            bad.append("tool versions missing")
        t = check_tests.judge(f / "evidence" / "tests", HERE)
        if t["result"] != "ACCEPTED":
            bad.append(("REVIEW " if t["result"] == "NEEDS REVIEW" else "") + "tests: " + t["reason"])
        return bad, info, t
    except (OSError, ValueError) as exc:
        return bad + [f"cannot read: {type(exc).__name__}"], {}, {}


def decide(a, b, commit, run_id, attempt):
    res = {"result": "REJECTED", "problems": {}}
    if not (commit and run_id and attempt):
        res["problems"]["run"] = ["no commit or run number"]
        return res
    (pa, ia, ta), (pb, ib, tb) = one(a, commit, run_id, attempt), one(b, commit, run_id, attempt)
    res["problems"] = {"one": pa, "two": pb}
    if any(not x.startswith("REVIEW ") for x in pa + pb):
        return res
    if ia["copy"] == ib["copy"] or {ia["copy"], ib["copy"]} != {"one", "two"}:
        res["problems"]["pair"] = ["not two separate builds"]
        return res
    c = compare_builds.compare((Path(a) / "candidate" / "node.exe").read_bytes(), (Path(b) / "candidate" / "node.exe").read_bytes())
    res["compare"] = c
    if c["result"] == "REJECTED":
        return res
    if [ia["tools"][k] for k in SAME] != [ib["tools"][k] for k in SAME]:
        res["problems"]["pair"] = ["the two builds used different tools"]
        return res
    res["result"] = "ACCEPTED" if c["result"] == "ACCEPTED" and not pa + pb else "NEEDS REVIEW"
    res["builds"], res["tests"] = [ia, ib], [ta, tb]
    return res


def main(argv):
    if len(argv) != 3 or Path(argv[2]).exists():
        print("usage: accept.py <build one> <build two> <new output folder>")
        return 2
    commit, run_id, attempt = (os.environ.get(k, "") for k in ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    r = decide(argv[0], argv[1], commit, run_id, attempt)
    print(json.dumps({k: r.get(k) for k in ("result", "problems", "compare")}, indent=1))
    if r["result"] == "ACCEPTED":
        data = (Path(argv[0]) / "candidate" / "node.exe").read_bytes()
        manifest = {"status": "ACCEPTED BY CLOUD CHECKS", "node_sha256": hashlib.sha256(data).hexdigest(), **FIXED,
                    "commit": commit, "run_id": run_id, "attempt": attempt,
                    "recipe": {n: sha(HERE / n) for n in RECIPE}, "builds": r["builds"], "tests": r["tests"], "compare": r["compare"]}
        if manifest["node_sha256"] != r["builds"][0]["node_sha256"]:
            return 1
        out = Path(argv[2])
        out.mkdir()
        (out / "node.exe").write_bytes(data)
        (out / "acceptance-manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return {"ACCEPTED": 0, "NEEDS REVIEW": 3, "REJECTED": 1}[r["result"]]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
