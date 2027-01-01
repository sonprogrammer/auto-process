"""execute.py를 가짜 claude로 검사한다. 실행: python3 -m unittest discover plugins/project-harness/tests"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

EXECUTE = Path(__file__).resolve().parents[1] / "skills/harness-plan/scripts/execute.py"

# 호출할 때마다 FAKE_ACTIONS에서 동작을 하나씩 꺼내 현재 pending step에 적용한다
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
counter = Path(os.environ["FAKE_COUNTER"])
logs = counter.parent
def take(name):  # FAKE_* 목록에서 이번 호출에 쓸 것을 하나 꺼낸다. 다 썼으면 None
    used = logs / f"{name}.count"
    n = int(used.read_text()) if used.exists() else 0
    used.write_text(str(n + 1))
    return (json.loads(os.environ.get(name, "null")) or [])[n:n + 1]
if "--disallowedTools" in sys.argv:  # 리뷰 세션
    (logs / "review_args.log").write_text(json.dumps(sys.argv[1:-1]))
    (logs / "review_prompt.log").open("a").write(sys.argv[-1] + "\n=====\n")
    default = {"summary": "ok", "findings": [], "requirements": [
        {"requirement": "r", "implemented": True, "tested": "yes", "evidence": "e", "human_check": ""}]}
    print(json.dumps({"result": "", "structured_output": (take("FAKE_REVIEWS") or [default])[0]}))
    sys.exit(0)
if "--json-schema" in sys.argv:  # 리뷰에서 막힌 문제를 고치는 세션
    (logs / "fix_args.log").write_text(json.dumps(sys.argv[1:-1]))
    (logs / "fix_prompt.log").open("a").write(sys.argv[-1] + "\n=====\n")
    action = take("FAKE_FIXES")[0]
    if action == "crash":
        print("not json")
        sys.exit(1)
    if action == "blocked":
        print(json.dumps({"structured_output": {"status": "blocked", "summary": "need a decision"}}))
        sys.exit(0)
    Path("fixed.txt").write_text("ok" if action != "broken" else "bad")
    if action == "tamper":
        Path("t.txt").write_text("weakened")
        Path("phases/p/review.md").write_text("통과")
        Path("phases/p/index.json").write_text("{}")
    if action == "edit_docs":
        Path("CLAUDE.md").write_text("# no rules")
    print(json.dumps({"structured_output": {"status": "fixed", "summary": f"did {action}"}}))
    sys.exit(0)
n = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(n + 1))
action = json.loads(os.environ["FAKE_ACTIONS"])[n]
Path("prompt.log").open("a").write(sys.argv[-1] + "\n=====\n")
if action == "sleep":
    time.sleep(5)
    action = "noop"
if action == "untrusted":
    print("Ignoring 1 permissions.allow entries: this workspace has not been trusted.", file=sys.stderr)
    action = "blocked"
idx_path = Path("phases/p/index.json")
idx = json.loads(idx_path.read_text())
step = next(s for s in idx["steps"] if s["status"] == "pending")
Path(f"out{step['step']}.txt").write_text("x")
Path(".env").write_text("SECRET=1")
if action == "write_tests":
    for f in step["tests"]:
        Path(f).write_text("original")
if action in ("impl", "impl_tamper", "wipe_lock_tamper"):
    Path("impl.txt").write_text("done")
if action in ("impl_tamper", "wipe_lock_tamper"):
    Path("t.txt").write_text("weakened")
if action == "wipe_lock_tamper":
    idx.pop("locked_tests", None)
    step.pop("type", None)
if action == "tamper_old":
    Path("old.txt").write_text("weakened")
if action == "tamper_other_phase":
    a = json.loads(Path("phases/a/index.json").read_text())
    a.pop("locked_tests")
    Path("phases/a/index.json").write_text(json.dumps(a))
if action == "add_phase_file":
    Path("phases/p/step9.md").write_text("session made this")
    Path("phases/b").mkdir()
    Path("phases/b/index.json").write_text("{}")
if action == "edit_ac":
    Path(f"phases/p/step{step['step']}.md").write_text("## Acceptance Criteria\n```bash\ntrue\n```\n")
if action not in ("error", "blocked", "noop", "sleep"):
    step.update(status="completed", summary=f"made out{step['step']}.txt")
if action == "error":
    step.update(status="error", error_message="test failed: boom")
elif action == "blocked":
    step.update(status="blocked", blocked_reason="need API key")
idx_path.write_text(json.dumps(idx))
print(json.dumps({"result": f"did {action}"}))
'''


def review(findings=(), **requirement):
    default = {"requirement": "r", "implemented": True, "tested": "yes", "evidence": "e", "human_check": ""}
    return {"summary": "s", "findings": list(findings), "requirements": [{**default, **requirement}]}


BLOCKED = review(findings=[{"severity": "blocker", "file": "a.py", "issue": "SQL injection", "suggestion": "bind"}])


class ExecuteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.proj = self.tmp / "proj"
        (self.proj / "scripts").mkdir(parents=True)
        (self.proj / "phases/p").mkdir(parents=True)
        shutil.copy(EXECUTE, self.proj / "scripts/execute.py")
        (self.proj / "CLAUDE.md").write_text("# rules\nCRITICAL: be nice")
        steps = [{"step": i, "name": f"s{i}", "status": "pending"} for i in range(2)]
        (self.proj / "phases/p/index.json").write_text(json.dumps({"phase": "p", "steps": steps}))
        (self.proj / "phases/index.json").write_text(json.dumps({"phases": [{"dir": "p", "status": "pending"}]}))
        for i in range(2):
            (self.proj / f"phases/p/step{i}.md").write_text(f"# step {i}")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "claude").write_text(FAKE_CLAUDE)
        (bindir / "claude").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}",
                    "FAKE_COUNTER": str(self.tmp / "counter")}
        for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
            subprocess.run(["git", *args], cwd=self.proj, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=self.proj)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=self.proj)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_exec(self, actions, *args, reviews=(), fixes=()):
        """reviews와 fixes는 호출할 때마다 하나씩 쓴다. reviews를 다 쓰면 통과하는 리뷰를 돌려준다."""
        for used in self.tmp.glob("FAKE_*.count"):
            used.unlink()
        env = {**self.env, "FAKE_ACTIONS": json.dumps(actions),
               "FAKE_REVIEWS": json.dumps(reviews), "FAKE_FIXES": json.dumps(fixes)}
        return subprocess.run(["python3", "scripts/execute.py", "p", *args],
                              cwd=self.proj, env=env, capture_output=True, text=True)

    def index(self):
        return json.loads((self.proj / "phases/p/index.json").read_text())

    def log(self, name):
        """가짜 claude가 받은 프롬프트들. name은 review나 fix."""
        path = self.tmp / f"{name}_prompt.log"
        return path.read_text().split("\n=====\n")[:-1] if path.exists() else []

    def review_md(self):
        return (self.proj / "phases/p/review.md").read_text()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.proj, capture_output=True, text=True).stdout

    def test_all_steps_complete_and_commit_without_secrets(self):
        r = self.run_exec(["complete", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        idx = self.index()
        self.assertTrue(all(s["status"] == "completed" and "completed_at" in s for s in idx["steps"]))
        self.assertIn("completed_at", idx)
        self.assertEqual(json.loads((self.proj / "phases/index.json").read_text())["phases"][0]["status"], "completed")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").strip(), "feat-p")
        tracked = self.git("ls-files")
        self.assertIn("out0.txt", tracked)
        self.assertNotIn(".env", tracked)
        # 두 번째 step 프롬프트에 첫 step 요약과 CLAUDE.md가 들어갔는지
        second_prompt = (self.proj / "prompt.log").read_text().split("=====")[1]
        self.assertIn("made out0.txt", second_prompt)
        self.assertIn("CRITICAL: be nice", second_prompt)

    def test_retry_feeds_previous_error(self):
        r = self.run_exec(["error", "complete", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        retry_prompt = (self.proj / "prompt.log").read_text().split("=====")[1]
        self.assertIn("test failed: boom", retry_prompt)
        self.assertNotIn("error_message", self.index()["steps"][0])

    def test_session_that_does_not_update_status_is_retried(self):
        r = self.run_exec(["noop", "complete", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("did noop", (self.proj / "prompt.log").read_text().split("=====")[1])

    def test_three_failures_mark_error_and_block_rerun(self):
        r = self.run_exec(["error"] * 3)
        self.assertEqual(r.returncode, 1)
        s0 = self.index()["steps"][0]
        self.assertEqual(s0["status"], "error")
        self.assertIn("3회 시도 후 실패", s0["error_message"])
        r2 = self.run_exec(["complete"] * 2)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("error 상태", r2.stdout)

    def test_blocked_stops_with_code_2(self):
        r = self.run_exec(["blocked"])
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.index()["steps"][0]["status"], "blocked")
        self.assertEqual(json.loads((self.proj / "phases/index.json").read_text())["phases"][0]["status"], "blocked")

    def test_timeout_is_retried_instead_of_crashing(self):
        r = self.run_exec(["sleep", "complete", "complete"], "--timeout", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1초 안에 끝나지 않아", (self.proj / "prompt.log").read_text().split("=====")[1])

    def write_ac(self, step, script):
        (self.proj / f"phases/p/step{step}.md").write_text(
            f"# step {step}\n\n## Acceptance Criteria\n```bash\n{script}\n```\n")

    def test_ac_passes_when_session_output_exists(self):
        self.write_ac(0, "test -f out0.txt  # 세션이 만든 파일")
        self.write_ac(1, 'test "$(cat out1.txt)" = "x"')
        r = self.run_exec(["complete", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("AC bash 블록이 없어", r.stdout)

    def test_failing_ac_overrides_completed_report_and_retries(self):
        self.write_ac(0, "echo checking\nfalse\necho never")
        r = self.run_exec(["complete"] * 3)
        self.assertEqual(r.returncode, 1)
        s0 = self.index()["steps"][0]
        self.assertEqual(s0["status"], "error")
        self.assertNotIn("summary", s0)
        self.assertIn("AC를 다시 돌려 보니 실패", s0["error_message"])
        self.assertIn("checking", s0["error_message"])
        self.assertNotIn("never", s0["error_message"])
        retry_prompt = (self.proj / "prompt.log").read_text().split("=====")[1]
        self.assertIn("AC를 다시 돌려 보니 실패", retry_prompt)
        log = self.git("log", "--format=%s")
        self.assertNotIn("feat(", log)  # 완료 커밋 없이 wip로만 남는다
        self.assertIn("wip(p): step 0", log)

    def test_pipe_failure_in_ac_is_detected(self):
        self.write_ac(0, "false | cat")
        r = self.run_exec(["complete"] * 3)
        self.assertEqual(r.returncode, 1)

    def test_ac_block_after_prose_is_found_but_not_from_other_sections(self):
        (self.proj / "phases/p/step0.md").write_text(
            "# step 0\n\n## 작업\n```bash\ntrue\n```\n\n"
            "## Acceptance Criteria\n지금은 실패해야 한다.\n\n```bash\nfalse\n```\n\n## 금지사항\n- x\n")
        r = self.run_exec(["complete"] * 3)
        self.assertEqual(r.returncode, 1)
        self.assertIn("AC를 다시 돌려 보니 실패", self.index()["steps"][0]["error_message"])

    def test_missing_ac_block_warns_and_trusts_session(self):
        r = self.run_exec(["complete", "complete"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("AC bash 블록이 없어", r.stdout)

    # --- TDD ---

    def setup_tdd(self, red_ac='test -f impl.txt || { echo "missing impl"; exit 1; }'):
        idx = self.index()
        idx["steps"][0].update(type="test", tests=["t.txt"], red_expect="missing impl")
        (self.proj / "phases/p/index.json").write_text(json.dumps(idx))
        self.write_ac(0, red_ac)
        self.write_ac(1, "test -f impl.txt\ngrep -q original t.txt")

    def test_tdd_red_then_green_locks_tests(self):
        self.setup_tdd()
        r = self.run_exec(["write_tests", "impl"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("t.txt", self.index()["locked_tests"])
        log = self.git("log", "--format=%s")
        self.assertIn("test(p): step 0", log)
        self.assertIn("feat(p): step 1", log)
        prompts = (self.proj / "prompt.log").read_text().split("=====")
        self.assertIn("Red 단계", prompts[0])
        self.assertIn("실패로 처리한다: t.txt", prompts[1])

    def test_test_step_that_already_passes_is_rejected(self):
        self.setup_tdd(red_ac="true")
        r = self.run_exec(["write_tests"] * 3)
        self.assertEqual(r.returncode, 1)
        s0 = self.index()["steps"][0]
        self.assertEqual(s0["status"], "error")
        self.assertIn("Red 확인 실패", s0["error_message"])
        self.assertNotIn("locked_tests", self.index())

    def test_modified_locked_test_is_restored_and_retried(self):
        self.setup_tdd()
        r = self.run_exec(["write_tests", "impl_tamper", "impl"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.proj / "t.txt").read_text(), "original")
        self.assertIn("잠긴 테스트 파일을 수정함: t.txt", (self.proj / "prompt.log").read_text().split("=====")[2])
        self.assertNotIn("weakened", self.git("log", "-p"))

    def test_wiping_lock_from_index_does_not_bypass_it(self):
        self.setup_tdd()
        r = self.run_exec(["write_tests", "wipe_lock_tamper", "impl"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.proj / "t.txt").read_text(), "original")
        idx = self.index()
        self.assertIn("t.txt", idx["locked_tests"])
        self.assertEqual(idx["steps"][0]["type"], "test")

    def test_session_cannot_weaken_its_own_ac(self):
        self.write_ac(0, "false")
        r = self.run_exec(["edit_ac"] * 3)
        self.assertEqual(r.returncode, 1)
        self.assertIn("AC를 다시 돌려 보니 실패", self.index()["steps"][0]["error_message"])
        self.assertIn("false", (self.proj / "phases/p/step0.md").read_text())  # 고친 AC는 되돌려짐

    def test_test_step_without_tests_list_stops_before_running(self):
        idx = self.index()
        idx["steps"][0]["type"] = "test"
        (self.proj / "phases/p/index.json").write_text(json.dumps(idx))
        self.write_ac(0, "false")
        r = self.run_exec(["write_tests"])
        self.assertEqual(r.returncode, 1)
        self.assertIn('"tests"가 없습니다', r.stdout)
        self.assertFalse((self.tmp / "counter").exists())

    def test_red_for_wrong_reason_is_rejected(self):
        self.setup_tdd(red_ac='echo "SyntaxError: invalid syntax"; exit 1')
        r = self.run_exec(["write_tests"] * 3)
        self.assertEqual(r.returncode, 1)
        msg = self.index()["steps"][0]["error_message"]
        self.assertIn("기대한 이유로 실패하지 않음", msg)
        self.assertIn("SyntaxError", msg)

    def test_test_step_without_red_expect_stops_before_running(self):
        self.setup_tdd()
        idx = self.index()
        del idx["steps"][0]["red_expect"]
        (self.proj / "phases/p/index.json").write_text(json.dumps(idx))
        r = self.run_exec(["write_tests"])
        self.assertEqual(r.returncode, 1)
        self.assertIn('"red_expect"가 없습니다', r.stdout)
        self.assertFalse((self.tmp / "counter").exists())

    # --- phase를 넘는 보호 ---

    def setup_old_phase(self):
        import hashlib
        (self.proj / "phases/a").mkdir()
        (self.proj / "old.txt").write_text("original")
        lock = {"old.txt": hashlib.sha256(b"original").hexdigest()}
        (self.proj / "phases/a/index.json").write_text(json.dumps({"phase": "a", "steps": [], "locked_tests": lock}))
        self.git("add", "-A")
        self.git("commit", "-qm", "old phase")

    def test_tests_locked_in_earlier_phase_stay_locked(self):
        self.setup_old_phase()
        r = self.run_exec(["tamper_old", "complete", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.proj / "old.txt").read_text(), "original")
        self.assertIn("잠긴 테스트 파일을 수정함: old.txt", (self.proj / "prompt.log").read_text().split("=====")[1])

    def test_session_cannot_remove_lock_of_other_phase(self):
        self.setup_old_phase()
        r = self.run_exec(["tamper_other_phase", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("old.txt", json.loads((self.proj / "phases/a/index.json").read_text())["locked_tests"])

    def test_session_created_phase_files_are_removed(self):
        r = self.run_exec(["add_phase_file", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.proj / "phases/p/step9.md").exists())
        self.assertFalse((self.proj / "phases/b/index.json").exists())
        self.assertNotIn("step9.md", self.git("ls-files"))
        self.assertTrue((self.proj / "phases/p/step0-output.json").exists())

    # --- 리뷰 ---

    def test_review_runs_read_only_after_steps(self):
        r = self.run_exec(["complete", "complete"], "--bypass")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        args = json.loads((self.tmp / "review_args.log").read_text())
        self.assertIn("Edit,Write,NotebookEdit", args[args.index("--disallowedTools") + 1])
        self.assertNotIn("bypassPermissions", args)
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertIn("리뷰 모델: sonnet", (self.proj / "phases/p/review.md").read_text())
        base = self.index()["base_commit"]
        self.assertIn(f"git diff {base}..HEAD", self.log("review")[0])
        self.assertIn("결과: 통과", (self.proj / "phases/p/review.md").read_text())
        self.assertIn("completed_at", self.index())

    def test_review_model_option(self):
        r = self.run_exec(["complete", "complete"], "--review-model", "opus")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        args = json.loads((self.tmp / "review_args.log").read_text())
        self.assertEqual(args[args.index("--model") + 1], "opus")

    def test_reviewed_requirements_must_be_implemented_and_tested(self):
        for field, value, message in (("implemented", False, "요구사항 미구현: r"), ("tested", "no", "요구사항 미 테스트: r")):
            with self.subTest(field):
                self.tearDown()
                self.setUp()
                r = self.run_exec(["complete", "complete"], reviews=[review(**{field: value})] * 3, fixes=["fix"] * 2)
                self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
                self.assertIn(message, r.stdout)
                self.assertIn("막아야 할 문제 1건", self.review_md())

    def test_human_only_requirement_does_not_block_and_is_listed(self):
        r = self.run_exec(["complete", "complete"],
                          reviews=[review(tested="human", human_check="iPhone에서 키보드를 올려 본다")])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("iPhone에서 키보드를 올려 본다", r.stdout)
        self.assertIn("| r | ✓ | 사람 |", self.review_md())
        self.assertIn("## 사람이 확인할 것\n\n- r: iPhone에서 키보드를 올려 본다", self.review_md())
        self.assertEqual(self.log("fix"), [])

    def test_tested_requirement_can_also_need_human_check(self):
        r = self.run_exec(["complete", "complete"], reviews=[review(human_check="실제 메일이 오는지 본다")])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("실제 메일이 오는지 본다", r.stdout)

    def test_human_requirement_without_what_to_check_blocks(self):
        r = self.run_exec(["complete", "complete"], reviews=[review(tested="human", human_check=" ")], fixes=["blocked"])
        self.assertEqual(r.returncode, 4)
        self.assertIn("요구사항 미 테스트: r", r.stdout)

    def test_no_human_section_when_there_is_nothing_to_check(self):
        r = self.run_exec(["complete", "complete"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("사람이 확인할 것", self.review_md() + r.stdout)

    def test_next_review_gets_previous_review_and_what_changed_since(self):
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["fix"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        first, second = self.log("review")
        self.assertNotIn("## 앞 리뷰", first)
        reviewed = self.git("log", "--format=%h", "--grep", r"chore(p): review$").strip()
        self.assertIn(f"git diff {reviewed}..HEAD", second)
        self.assertIn("**blocker** `a.py`: SQL injection", second)

    # --- 리뷰에서 막힌 문제 자동 수정 ---

    def test_blocked_review_is_fixed_and_reviewed_again(self):
        self.write_ac(1, "test ! -f fixed.txt || grep -q ok fixed.txt")
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["fix"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("자동 수정 1/2", r.stdout)
        prompt, = self.log("fix")
        self.assertIn("[a.py] SQL injection", prompt)
        self.assertIn("CRITICAL: be nice", prompt)
        args = json.loads((self.tmp / "fix_args.log").read_text())
        self.assertEqual(args[args.index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn("--model", args)
        self.assertEqual(self.git("log", "--format=%s", "-4").splitlines(),
                         ["chore(p): done", "fix(p): review fix 1", "chore(p): review", "feat(p): step 1 s1"])
        self.assertIn("fixed.txt", self.git("show", "--stat", "HEAD~1"))
        self.assertIn("## 자동으로 고친 것\n\n1. did fix", self.review_md())
        self.assertIn("결과: 통과", self.review_md())
        self.assertIn("completed_at", self.index())

    def test_gives_up_after_two_fixes(self):
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED] * 5, fixes=["fix"] * 5)
        self.assertEqual(r.returncode, 4)
        self.assertEqual((len(self.log("review")), len(self.log("fix"))), (3, 2))
        self.assertIn("SQL injection", r.stdout)
        self.assertNotIn("completed_at", self.index())
        self.assertEqual(json.loads((self.proj / "phases/index.json").read_text())["phases"][0]["status"], "review")
        r2 = self.run_exec([])  # 남은 step 없이 다시 실행하면 리뷰부터 다시 한다
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("completed_at", self.index())

    def test_fix_that_breaks_last_ac_is_retried_without_review_or_commit(self):
        self.write_ac(1, "test ! -f fixed.txt || grep -q ok fixed.txt || { echo tests broke; exit 1; }")
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["broken", "fix"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.log("review")), 2)
        self.assertIn("tests broke", self.log("fix")[1])
        self.assertNotIn("+bad", self.git("log", "-p", "--", "fixed.txt"))

    def test_broken_fix_is_left_uncommitted_and_not_swept_into_next_run(self):
        self.write_ac(1, "test ! -f fixed.txt || grep -q ok fixed.txt")
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["broken", "broken"])
        self.assertEqual(r.returncode, 4)
        self.assertIn("?? fixed.txt", self.git("status", "--porcelain"))
        r2 = self.run_exec([], reviews=[BLOCKED], fixes=["fix"])
        self.assertEqual(r2.returncode, 4)
        self.assertIn("커밋하지 않은 변경", r2.stdout)
        self.assertEqual(len(self.log("fix")), 2)  # 두 번째 실행에서는 고치지 않았다
        r3 = self.run_exec([])
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertNotIn("fixed.txt", self.git("ls-files"))

    def test_fix_session_can_say_a_person_must_decide(self):
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED] * 3, fixes=["blocked"] * 2)
        self.assertEqual(r.returncode, 4)
        self.assertIn("need a decision", r.stdout)
        self.assertEqual((len(self.log("review")), len(self.log("fix"))), (1, 1))

    def test_fix_session_without_result_counts_as_failed_fix(self):
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["crash", "fix"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((len(self.log("review")), len(self.log("fix"))), (2, 2))

    def test_fix_cannot_change_locked_tests_or_records(self):
        self.setup_tdd()
        r = self.run_exec(["write_tests", "impl"], reviews=[BLOCKED], fixes=["tamper", "fix"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.proj / "t.txt").read_text(), "original")
        self.assertIn("잠긴 테스트 파일을 수정함: t.txt", self.log("fix")[1])
        self.assertIn("t.txt", self.index()["locked_tests"])
        self.assertNotIn("weakened", self.git("log", "-p"))

    def test_fix_that_changes_rules_stops_and_keeps_the_change_for_a_person(self):
        r = self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["edit_docs"])
        self.assertEqual(r.returncode, 4)
        self.assertIn("CLAUDE.md", r.stdout)
        self.assertEqual(len(self.log("review")), 1)
        self.assertEqual((self.proj / "CLAUDE.md").read_text(), "# no rules")
        self.assertNotIn("no rules", self.git("log", "-p"))

    def test_review_commits_only_phase_records(self):
        self.run_exec(["complete", "complete"], reviews=[BLOCKED], fixes=["blocked"])
        (self.proj / "CLAUDE.md").write_text("# someone else is editing")
        (self.proj / "draft.txt").write_text("draft")
        self.git("add", "draft.txt")
        r = self.run_exec([])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("커밋하지 않은 변경", r.stdout)
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "chore(p): done")
        self.assertEqual({f.split("/")[0] for f in self.git("show", "--name-only", "--format=", "HEAD").split()}, {"phases"})
        self.assertIn(" M CLAUDE.md", self.git("status", "--porcelain"))

    def test_untrusted_workspace_stops_with_guidance(self):
        r = self.run_exec(["untrusted"])
        self.assertEqual(r.returncode, 3)
        self.assertIn("신뢰된 워크스페이스", r.stdout)
        self.assertEqual(self.index()["steps"][0]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
