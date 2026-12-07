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
if "--json-schema" in sys.argv:  # 리뷰 세션
    Path("review_args.log").write_text(json.dumps(sys.argv[1:-1]))
    Path("review_prompt.log").write_text(sys.argv[-1])
    default = {"summary": "ok", "findings": [],
               "requirements": [{"requirement": "r", "implemented": True, "tested": True, "evidence": "e"}]}
    print(json.dumps({"result": "", "structured_output": json.loads(os.environ.get("FAKE_REVIEW", "null")) or default}))
    sys.exit(0)
counter = Path(os.environ["FAKE_COUNTER"])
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

    def run_exec(self, actions, *args, review=None):
        env = {**self.env, "FAKE_ACTIONS": json.dumps(actions), "FAKE_REVIEW": json.dumps(review)}
        return subprocess.run(["python3", "scripts/execute.py", "p", *args],
                              cwd=self.proj, env=env, capture_output=True, text=True)

    def index(self):
        return json.loads((self.proj / "phases/p/index.json").read_text())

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
        args = json.loads((self.proj / "review_args.log").read_text())
        self.assertIn("Edit,Write,NotebookEdit", args[args.index("--disallowedTools") + 1])
        self.assertNotIn("bypassPermissions", args)
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertIn("리뷰 모델: sonnet", (self.proj / "phases/p/review.md").read_text())
        base = self.index()["base_commit"]
        self.assertIn(f"git diff {base}..HEAD", (self.proj / "review_prompt.log").read_text())
        self.assertIn("결과: 통과", (self.proj / "phases/p/review.md").read_text())
        self.assertIn("completed_at", self.index())

    def test_review_model_option(self):
        r = self.run_exec(["complete", "complete"], "--review-model", "opus")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        args = json.loads((self.proj / "review_args.log").read_text())
        self.assertEqual(args[args.index("--model") + 1], "opus")

    def test_review_blocker_stops_phase(self):
        review = {"summary": "bad", "requirements": [],
                  "findings": [{"severity": "blocker", "file": "a.py", "issue": "SQL injection", "suggestion": "bind"}]}
        r = self.run_exec(["complete", "complete"], review=review)
        self.assertEqual(r.returncode, 4)
        self.assertIn("SQL injection", r.stdout)
        self.assertIn("**blocker** `a.py`", (self.proj / "phases/p/review.md").read_text())
        self.assertNotIn("completed_at", self.index())
        self.assertEqual(json.loads((self.proj / "phases/index.json").read_text())["phases"][0]["status"], "review")

    def test_untested_requirement_stops_phase_and_rerun_reviews_again(self):
        review = {"summary": "s", "findings": [],
                  "requirements": [{"requirement": "빈 입력은 에러", "implemented": True, "tested": False, "evidence": "-"}]}
        r = self.run_exec(["complete", "complete"], review=review)
        self.assertEqual(r.returncode, 4)
        self.assertIn("요구사항 미 테스트: 빈 입력은 에러", r.stdout)
        (self.tmp / "counter").unlink()
        r2 = self.run_exec([])  # 남은 step 없이 다시 실행하면 리뷰만 다시 한다
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("completed_at", self.index())

    def test_untrusted_workspace_stops_with_guidance(self):
        r = self.run_exec(["untrusted"])
        self.assertEqual(r.returncode, 3)
        self.assertIn("신뢰된 워크스페이스", r.stdout)
        self.assertEqual(self.index()["steps"][0]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
