# auto-process

새 프로젝트마다 재사용하는 Claude Code 하네스 플러그인(`project-harness`)을 담은 로컬 마켓플레이스.

## 설치

Claude Code 안에서 실행합니다.

```
/plugin marketplace add ~/developer/auto-process
/plugin install project-harness@auto-process
```

- 설치 범위는 설치할 때 고릅니다. **user**(기본): 모든 프로젝트, **project**: 그 프로젝트만 (팀과 공유), **local**: 그 프로젝트만 (나만).
- 설치만으로는 프로젝트에 파일이 생기지 않습니다. 스킬을 실행할 때 생깁니다.
- 설치 후 Claude Code를 다시 시작합니다.
- 플러그인을 고친 뒤 반영: `plugin.json`의 version을 올리고 `claude plugin marketplace update auto-process`, `claude plugin update project-harness@auto-process` 후 재시작.
- 삭제: `/plugin uninstall project-harness@auto-process`

## 사용법

새 프로젝트에서 이 순서로 진행합니다.

1. **폴더 신뢰**: 프로젝트 폴더에서 `claude`를 한 번 실행해 신뢰 창을 승인합니다. 신뢰하지 않으면 `.claude/settings.json`의 허용 목록이 자동 실행에 적용되지 않습니다.
2. **하네스 만들기**: `/project-harness:harness-init` → `CLAUDE.md`와 `.claude/settings.json`이 생깁니다. `TODO`로 남은 곳을 채웁니다.
3. **기획 두기**: `docs/PRD.md`에 무엇을 만들지 적습니다. 번호 붙은 요구사항 목록은 없어도 됩니다.
4. **계획**: `/project-harness:harness-plan` → 요구사항 목록이 없으면 `docs/requirements.md` 초안을 먼저 씁니다. 리뷰가 이 목록을 하나씩 대조하므로 **직접 읽고 승인**합니다. 이어서 step 초안을 **직접 읽고 승인**하면 `docs/ARCHITECTURE.md`(설계), `phases/`, `scripts/execute.py`가 생깁니다.
5. **자동 실행**: 터미널에서
   ```
   python3 scripts/execute.py 0-mvp
   ```
   step마다 새 Claude 세션이 구현하고, 실행기가 AC를 직접 확인해 커밋합니다. 끝나면 다른 모델이 리뷰하고, 막히면 자동으로 고쳐 다시 리뷰합니다(최대 2번).
6. **확인**: `phases/0-mvp/review.md`를 읽고, "사람이 확인할 것"을 직접 확인한 뒤 `feat-0-mvp` 브랜치를 머지합니다.
7. **보강**: 막히거나 같은 지시를 반복하게 되면 `/project-harness:harness-improve`.

위험한 Bash 명령(`rm -rf /`, main 강제 푸시, `curl | sh`)은 가드 훅이 항상 막습니다.

### execute.py 옵션

| 옵션 | 뜻 |
|---|---|
| `--push` | 리뷰 통과 후 브랜치 push |
| `--bypass` | step 세션의 권한 확인을 끔 (가드 훅만 남음) |
| `--timeout 초` | 세션 한 번의 제한 시간 (기본 1800) |
| `--review-model 모델` | 리뷰 모델 (기본 `sonnet`) |

백그라운드 실행: `nohup python3 scripts/execute.py 0-mvp > phases/0-mvp/run.log 2>&1 &`

### 멈췄을 때 (종료 코드)

| 코드 | 뜻 | 할 일 |
|---|---|---|
| 0 | 완료 | `review.md` 확인 |
| 1 | step이 3번 실패 | index.json의 `error_message`를 보고 고친 뒤 status를 `pending`으로 바꿔 다시 실행 |
| 2 | blocked | `blocked_reason` 해결 (대개 allow 목록에 명령 추가) 후 `pending`으로 바꿔 다시 실행 |
| 3 | 신뢰되지 않은 폴더 | 1번(폴더 신뢰) 후 다시 실행 |
| 4 | 자동으로 고쳐도 리뷰에서 막힘, 또는 사람이 정해야 함 | `review.md`를 보고 고칠 step을 추가하거나 직접 고쳐 커밋한 뒤 다시 실행 |

## 구조

```
plugins/project-harness/
├── .claude-plugin/plugin.json
├── hooks/            # 공통 가드 (모든 프로젝트)
└── skills/
    ├── harness-init/    # + templates/ (CLAUDE.md, settings.*.json)
    ├── harness-plan/    # + scripts/execute.py
│   └── harness-improve/
└── tests/              # execute.py 테스트 (가짜 claude 사용)
```

- 프로젝트별 보강 결과는 각 프로젝트의 `CLAUDE.md`와 `.claude/`에 쌓입니다.
- 모든 프로젝트에 공통인 규칙이 생기면 이 플러그인의 가드 훅이나 템플릿에 올리고 `plugin.json`의 version을 올립니다.

## execute.py의 검증

- **AC 재검증**: 세션이 완료라고 보고하면 실행기가 step 파일의 AC 명령을 직접 다시 실행합니다. AC는 세션 실행 전에 읽어 둔 원본으로 검사합니다.
- **TDD**: `"type": "test"` step은 AC가 **실패하고** 그 출력이 `red_expect`와 맞아야(Red) 완료되고, 그때 `tests` 파일이 잠깁니다. 잠금은 이후 phase에서도 유지됩니다. 잠긴 파일이 바뀌면 실행기가 되돌리고 실패로 처리합니다.
- **보호 파일**: 세션이 index.json의 실행기 필드(잠금 기록 등), 다른 phase의 기록, step 파일, `scripts/execute.py`를 고치면 실행 후 되돌리고, `phases/`에 새로 만든 파일은 지웁니다.
- **리뷰**: 모든 step이 끝나면 새 세션이 읽기 전용(편집 도구 금지, git 조회만 허용)으로 브랜치 변경을 리뷰해 `review.md`를 남깁니다. 리뷰는 step과 다른 모델(기본 `sonnet`, `--review-model`로 변경)로 돌립니다. blocker가 있거나 구현·테스트되지 않은 요구사항이 있으면 막습니다. 만들지 않기로 한 것은 요구사항으로 세지 않습니다. 실제 기기나 외부 서비스에서만 볼 수 있는 것은 막지 않고 "사람이 확인할 것"에 모읍니다. 두 번째 리뷰부터는 앞 리뷰와 그 뒤에 바뀐 것을 함께 봅니다.
- **자동 수정**: 리뷰에서 막히면 새 세션이 막힌 문제만 고치고, 실행기가 마지막 step의 AC로 확인해 커밋한 뒤 다시 리뷰합니다. 최대 2번이고, 그래도 막히거나 사람이 정해야 하면 exit 4로 멈춥니다. 잠긴 테스트를 고치면 되돌리고, 기준 문서(`CLAUDE.md`, `docs/`)가 바뀌면 커밋하지 않고 멈춥니다. 커밋하지 않은 변경이 있으면 섞이지 않게 고치지 않습니다.
- **남는 한계**: 리뷰 모델을 달리해도 모두 Claude라서 PRD를 똑같이 잘못 이해하면 함께 틀릴 수 있습니다. 그래서 `harness-plan` 초안과 `review.md`는 사람이 확인합니다.

## execute.py 권한 모드

기본은 `acceptEdits`입니다. 파일 편집은 자동으로 허용하고, Bash는 프로젝트 `.claude/settings.json`의 allow에 있는 명령만 실행합니다. 허용되지 않은 명령이 필요하면 step이 `blocked`로 멈추고, 그 명령을 allow에 추가하는 것이 하네스 보강입니다. `--bypass`는 모든 권한 확인을 끄고 가드 훅만 남깁니다.

## 기존 하네스 프레임워크와 달라진 점

phases/와 `execute.py`로 step마다 새 세션을 띄워 실행하고, 실패하면 재시도하고, step마다 커밋하는 뼈대는 기존 하네스 프레임워크에서 가져왔습니다. 그 위에서 바꾼 점은 다음과 같습니다.

**고친 것**
- **가드 훅**: 기존 훅은 `$CLAUDE_TOOL_INPUT`을 읽고 exit 1로 끝나서 실제로 막지 못했습니다. 지금은 표준 입력을 읽고 exit 2로 끝나서 실제로 막습니다.
- **권한**: 기존에는 항상 `--dangerously-skip-permissions`였습니다. 지금은 allow 목록에 있는 명령만 실행하고, `--bypass`는 직접 켜야 합니다. 신뢰되지 않은 폴더는 exit 3으로 알립니다.
- **커밋**: 기존에는 `git add -A`라 `.env`도 커밋될 수 있었습니다. 지금은 비밀 파일을 뺍니다.

**새로 넣은 것**
- **AC 재검증**: 세션이 완료라고 보고해도 실행기가 AC를 직접 다시 실행해 확인합니다. 기존에는 세션의 보고를 그대로 믿었습니다.
- **TDD**: `red_expect`로 Red를 확인하고, 테스트를 잠가 phase가 바뀌어도 유지합니다.
- **보호 파일**: 세션이 실행기 기록, step 파일, 다른 phase, `execute.py`를 고치면 되돌립니다.
- **자동 리뷰**: 기존 `/review`는 수동 명령이었습니다. 지금은 step이 끝나면 다른 모델의 읽기 전용 세션이 요구사항별로 리뷰하고, 막히면 최대 2번 자동으로 고칩니다.
- **플러그인**: 템플릿 저장소를 복사하는 대신 한 번 설치해 모든 프로젝트에서 씁니다.
- **harness-init**: Node와 Python을 감지합니다. 기존에는 Node 전용이었습니다.
- **harness-improve**: 프로젝트마다 하네스를 점차 보강합니다.
- **종료 코드 0~4**와 가짜 claude를 쓰는 테스트 40개.

**가져오지 않은 것**
- **매 응답 후 lint/build/test를 돌리는 Stop 훅**: step의 AC 재검증이 대신합니다.
- **문서 템플릿**(PRD, ARCHITECTURE, UI_GUIDE, ADR): 템플릿 파일은 없습니다. harness-plan이 ARCHITECTURE를 만들고 필요할 때 ADR을 제안합니다.

## 개발

```
python3 -m unittest discover plugins/project-harness/tests
claude plugin validate plugins/project-harness
```
