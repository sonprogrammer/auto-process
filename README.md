# auto-process

새 프로젝트마다 재사용하는 Claude Code 하네스 플러그인(`project-harness`)을 담은 로컬 마켓플레이스.

## 설치 (한 번만)

```
/plugin marketplace add ~/developer/auto-process
/plugin install project-harness@auto-process
```

## 사용

| 시점 | 명령 | 하는 일 |
|---|---|---|
| 새 프로젝트 시작 | `/project-harness:harness-init` | 스택(Node/Python/무관)을 감지해 `CLAUDE.md`와 `.claude/settings.json` 생성 |
| 기능 구현 계획 | `/project-harness:harness-plan` | docs를 읽고 step으로 나눠 `phases/`를 만들고 `scripts/execute.py`를 복사 |
| 자동 실행 | `python3 scripts/execute.py <phase>` | step마다 새 Claude 세션 실행, 세션이 완료를 보고하면 AC 명령을 직접 다시 실행해 확인, 실패하면 재시도, step마다 커밋 |
| 작업 중 마찰이 생겼을 때 | `/project-harness:harness-improve` | 세션의 실수, 반복 지시, phases의 실패 기록을 근거로 프로젝트 하네스 보강 제안 |
| 항상 | (자동) | 공통 가드 훅이 위험한 Bash 명령을 막음 |

## 구조

```
plugins/project-harness/
├── .claude-plugin/plugin.json
├── hooks/            # 공통 가드 (모든 프로젝트)
└── skills/
    ├── harness-init/    # + templates/ (CLAUDE.md, settings.*.json)
    ├── harness-plan/    # + scripts/execute.py
    └── harness-improve/
tests/                   # execute.py 테스트 (가짜 claude 사용)
```

- 프로젝트별 보강 결과는 각 프로젝트의 `CLAUDE.md`와 `.claude/`에 쌓입니다.
- 모든 프로젝트에 공통인 규칙이 생기면 이 플러그인의 가드 훅이나 템플릿에 올리고 `plugin.json`의 version을 올립니다.

## execute.py의 검증

- **AC 재검증**: 세션이 완료라고 보고하면 실행기가 step 파일의 AC 명령을 직접 다시 실행합니다. AC는 세션 실행 전에 읽어 둔 원본으로 검사합니다.
- **TDD**: `"type": "test"` step은 AC가 **실패하고** 그 출력이 `red_expect`와 맞아야(Red) 완료되고, 그때 `tests` 파일이 잠깁니다. 잠금은 이후 phase에서도 유지됩니다. 잠긴 파일이 바뀌면 실행기가 되돌리고 실패로 처리합니다.
- **보호 파일**: 세션이 index.json의 실행기 필드(잠금 기록 등), 다른 phase의 기록, step 파일, `scripts/execute.py`를 고치면 실행 후 되돌리고, `phases/`에 새로 만든 파일은 지웁니다.
- **리뷰**: 모든 step이 끝나면 새 세션이 읽기 전용(편집 도구 금지, git 조회만 허용)으로 브랜치 변경을 리뷰해 `review.md`를 남깁니다. 리뷰는 step과 다른 모델(기본 `sonnet`, `--review-model`로 변경)로 돌립니다. blocker가 있거나 구현·테스트되지 않은 요구사항이 있으면 phase를 완료하지 않고 exit 4로 멈춥니다.
- **남는 한계**: 리뷰 모델을 달리해도 모두 Claude라서 PRD를 똑같이 잘못 이해하면 함께 틀릴 수 있습니다. 그래서 `harness-plan` 초안과 `review.md`는 사람이 확인합니다.

## execute.py 권한 모드

기본은 `acceptEdits`입니다. 파일 편집은 자동으로 허용하고, Bash는 프로젝트 `.claude/settings.json`의 allow에 있는 명령만 실행합니다. 허용되지 않은 명령이 필요하면 step이 `blocked`로 멈추고, 그 명령을 allow에 추가하는 것이 하네스 보강입니다. `--bypass`는 모든 권한 확인을 끄고 가드 훅만 남깁니다.

## 개발

```
python3 -m unittest discover plugins/project-harness/tests
claude plugin validate plugins/project-harness
```
