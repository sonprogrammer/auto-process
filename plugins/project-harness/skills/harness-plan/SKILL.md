---
name: harness-plan
description: 구현할 기능을 독립 세션에서 실행할 수 있는 step들로 나눠 phases/ 파일을 만들고, scripts/execute.py로 자동 실행할 수 있게 준비한다. 사용자가 "phase 만들어줘", "step으로 나눠줘", "구현 계획 세워서 자동 실행", "harness plan"이라고 하거나 /project-harness:harness-plan을 입력할 때 사용한다.
---

# phase 설계

만든 step은 `scripts/execute.py`가 하나씩 **새 Claude 세션**에서 사람 없이 실행한다. 그래서 각 step 파일은 그 파일만 읽고도 작업할 수 있어야 한다.

## 1. 파악

- `CLAUDE.md`와 `docs/` 아래 문서(PRD, ARCHITECTURE, ADR 등)를 읽는다. 없으면 무엇을 만들지 사용자에게 묻는다.
- `.design/`이 있으면 디자인 기준(`system.md`), 화면 흐름(`flows/`), 시안(`mockups/`)을 읽는다. 시안이 여러 개인데 어느 것을 골랐는지 알 수 없으면 사용자에게 묻는다.
- 기존 코드가 있으면 구조와 테스트·빌드 명령을 확인한다.
- 구현 전에 정해야 할 기술적 결정(라이브러리, 데이터 구조, 외부 서비스 등)이 있으면 선택지와 추천을 제시하고 사용자와 정한다. 정한 내용은 `docs/ADR.md`에 남기자고 제안한다. step 세션은 이 대화를 볼 수 없다.

### 요구사항 목록

step을 나누기 전에 번호 붙은 요구사항 목록이 있는지 본다. 리뷰와 테스트 표(원칙 9)가 이 목록을 하나씩 대조한다.

- 이번 phase의 목록이 있으면 그대로 쓴다. 하나씩 확인할 수 없는 항목은 고치자고 제안한다.
- 없으면 `docs/PRD.md` 같은 기획서와 이 대화에서 정한 것을 보고 `docs/requirements.md` 초안을 쓴다.
  - `- [ ] R1. {누가 무엇을 하면 무엇이 된다}` 형식으로, 한 줄에 하나씩 확인할 수 있게 쓴다. "검색이 잘 된다"가 아니라 "두 글자를 치면 결과가 나온다"처럼 쓴다.
  - 화면에 나오는 문구와 조건에 따라 바뀌는 표시, 실패했을 때의 동작도 적는다.
  - 이번 phase에 만들 것만 적는다. 나중에 만들 것은 `docs/later/`에 두고, 끝난 phase의 목록은 `docs/done/`으로 옮긴다. `docs/` 바로 아래의 문서는 모든 step과 리뷰에 전달되어, 만들지 않은 것을 빠진 요구사항으로 볼 수 있다.
  - 기획서에 없어서 추측한 것은 "(추측)"을 붙이고, 결과를 크게 바꾸는 것은 사용자에게 묻는다.
- 목록을 사용자에게 보여 주고 승인받은 뒤 다음으로 넘어간다. 승인받으면 "(추측)"을 지운다.

## 2. step 초안 → 승인

step 목록(이름, 한 줄 작업, AC 명령), 요구사항마다 어떤 테스트로 확인할지 적은 표(원칙 9), 설계 요약(`docs/ARCHITECTURE.md`에 쓸 내용)을 먼저 보여주고 피드백을 받는다. 설계 원칙:

1. **작게**: step 하나는 레이어나 모듈 하나만 다룬다. 한 세션이 30분 안에 끝낼 크기로 나눈다.
2. **자기완결**: "앞에서 논의한 대로" 같은 말은 쓰지 않는다. 필요한 정보는 전부 파일 안에 적는다.
3. **읽을 파일을 명시**: 관련 문서 경로와 이전 step이 만든 파일 경로를 적는다. 화면을 만드는 step에는 `.design/system.md`와 그 화면의 흐름, 고른 시안 파일도 적는다. `.design/`은 step 세션에 자동으로 전달되지 않는다.
4. **인터페이스까지만**: 함수·타입 시그니처와 꼭 지켜야 할 규칙(보안, 멱등성, 데이터 무결성)만 정하고, 구현은 세션에 맡긴다.
5. **AC는 실행할 수 있는 명령**: "잘 동작한다"가 아니라 `pnpm test`, `uv run pytest tests/test_x.py`처럼 이 프로젝트에서 실제로 쓰는 명령으로 쓴다.
   execute.py는 세션이 완료를 보고하면 이 블록을 `bash -e -o pipefail`로 직접 다시 실행하고, **종료 코드만으로** 통과를 판단한다. 그래서 출력값을 확인하려면 주석(`# 출력: 212.0`)이 아니라 `test "$(python3 -m app.cli 100)" = "212.0"`처럼 실패하면 0이 아닌 코드로 끝나는 명령으로 쓴다. 서버 실행처럼 끝나지 않는 명령은 넣지 않는다.
   **마지막 step의 AC는 전체 검사**(전체 테스트, 린트, 타입 검사, 빌드, 브라우저 테스트 중 이 프로젝트에 있는 것)로 쓴다. 리뷰에서 막힌 문제를 자동으로 고친 뒤 실행기가 이 명령으로 확인한다.
6. **금지사항은 이유와 함께**: "X를 하지 마라. 이유: Y"
7. **이름**: kebab-case (`project-setup`, `api-layer`, `auth-flow`)
8. **TDD 쌍**: 동작을 만드는 기능은 `test` step과 `impl` step을 한 쌍으로 나눈다. 프로젝트 초기 설정처럼 테스트할 동작이 없는 step에는 type을 붙이지 않는다.
   - **`test` step (Red)**: 테스트 파일만 쓴다. 검사할 동작(입력, 기대 출력, 에러 상황)을 step 파일에 구체적으로 적는다. AC는 **지금은 실패해야 하는** 그 테스트 명령이다. index.json의 `red_expect`에는 "아직 구현이 없어서" 실패할 때 출력에 나오는 내용을 정규식으로 적는다(예: Python `ModuleNotFoundError|ImportError|AssertionError`, Jest `Cannot find module|Expected`). 테스트 파일 자체의 문법 오류 같은 엉뚱한 실패를 Red로 인정하지 않기 위해서다. 실행기는 AC가 실패하고, 출력이 `red_expect`와 맞고, `tests`에 적은 파일이 생겨야 완료로 인정한다. 그리고 그 파일들을 잠근다. 잠금은 이후 phase에서도 유지된다.
   - **`impl` step (Green)**: 구현만 한다. AC는 같은 테스트와 전체 테스트가 **통과하는** 명령이다. 잠긴 테스트 파일을 바꾸면 실행기가 되돌리고 실패로 처리하므로, step 파일에 "테스트는 고치지 마라"를 따로 적을 필요는 없다.
   - 나중의 `test` step(다른 phase 포함)이 이미 잠긴 파일에 테스트를 더하거나 요구사항이 바뀌어 고쳐야 하면, 그 파일을 자기 `tests`에 다시 적는다.
9. **요구사항마다 테스트**: step은 AC만 통과하면 끝나므로, 테스트 목록에 빠진 것은 마지막 리뷰에서야 드러난다. 초안을 보여주기 전에 `요구사항 | step | 확인할 테스트` 표를 만들어 빈칸이 없게 한다.
   - step의 "작업"에 적은 화면 문구와 조건에 따라 바뀌는 표시도 하나씩 센다. "없다"만 검사하지 말고 나타나는 경우도 검사한다.
   - 하루가 지나야 나오는 화면처럼 브라우저로 만들기 어려운 상태는 시각이나 값을 넣는 단위 테스트로 확인한다.
   - 실제 기기나 실제 외부 서비스에서만 볼 수 있는 것은 표에 "사람이 확인"이라고 적는다. 그중 테스트할 수 있는 부분(설정값, 화면 크기 등)은 테스트로 적는다.

## 3. 파일 생성 (승인 후)

phase 이름은 `{순번}-{slug}` 형식이다 (예: `0-mvp`, `1-auth`).

**`docs/ARCHITECTURE.md`**: step 세션들이 같은 설계를 보고 구현하도록 가장 먼저 쓴다. 이미 있으면 이번 phase에서 바뀌는 부분만 고친다.
- 폴더 구조와 역할, 데이터(표, 필드, 관계), API(경로, 입력, 출력, 에러), 모듈 사이의 흐름 중 이 프로젝트에 있는 것만 적는다.
- 이번 phase에 필요한 것만 적는다. 나중에 만들 것을 적으면 리뷰가 구현되지 않은 요구사항으로 볼 수 있다.
- 결정한 이유는 여기에 쓰지 않고 `docs/ADR.md`에 둔다.
- 파일 한두 개짜리 스크립트처럼 적을 설계가 없으면 만들지 않는다.

**`phases/index.json`**: 있으면 `phases` 배열에 추가한다.
```json
{ "phases": [ { "dir": "0-mvp", "status": "pending" } ] }
```

**`phases/{phase}/index.json`**: 타임스탬프, `locked_tests`, `base_commit`은 execute.py가 기록하므로 넣지 않는다. `type`이 `test`인 step에는 `tests`(작성할 테스트 파일 경로 목록)와 `red_expect`가 반드시 있어야 한다.
```json
{
  "project": "<프로젝트 이름>",
  "phase": "0-mvp",
  "steps": [
    { "step": 0, "name": "project-setup", "status": "pending" },
    { "step": 1, "name": "convert-tests", "type": "test", "tests": ["tests/test_convert.py"], "red_expect": "ModuleNotFoundError|ImportError", "status": "pending" },
    { "step": 2, "name": "convert-impl", "type": "impl", "status": "pending" }
  ]
}
```

**`phases/{phase}/step{N}.md`**:
````markdown
# Step {N}: {이름}

## 먼저 읽을 파일
- `docs/ARCHITECTURE.md`
- {이전 step에서 만들거나 바꾼 파일 경로}
- {화면을 만드는 step이면 `.design/system.md`, 그 화면의 흐름, 고른 시안}

## 작업
{파일 경로, 시그니처, 꼭 지킬 규칙}

## 테스트로 확인할 것
- {요구사항 번호와 동작. 화면 문구와 조건에 따라 바뀌는 표시도 적는다}

## Acceptance Criteria
```bash
{이 프로젝트의 실제 검증 명령}
```

## 금지사항
- {X를 하지 마라. 이유: Y}
- 기존 테스트를 깨뜨리지 마라
````

## 4. 실행 준비

1. 이 스킬의 기본 디렉터리 아래 `scripts/execute.py`를 프로젝트의 `scripts/execute.py`로 복사한다. 이미 있으면 덮어쓰지 말고, 다르면 차이를 알려준다.
2. step 세션은 기본적으로 `.claude/settings.json`의 `permissions.allow`에 있는 Bash 명령만 실행할 수 있다. 각 step의 AC 명령과 설치 명령이 allow에 있는지 확인하고, 없으면 추가하자고 제안한다. 빠지면 그 step은 `blocked`로 멈춘다.
   allow 목록은 이 폴더가 신뢰된 워크스페이스일 때만 적용된다. 이 폴더에서 claude를 대화형으로 연 적이 없다면 한 번 열어 신뢰 창을 승인하라고 안내한다. 신뢰되지 않은 폴더면 execute.py가 exit 3으로 멈춘다.
3. git 저장소가 아니거나 커밋되지 않은 변경이 있으면 알려준다. execute.py가 `feat-{phase}` 브랜치를 만들고 step마다 커밋하기 때문이다.

## 5. 안내

사용자에게 아래 실행 방법을 알려준다. 실행은 사용자가 터미널에서 한다.

```bash
python3 scripts/execute.py 0-mvp            # 순서대로 실행
python3 scripts/execute.py 0-mvp --push     # 끝나면 push
python3 scripts/execute.py 0-mvp --review-model opus   # 리뷰 모델 변경 (기본 sonnet)
nohup python3 scripts/execute.py 0-mvp > phases/0-mvp/run.log 2>&1 &   # 백그라운드
```

- 모든 step이 끝나면 코드를 쓰지 않은 새 세션이 읽기 전용으로 브랜치 변경을 리뷰해 `phases/{phase}/review.md`를 남긴다. 리뷰는 step과 다른 모델(기본 sonnet)로 돌려 같은 실수를 덜 공유하게 한다. 요구사항마다 구현과 테스트 여부를 확인하므로, **docs의 요구사항은 하나씩 확인할 수 있게 목록으로 적는 것이 좋다.**
- 리뷰에서 막히면 새 세션이 고치고, 마지막 step의 AC로 확인해 커밋한 뒤 다시 리뷰한다. 최대 2번까지 하므로 세션과 리뷰가 그만큼 더 돌 수 있다. 커밋하지 않은 변경이 있으면 섞이지 않게 자동으로 고치지 않는다.
- 실제 기기나 외부 서비스에서만 볼 수 있는 것은 막지 않고 `review.md`의 "사람이 확인할 것"에 모은다. 끝나면 이것을 직접 확인하라고 안내한다.
- 종료 코드: 0 완료, 1 실패(error), 2 blocked, 3 신뢰되지 않은 폴더, 4 리뷰에서 막아야 할 문제 발견.
- 자동으로 고쳐도 막히거나 사람이 정해야 하면 종료 코드 4로 멈춘다. `review.md`를 보고, 고칠 step을 phase에 추가하거나 직접 고쳐 커밋한 뒤 다시 실행한다. 남은 step이 없으면 리뷰부터 다시 한다.
- `error`나 `blocked`로 멈추면 `phases/{phase}/index.json`의 사유를 보고 해결한 뒤, 그 step의 `status`를 `"pending"`으로 바꾸고 다시 실행한다.
- 같은 원인으로 또 멈추지 않게 하려면 `/project-harness:harness-improve`로 하네스를 보강한다.
