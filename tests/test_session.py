"""Run the offline synthetic session checks with python -B -m test_session."""
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    if not __debug__ or not sys.dont_write_bytecode:
        raise RuntimeError("Use -B with assertions enabled")
    root = Path(__file__).resolve().parents[1]
    assert Path.cwd() == root
    outputs = root / "outputs"
    if outputs.is_symlink() or outputs.is_junction():
        raise RuntimeError("Unsafe output directory")
    work = outputs / "session-check"
    work.mkdir(parents=True, exist_ok=False)
    paths = [p.relative_to(root) for p in (root / "src/datainsight").glob("*.py")]
    paths += [Path("configs") / n for n in (
        "synthetic.json", "count-scope.json", "w2a-question-v1.json",
        "pv-buy-coverage-question-v1.json", "w1b-read-contract-v1.json")]
    paths += [Path("synthetic") / (k + ".csv") for k in ("A1", "A2", "X")]
    for path in paths:
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write((root / path).read_bytes())

    def call(*args, answer="", code=0, reason=None):
        cmd = [sys.executable, "-B", "-m", "datainsight.session", *args]
        env = dict(os.environ, PYTHONPATH=str(work / "src"), PYTHONIOENCODING="utf-8")
        proc = subprocess.run(cmd, cwd=work, env=env, input=answer.encode(),
                              capture_output=True, timeout=240)
        with (work / "commands.jsonl").open("a", encoding="utf-8") as log:
            row = dict(cmd=cmd, stdin=answer, exit=proc.returncode,
                       stdout=proc.stdout.decode(), stderr=proc.stderr.decode())
            print(json.dumps(row, ensure_ascii=False), file=log)
        assert proc.returncode == code, (args, proc.stderr)
        if reason:
            error = json.loads(proc.stderr)
            assert error["reason"] == reason and not error["reviewable"], error
            return error
        if not answer:
            return json.loads(proc.stdout)

    def prepare(source, question="count", cancel=False):
        ref = call("new", source, question)["ref"]
        call("profile", ref)
        if cancel:
            call("recognize", ref, answer="cancel\n", code=2, reason="cancelled")
            state = call("status", ref)
            assert state["next"] == "recognize" and not state["decisions"]
        choices = {"recognize": "recognize", "s2": "accept",
                   "s3": "approve_definition", "strategy": "preserve_all"}
        for stage in ("recognize", "diagnose", "s2", "plans", "s3", "strategy"):
            answer = ""
            if stage in choices:
                answer = choices[stage] + "\nsim-reader\n2026-01-01T10:00:00+08:00\n"
            call(stage, ref, answer=answer)
        assert call("status", ref)["decisions"] == choices
        return ref

    runs = work / "outputs/count-runs"
    groups = "pv fav cart buy missing other".split()
    expected = {"A1": [2, 1, 1, 2, 1, 3], "A2": [2, 1, 1, 3, 1, 2],
                "X": [1, 0, 0, 1, 1, 0]}
    for source, counts in expected.items():
        ref = prepare(source, cancel=source == "A1")
        if source == "A1":
            permit = work / "configs/count-scope.json"
            held = permit.with_suffix(".held")
            permit.rename(held)
            try:
                call("execute", ref, code=2, reason="count_not_authorized")
                assert not (runs / ref).exists()
            finally:
                held.rename(permit)
        reply = call("execute", ref)
        directory = Path(reply["directory"])
        assert directory == runs / ref / reply["run_id"]
        result = json.loads((directory / "result.json").read_bytes())
        assert result["buckets"] == dict(zip(groups, counts, strict=True))
        assert result["row_count"] == sum(counts)
        assert reply["analysis"] == ref and reply["human_review_state"] == "pending"
        assert reply["value"] == counts[3] and reply["reviewable"]
        assert call("review", ref, "buy") == reply
        assert call("verify-report", str(directory), "buy") == reply
        if source == "A1":
            first = reply
            pv = call("review", ref, "pv")
            assert pv["value"] == 2 and pv["claim_ref"].endswith("/claims/0")
            assert first["claim_ref"].endswith("/claims/3")
            call("execute", ref, code=2, reason="already_completed")
            assert [p for p in directory.parent.iterdir() if p.is_dir()] == [directory]

    assert call("review", first["analysis"], "buy") == first
    ref = prepare("A1", "coverage")
    call("execute", ref, code=2, reason="coverage_run_not_authorized")
    assert not (runs / ref).exists()
    ref = prepare("A1")
    path = work / "synthetic/A1.csv"
    original = path.read_bytes()
    try:
        path.write_bytes((work / "synthetic/A2.csv").read_bytes())
        failed = call("execute", ref, code=1, reason="run_failed")
        assert failed["failure"]["reason"] == "source_version_changed"
    finally:
        path.write_bytes(original)
    report = Path(first["directory"]) / "report.md"
    with report.open("ab") as stream:
        stream.write(b"\n")
    call("review", first["analysis"], "buy", code=1, reason="unverified")
    print("Synthetic session checks passed", work)


if __name__ == "__main__":
    main()
