#!/usr/bin/env python3
"""phases/<phase>/의 step을 하나씩 새 Claude 세션으로 실행하고, 끝나면 별도 세션이 리뷰한다.

사용법:
    python3 scripts/execute.py <phase> [--push] [--bypass] [--timeout 초] [--review-model 모델]

- step마다 `claude -p`를 새로 띄우고, 세션이 phases/<phase>/index.json의 status를 갱신한다.
- 세션이 completed라고 하면 step 파일의 Acceptance Criteria 명령을 실행기가 직접 다시 돌린다.
  통과하면 커밋하고 다음 step으로, 실패하면 에러를 넣어 최대 3번 재시도, blocked면 멈춘다(exit 2).
- TDD: "type": "test"인 step은 AC가 실패하고 그 출력이 "red_expect" 패턴과 맞아야 완료된다(Red).
  완료되면 "tests" 파일을 잠근다. 잠금은 모든 phase에 걸쳐 유지되고, 바뀌면 되돌린 뒤 실패로 처리한다.
- 세션이 다른 phase의 기록, step 파일, 이 실행기를 고치면 실행 후 마지막 커밋으로 되돌리고,
  phases/에 새로 만든 파일은 지운다.
- 모든 step이 끝나면 코드를 쓰지 않은 새 세션이 읽기 전용으로 브랜치 변경을 리뷰해
  phases/<phase>/review.md에 남긴다. 막아야 할 문제가 있으면 새 세션이 고치고 마지막 step의 AC로 확인한 뒤
  다시 리뷰한다. 최대 2번 고치고, 그래도 막히거나 사람이 정해야 하면 phase를 완료하지 않는다(exit 4).
  구현과 같은 실수를 덜 공유하도록 리뷰는 다른 모델로 돌린다(기본 sonnet, --review-model로 변경).
- 기본 권한 모드는 acceptEdits다. 파일 편집은 자동 허용, Bash는 .claude/settings.json의
  allow 목록에 있는 명령만 실행된다. --bypass는 모든 권한 확인을 끈다(가드 훅만 남음).
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_ATTEMPTS = 3
MAX_FIXES = 2  # 리뷰에서 막힌 문제를 자동으로 고치는 횟수
# git add 할 때 빼는 경로: 실수로 만들어진 비밀 파일이 커밋되지 않게 한다
SECRET_EXCLUDES = [":!.env", ":!.env.*", ":!**/.env", ":!**/.env.*", ":!*.pem", ":!*.key"]
# phase index.json에서 실행기만 쓰는 필드: 세션이 고쳐도 실행 후 되돌린다
EXECUTOR_FIELDS = ("locked_tests", "base_commit")
REVIEW_TOOLS = "Read,Grep,Glob,Bash(git diff:*),Bash(git log:*),Bash(git show:*)"
REVIEW_SCHEMA = {
    "type": "object",
    "required": ["summary", "requirements", "findings"],
    "properties": {
        "summary": {"type": "string"},
        "requirements": {"type": "array", "items": {
            "type": "object",
            "required": ["requirement", "implemented", "tested", "evidence", "human_check"],
            "properties": {
                "requirement": {"type": "string"},
                "implemented": {"type": "boolean"},
                "tested": {"type": "string", "enum": ["yes", "no", "human"]},
                "evidence": {"type": "string"},
                "human_check": {"type": "string"},
            }}},
        "findings": {"type": "array", "items": {
            "type": "object",
            "required": ["severity", "file", "issue", "suggestion"],
            "properties": {
                "severity": {"type": "string", "enum": ["blocker", "minor"]},
                "file": {"type": "string"},
                "issue": {"type": "string"},
                "suggestion": {"type": "string"},
            }}},
    },
}

FIX_SCHEMA = {
    "type": "object",
    "required": ["status", "summary"],
    "properties": {
        "status": {"type": "string", "enum": ["fixed", "blocked"]},
        "summary": {"type": "string"},
    },
}


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def die(msg, code=1):
    print(f"  ✗ {msg}")
    sys.exit(code)


class Runner:
    def __init__(self, phase, push, bypass, timeout, review_model):
        self.phase = phase
        self.review_model = review_model
        self.push = push
        self.mode = "bypassPermissions" if bypass else "acceptEdits"
        self.timeout = timeout
        self.dir = ROOT / "phases" / phase
        self.index_path = self.dir / "index.json"
        self.top_index_path = ROOT / "phases" / "index.json"
        if not self.index_path.exists():
            die(f"{self.index_path} 가 없습니다")
        self.branch = f"feat-{phase}"
        self.fixed = []  # 리뷰에서 막힌 문제를 자동으로 고친 내용

    # --- 상태 ---

    def steps(self):
        return read_json(self.index_path)["steps"]

    def update_index(self, **fields):
        index = read_json(self.index_path)
        for k, v in fields.items():
            if v is None:
                index.pop(k, None)
            else:
                index[k] = v
        write_json(self.index_path, index)

    def update_step(self, num, **fields):
        index = read_json(self.index_path)
        for s in index["steps"]:
            if s["step"] == num:
                for k, v in fields.items():
                    if v is None:
                        s.pop(k, None)
                    else:
                        s[k] = v
        write_json(self.index_path, index)

    def update_top(self, status):
        if not self.top_index_path.exists():
            return
        top = read_json(self.top_index_path)
        for p in top.get("phases", []):
            if p.get("dir") == self.phase:
                p["status"] = status
                p[f"{status}_at"] = now()
        write_json(self.top_index_path, top)

    def all_locks(self):
        """모든 phase에서 잠근 테스트 파일. 현재 phase의 기록이 우선한다."""
        locks = {}
        for path in sorted((ROOT / "phases").glob("*/index.json")):
            if path != self.index_path:
                locks.update(read_json(path).get("locked_tests", {}))
        locks.update(read_json(self.index_path).get("locked_tests", {}))
        return locks

    # --- 준비 ---

    def preflight(self):
        if git("rev-parse", "--is-inside-work-tree").returncode != 0:
            die("git 저장소가 아닙니다. git init 후 첫 커밋을 만드세요")
        for s in self.steps():
            if s["status"] in ("error", "blocked"):
                reason = s.get("error_message") or s.get("blocked_reason") or "알 수 없음"
                die(f"step {s['step']} ({s['name']})가 {s['status']} 상태입니다: {reason}\n"
                    f"    원인을 해결한 뒤 status를 \"pending\"으로 바꾸고 다시 실행하세요")
        if "base_commit" not in read_json(self.index_path):
            self.update_index(base_commit=git("rev-parse", "HEAD").stdout.strip())
        current = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        if current != self.branch:
            exists = git("rev-parse", "--verify", self.branch).returncode == 0
            r = git("checkout", self.branch) if exists else git("checkout", "-b", self.branch)
            if r.returncode != 0:
                die(f"브랜치 {self.branch}로 바꾸지 못했습니다: {r.stderr.strip()}")
        # 세션이 고친 phases 파일을 되돌릴 기준이 되도록 계획을 커밋해 둔다
        git("add", "--", "phases")
        if git("diff", "--cached", "--quiet").returncode != 0:
            git("commit", "-m", f"chore({self.phase}): plan")
        print(f"  브랜치: {self.branch} | 권한 모드: {self.mode}")

    def guardrails(self):
        parts = []
        for path in [ROOT / "CLAUDE.md", *sorted((ROOT / "docs").glob("*.md"))]:
            if path.exists():
                parts.append(f"## {path.relative_to(ROOT)}\n\n{path.read_text(encoding='utf-8')}")
        return "\n\n---\n\n".join(parts)

    # --- step 실행 ---

    def prompt(self, step, prev_error, locked):
        done = [f"- step {s['step']} ({s['name']}): {s['summary']}"
                for s in self.steps() if s["status"] == "completed" and s.get("summary")]
        index_rel = self.index_path.relative_to(ROOT)
        sections = [
            "아래 step 하나만 수행하라. 이 세션은 사람 없이 실행되므로 질문하지 마라.",
            self.guardrails(),
            "## 이전 step 산출물\n\n" + "\n".join(done) if done else "",
            f"## 이전 시도가 실패했다. 아래 내용을 보고 고쳐라\n\n{prev_error}" if prev_error else "",
            "## 작업 규칙\n\n"
            "1. step에 적힌 작업만 하라. 추가 기능이나 파일을 만들지 마라.\n"
            "2. 기존 테스트를 깨뜨리지 마라.\n"
            "3. Acceptance Criteria 명령을 직접 실행해 확인하라.\n"
            + (f"   이 step은 TDD의 Red 단계다. 테스트 파일({', '.join(step.get('tests', []))})만 작성하고 구현 코드는 쓰지 마라.\n"
               "   AC가 **실패하는 것이 정상**이다. 테스트 파일 자체의 오류가 아니라 아직 없는 동작 때문에 실패해야 하며,\n"
               f"   실패 출력에 이 정규식과 맞는 내용이 있어야 한다: {step.get('red_expect')}\n"
               if step.get("type") == "test" else "")
            + (f"   다음 테스트 파일은 잠겨 있다. 수정하면 실행기가 되돌리고 실패로 처리한다: {', '.join(locked)}\n"
               if locked else "")
            + "4. git commit은 하지 마라. 실행기가 커밋한다. phases/의 step 파일과 scripts/execute.py도 고치지 마라.\n"
            f"5. 끝나면 `{index_rel}`에서 step {step['step']}의 항목을 고쳐라:\n"
            '   - AC 확인 끝 → "status": "completed", "summary": 다음 step에 필요한 산출물 한 줄 요약\n'
            '   - 고칠 수 없는 실패 → "status": "error", "error_message": 구체적인 에러\n'
            '   - 사람이 해야 하는 일(API 키, 외부 인증, 권한이 거부된 명령 등) → '
            '"status": "blocked", "blocked_reason": 무엇이 필요한지',
            step["text"],
        ]
        return "\n\n---\n\n".join(p for p in sections if p)

    def invoke(self, step, prev_error, locked):
        """Claude를 실행하고, 세션이 status를 남기지 못했을 때 쓸 설명을 돌려준다."""
        cmd = ["claude", "-p", "--output-format", "json", "--permission-mode", self.mode,
               self.prompt(step, prev_error, locked)]
        log = self.dir / f"step{step['step']}-output.json"
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                               timeout=self.timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            write_json(log, {"timeout": self.timeout})
            return f"{self.timeout}초 안에 끝나지 않아 중단됨. step을 더 작게 나누거나 더 빠른 방법을 써라"
        write_json(log, {"exit_code": r.returncode, "stdout": r.stdout, "stderr": r.stderr[-2000:]})
        if self.mode == "acceptEdits" and "has not been trusted" in r.stderr:
            self.update_step(step["step"], status="pending", blocked_reason=None, error_message=None)
            die("이 폴더가 신뢰된 워크스페이스가 아니라서 .claude/settings.json의 allow 목록이 무시됩니다.\n"
                "    이 폴더에서 claude를 대화형으로 한 번 실행해 신뢰 창을 승인한 뒤 다시 실행하세요.", code=3)
        try:
            result = json.loads(r.stdout).get("result", "")
        except (json.JSONDecodeError, AttributeError):
            result = r.stdout or r.stderr
        return f"세션이 status를 갱신하지 않고 끝남 (exit {r.returncode}). 마지막 응답:\n{result[-1500:]}"

    def run_ac(self, step):
        """세션 실행 전에 읽어 둔 step 파일의 AC bash 블록을 실행한다. 블록이 없으면 None."""
        section = re.search(r"^## Acceptance Criteria\s*$(.*?)(?=^## |\Z)", step["text"], re.S | re.M)
        m = section and re.search(r"```(?:bash|sh)?\n(.*?)```", section.group(1), re.S)
        if not m:
            return None
        try:
            r = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", m.group(1)], cwd=ROOT,
                               capture_output=True, text=True, timeout=self.timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return 124, f"{self.timeout}초 안에 끝나지 않음"
        return r.returncode, r.stdout + r.stderr

    def restore_protected(self):
        """세션이 바꾸면 안 되는 파일(다른 phase 기록, step 파일, 실행기)을 마지막 커밋으로 되돌린다."""
        own = self.index_path.relative_to(ROOT).as_posix()
        out = git("diff", "--name-only", "HEAD", "--", "phases", "scripts/execute.py").stdout.split()
        changed = [f for f in out if f != own and not f.endswith("-output.json")]
        if changed:
            git("checkout", "HEAD", "--", *changed)
            print(f"    경고: 세션이 고친 보호 파일을 되돌림: {', '.join(changed)}")
        # preflight가 phases를 커밋해 두므로, 추적되지 않는 파일은 세션이 만든 것이다 (실행기 로그 제외)
        new = [f for f in git("ls-files", "--others", "--exclude-standard", "--", "phases").stdout.split()
               if not f.endswith("-output.json")]
        for f in new:
            (ROOT / f).unlink()
        if new:
            print(f"    경고: 세션이 phases에 만든 파일을 지움: {', '.join(new)}")

    def restore_locked(self, locked, allowed):
        """잠긴 테스트 파일이 바뀌었으면 마지막 커밋 내용으로 되돌리고 그 목록을 돌려준다."""
        changed = [f for f, h in locked.items() if f not in allowed and file_hash(ROOT / f) != h]
        if changed:
            git("checkout", "HEAD", "--", *changed)
        return changed

    def check(self, step):
        """세션이 completed라고 한 step을 실행기가 직접 확인한다. 통과하면 None, 아니면 이유."""
        ac = self.run_ac(step)
        if step.get("type") == "test":
            missing = [f for f in step["tests"] if not (ROOT / f).exists()]
            if missing:
                return f"테스트 파일이 만들어지지 않음: {', '.join(missing)}"
            if ac[0] == 0:
                return ("Red 확인 실패: 아직 구현하지 않았는데 테스트가 통과함. 구현 코드를 쓰지 말고, "
                        "아직 없는 동작을 검사해서 지금은 실패하는 테스트를 써라")
            if not re.search(step["red_expect"], ac[1]):
                return (f"Red 확인 실패: 테스트가 기대한 이유로 실패하지 않음. 테스트 파일 자체에 오류가 없는지 보라. "
                        f"기대 패턴: {step['red_expect']}\n실제 출력:\n{ac[1][-1500:]}")
            return None
        if ac is None:
            print(f"    경고: step {step['step']}에 AC bash 블록이 없어 세션의 보고만 믿습니다")
            return None
        if ac[0] != 0:
            return f"세션은 completed라고 보고했지만 실행기가 AC를 다시 돌려 보니 실패함 (exit {ac[0]}):\n{ac[1][-1500:]}"
        return None

    def commit(self, label, what, *only):
        """only를 주면 그 경로만 커밋한다. 리뷰 기록에 다른 곳에서 고치던 파일이 섞이지 않게 한다."""
        git("add", "-A", "--", *(only or ["."]), *SECRET_EXCLUDES)
        if git("diff", "--cached", "--quiet", "--", *only).returncode != 0:
            r = git("commit", "-m", f"{label}({self.phase}): {what}", "--", *only)
            if r.returncode != 0:
                print(f"    경고: 커밋 실패: {r.stderr.strip()}")

    def run_step(self, step):
        num = step["step"]
        what = f"step {num} {step['name']}"
        # 세션이 index.json이나 step 파일을 고쳐도 검사 기준은 바뀌지 않게 실행 전에 읽어 둔다
        step = {**step, "text": (self.dir / f"step{num}.md").read_text(encoding="utf-8")}
        if step.get("type") == "test":
            for field in ("tests", "red_expect"):
                if not step.get(field):
                    die(f"step {num}은 type이 test인데 index.json에 \"{field}\"가 없습니다")
            if self.run_ac(step) is None:
                die(f"step {num}은 type이 test인데 실패해야 할 테스트 명령(AC bash 블록)이 없습니다")
        tests = step.get("tests", []) if step.get("type") == "test" else []
        self.update_step(num, started_at=step.get("started_at") or now())
        prev_error = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            tag = f"step {num} ({step['name']})" + (f" 재시도 {attempt}/{MAX_ATTEMPTS}" if attempt > 1 else "")
            print(f"  … {tag}", flush=True)
            saved = {k: read_json(self.index_path).get(k) for k in EXECUTOR_FIELDS}
            locked = self.all_locks()
            fallback = self.invoke(step, prev_error, locked)

            # 세션이 고치면 안 되는 것을 되돌린다
            self.restore_protected()
            self.update_index(**saved)
            self.update_step(num, type=step.get("type"), tests=step.get("tests"), red_expect=step.get("red_expect"))
            s = next(x for x in self.steps() if x["step"] == num)

            changed = self.restore_locked(locked, tests)
            if changed:
                check_error = (f"잠긴 테스트 파일을 수정함: {', '.join(changed)}. 실행기가 원래대로 되돌렸다. "
                               "테스트는 고치지 말고 구현을 고쳐라")
            else:
                check_error = self.check(step) if s["status"] == "completed" else None
            if s["status"] == "completed" and check_error is None:
                if tests:
                    own = saved["locked_tests"] or {}
                    self.update_index(locked_tests={**own, **{f: file_hash(ROOT / f) for f in tests}})
                self.update_step(num, completed_at=now())
                self.commit("test" if tests else "feat", what)
                print(f"  ✓ step {num}: {s.get('summary', '')}")
                return
            if s["status"] == "blocked":
                self.update_step(num, blocked_at=now())
                self.update_top("blocked")
                self.commit("wip", what)
                die(f"step {num} blocked: {s.get('blocked_reason', '')}", code=2)

            prev_error = check_error or s.get("error_message") or fallback
            if attempt < MAX_ATTEMPTS:
                self.update_step(num, status="pending", error_message=None, summary=None)
                print(f"  ↻ 실패: {prev_error.splitlines()[0]}")
            else:
                self.update_step(num, status="error", failed_at=now(), summary=None,
                                 error_message=f"[{MAX_ATTEMPTS}회 시도 후 실패] {prev_error}")
                self.update_top("error")
                self.commit("wip", what)
                die(f"step {num}이 {MAX_ATTEMPTS}번 모두 실패했습니다: {prev_error.splitlines()[0]}")

    # --- 리뷰 ---

    def ask(self, log_name, schema, *args):
        """Claude를 실행해 schema에 맞는 답을 받는다. 받지 못하면 None."""
        cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(schema), *args]
        log = self.dir / log_name
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                               timeout=self.timeout, stdin=subprocess.DEVNULL)
            write_json(log, {"exit_code": r.returncode, "stdout": r.stdout, "stderr": r.stderr[-2000:]})
            return json.loads(r.stdout)["structured_output"]
        except subprocess.TimeoutExpired:
            write_json(log, {"timeout": self.timeout})
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
        return None

    def previous_review(self):
        """마지막으로 커밋한 리뷰와 그 뒤에 바뀐 것을 보는 방법. 처음이면 빈 문자열."""
        path = self.dir / "review.md"
        commit = git("log", "-1", "--format=%h", "--", path.relative_to(ROOT).as_posix()).stdout.strip()
        if not commit or not path.exists():
            return ""
        return (
            "## 앞 리뷰\n\n"
            f"이 phase는 이미 리뷰했다. 그 뒤에 바뀐 것은 `git diff {commit}..HEAD -- . ':!phases'`다. "
            "막혔던 문제가 해결됐는지와 그 뒤에 바뀐 코드를 먼저 보라. 앞에서 통과한 요구사항을 통과하지 못한 것으로 바꾸려면, "
            "그 뒤에 바뀐 코드 때문이거나 앞 리뷰가 틀렸다는 근거를 evidence에 적어라. "
            "앞 리뷰의 기준이 아래 \"할 일\"과 다르면 \"할 일\"을 따르라.\n\n"
            f"<앞 리뷰>\n{path.read_text(encoding='utf-8')}</앞 리뷰>\n\n"
        )

    def step_files(self):
        return "\n".join(f"- phases/{self.phase}/step{s['step']}.md" for s in self.steps())

    def review(self):
        """코드를 쓰지 않은 새 세션이 읽기 전용으로 브랜치 변경을 리뷰한다. 막아야 할 문제와 사람이 확인할 것을 돌려준다."""
        print(f"  … 리뷰 (모델: {self.review_model})", flush=True)
        base = read_json(self.index_path)["base_commit"]
        prompt = (
            "너는 이 변경을 처음 보는 리뷰어다. 코드를 고치지 말고 읽기만 하라.\n\n"
            f"{self.guardrails()}\n\n---\n\n"
            f"## 리뷰 대상\n\n`git diff {base}..HEAD -- . ':!phases' ':!scripts/execute.py'`로 변경을 보고, 필요하면 파일을 직접 읽어라.\n"
            "각 step의 Acceptance Criteria(테스트 포함)가 통과하는 것은 실행기가 이미 직접 실행해 확인했다. "
            "테스트를 실행하지 말고, 테스트가 무엇을 검사하는지와 코드가 맞는지를 읽어서 판단하라.\n"
            f"구현 계획은 다음 step 파일에 있다:\n{self.step_files()}\n\n"
            f"{self.previous_review()}"
            "## 할 일\n\n"
            "1. requirements: docs의 요구사항과 step 파일의 작업을 하나씩 나열하고 코드에서 근거(evidence: 파일과 함수 이름)를 찾아 판단하라. "
            "만들지 않기로 한 것, 다음 단계로 미룬 것, 금지사항은 나열하지 마라. 그것을 어겼을 때만 findings에 적어라.\n"
            "   - implemented: 구현됐는가. 근거를 찾지 못하면 false다.\n"
            "   - tested: 그 동작을 실제로 검사하는 테스트가 있으면 \"yes\", 없으면 \"no\"다. 근거를 찾지 못하면 \"no\"다.\n"
            "     실제 기기나 실제 외부 서비스가 있어야만 볼 수 있어 테스트로 검사할 것이 전혀 없으면 \"human\"이다. "
            "일부라도 테스트로 검사할 수 있으면(설정값, 계산, 화면 크기에 따른 배치, 가짜 객체나 시각을 넣어 만들 수 있는 상태) "
            "그 부분에 테스트가 있는지로 \"yes\"나 \"no\"를 정하라. 테스트를 쓰기 번거롭다는 이유로 \"human\"을 쓰지 마라.\n"
            "   - human_check: 테스트가 있어도 실제 기기나 실제 외부 서비스에서 한 번 봐야 하는 것이 있으면, "
            "사람이 무엇을 어떻게 확인할지 한 문장으로 적어라. tested가 \"human\"이면 반드시 적고, 확인할 것이 없으면 빈 문자열로 두어라.\n"
            "2. findings: 문제를 찾아라. 다음은 blocker다: 요구사항과 다른 동작, 실행하면 드러나는 버그, 보안 문제, "
            "CLAUDE.md의 CRITICAL 규칙 위반, 만들지 않기로 한 것이나 금지사항을 어긴 것, 항상 통과하거나 실제 동작을 검사하지 않는 테스트. "
            "그 밖의 개선점은 minor다. 추측이 아니라 코드에서 확인한 것만 적어라.\n"
            "3. summary: 전체 평가 한두 문장."
        )
        review = self.ask("review-output.json", REVIEW_SCHEMA, "--model", self.review_model,
                          "--allowedTools", REVIEW_TOOLS, "--disallowedTools", "Edit,Write,NotebookEdit", "--", prompt)
        if review is None:
            log = (self.dir / "review-output.json").relative_to(ROOT)
            die(f"리뷰 결과를 받지 못했습니다. {log}를 확인하세요. 다시 실행하면 리뷰만 다시 합니다")
        self.restore_protected()

        for q in review["requirements"]:
            q["human_check"] = q["human_check"].strip()
            if q["tested"] == "human" and not q["human_check"]:
                q["tested"] = "no"  # 무엇을 확인할지 적지 않았으면 그냥 테스트가 없는 것이다
        problems = [f"[{f['file']}] {f['issue']}" for f in review["findings"] if f["severity"] == "blocker"]
        problems += [f"요구사항 미{'구현' if not q['implemented'] else ' 테스트'}: {q['requirement']}"
                     for q in review["requirements"] if not q["implemented"] or q["tested"] == "no"]
        checks = [f"{q['requirement']}: {q['human_check']}" for q in review["requirements"] if q["human_check"]]
        lines = [f"# 리뷰: {self.phase}", "", f"- 시각: {now()}", f"- 범위: `{base[:7]}..HEAD`", f"- 리뷰 모델: {self.review_model}",
                 f"- 결과: {'통과' if not problems else f'막아야 할 문제 {len(problems)}건'}", "",
                 review["summary"], "", "## 요구사항", "", "| 요구사항 | 구현 | 테스트 | 근거 |", "|---|---|---|---|"]
        lines += [f"| {q['requirement']} | {'✓' if q['implemented'] else '✗'} | "
                  f"{ {'yes': '✓', 'no': '✗', 'human': '사람'}[q['tested']]} | {q['evidence']} |"
                  for q in review["requirements"]]
        if checks:
            lines += ["", "## 사람이 확인할 것", "", *(f"- {c}" for c in checks)]
        if self.fixed:
            lines += ["", "## 자동으로 고친 것", "", *(f"{n}. {text}" for n, text in enumerate(self.fixed, 1))]
        lines += ["", "## 발견한 문제", ""]
        lines += [f"- **{f['severity']}** `{f['file']}`: {f['issue']} → {f['suggestion']}" for f in review["findings"]] or ["- 없음"]
        (self.dir / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return problems, checks

    def uncommitted(self):
        """phases 밖에서 커밋하지 않은 변경. 리뷰는 커밋한 것만 본다."""
        return git("status", "--porcelain", "--", ".", ":!phases", *SECRET_EXCLUDES).stdout.splitlines()

    def fix(self, problems, prev_error, num):
        """새 세션이 리뷰에서 막힌 문제를 고친다. 확인을 통과하면 커밋하고 None, 아니면 이유를 돌려준다."""
        print(f"  … 자동 수정 {num}/{MAX_FIXES}", flush=True)
        last = self.steps()[-1]
        last = {**last, "text": (self.dir / f"step{last['step']}.md").read_text(encoding="utf-8")}
        index, locked = self.index_path.read_text(encoding="utf-8"), self.all_locks()
        review_rel = (self.dir / "review.md").relative_to(ROOT)
        prompt = "\n\n---\n\n".join(p for p in (
            "리뷰에서 막힌 문제만 고쳐라. 이 세션은 사람 없이 실행되므로 질문하지 마라.",
            self.guardrails(),
            "## 막힌 문제\n\n" + "\n".join(f"- {p}" for p in problems)
            + f"\n\n근거와 제안은 `{review_rel}`에 있다. 구현 계획은 다음 step 파일에 있다:\n{self.step_files()}",
            f"## 이전 시도가 실패했다. 아래 내용을 보고 고쳐라\n\n{prev_error}" if prev_error else "",
            "## 작업 규칙\n\n"
            "1. 위의 막힌 문제만 고쳐라. minor로 적힌 것이나 다른 개선은 하지 마라.\n"
            "2. 테스트가 없다는 문제면 그 동작을 실제로 검사하는 테스트를 더하라. 구현을 잠깐 망가뜨리면 실패하는지 확인하고 되돌려라.\n"
            "3. 리뷰를 통과하려고 기존 테스트를 약하게 하거나 지우지 마라."
            + (f" 다음 파일은 잠겨 있으니 테스트는 새 파일에 써라: {', '.join(locked)}" if locked else "") + "\n"
            "4. CLAUDE.md, docs/, phases/, scripts/execute.py는 고치지 마라. git commit도 하지 마라. 실행기가 커밋한다.\n"
            "5. 끝나기 전에 아래 명령이 통과하는지 확인하라. 실행기가 다시 실행해 확인한다.\n"
            "6. 하나라도 사람이 정하거나 해야 하면(요구사항이 애매함, 기준 문서를 고쳐야 함, 비밀 값이나 외부 서비스가 필요함, "
            "명령 권한이 거부됨) 아무것도 바꾸지 말고 status를 \"blocked\"로, summary에 무엇이 필요한지 적어라. "
            "다 고쳤으면 status를 \"fixed\"로, summary에 무엇을 고쳤는지 한 줄로 적어라.",
            last["text"][last["text"].find("## Acceptance Criteria"):] if "## Acceptance Criteria" in last["text"] else "",
        ) if p)
        result = self.ask(f"fix{num}-output.json", FIX_SCHEMA, "--permission-mode", self.mode, "--", prompt)

        # 세션이 고치면 안 되는 것을 되돌린다
        self.restore_protected()
        self.index_path.write_text(index, encoding="utf-8")
        rules = git("status", "--porcelain", "--", "CLAUDE.md", "docs").stdout.splitlines()
        if rules:
            # 사람이 동시에 고쳤을 수도 있어서 되돌리지 않는다
            die("자동으로 고치는 동안 기준 문서가 바뀌어 멈췄습니다. 커밋하지 않고 그대로 두었으니 확인하세요:\n"
                + "\n".join(f"    {line}" for line in rules), code=4)
        changed = self.restore_locked(locked, [])
        if changed:
            return (f"잠긴 테스트 파일을 수정함: {', '.join(changed)}. 실행기가 원래대로 되돌렸다. "
                    "테스트는 새 파일에 쓰고 잠긴 파일은 고치지 마라")
        if result is None:
            return f"고친 결과를 받지 못함. 로그: phases/{self.phase}/fix{num}-output.json"
        if result["status"] == "blocked":
            die(f"리뷰에서 막힌 문제에 사람이 필요합니다: {result['summary']}", code=4)
        error = self.check(last)
        if error:
            return error
        self.fixed.append(result["summary"])
        self.commit("fix", f"review fix {num}")
        print(f"  ✓ 고침: {result['summary']}")
        return None

    def review_until_pass(self):
        """리뷰하고, 막히면 고치고 다시 리뷰한다. 통과하면 사람이 확인할 것을 돌려준다."""
        fixes = 0
        review_rel = (self.dir / "review.md").relative_to(ROOT)
        while True:
            others = self.uncommitted()
            if others:
                print(f"    경고: 커밋하지 않은 변경은 리뷰하지 않습니다: {', '.join(line[3:] for line in others)}")
            problems, checks = self.review()
            if not problems:
                return checks
            self.update_top("review")
            self.commit("chore", "review", "phases")
            print(f"  ↻ 리뷰에서 막아야 할 문제 {len(problems)}건")
            for p in problems:
                print(f"    - {p}")
            guide = (f"{review_rel}를 보고,\n    고칠 step을 phases/{self.phase}/index.json에 추가하거나 직접 고쳐 커밋한 뒤 다시 실행하세요")
            if others:
                die(f"커밋하지 않은 변경과 섞일 수 있어 자동으로 고치지 않았습니다. {guide}", code=4)
            error = None
            while True:
                if fixes == MAX_FIXES:
                    left = "\n    커밋하지 않은 변경은 검사를 통과하지 못한 마지막 수정입니다" if self.uncommitted() else ""
                    die(f"자동으로 {MAX_FIXES}번 고쳤지만 리뷰를 통과하지 못했습니다. {guide}{left}", code=4)
                fixes += 1
                error = self.fix(problems, error, fixes)
                if error is None:
                    break
                print(f"  ↻ 수정 실패: {error.splitlines()[0]}")

    def run(self):
        print(f"\n== phase: {self.phase} ==")
        self.preflight()
        while (step := next((s for s in self.steps() if s["status"] == "pending"), None)):
            self.run_step(step)
        checks = self.review_until_pass()
        self.update_index(completed_at=now())
        self.update_top("completed")
        self.commit("chore", "done", "phases")
        if self.push:
            r = git("push", "-u", "origin", self.branch)
            if r.returncode != 0:
                die(f"push 실패: {r.stderr.strip()}")
        print(f"  ✓ 리뷰 통과: {(self.dir / 'review.md').relative_to(ROOT)}")
        if checks:
            print("  사람이 확인할 것:")
            for c in checks:
                print(f"    - {c}")
        print(f"  ✓ phase {self.phase} 완료")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("phase", help="phases/ 아래 디렉터리 이름 (예: 0-mvp)")
    ap.add_argument("--push", action="store_true", help="리뷰 통과 후 브랜치를 push")
    ap.add_argument("--bypass", action="store_true", help="step 세션의 권한 확인을 끔 (가드 훅만 남음, 리뷰는 항상 읽기 전용)")
    ap.add_argument("--timeout", type=int, default=1800, help="세션 한 번의 제한 시간(초)")
    ap.add_argument("--review-model", default="sonnet",
                    help="리뷰 세션 모델. step 세션(기본 모델)과 다르게 두어 같은 실수를 덜 공유하게 한다 (기본: sonnet)")
    a = ap.parse_args()
    Runner(a.phase, a.push, a.bypass, a.timeout, a.review_model).run()


if __name__ == "__main__":
    main()
