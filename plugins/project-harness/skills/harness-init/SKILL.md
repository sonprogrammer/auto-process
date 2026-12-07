---
name: harness-init
description: 현재 프로젝트에 Claude Code 하네스(CLAUDE.md, .claude/settings.json)를 처음 깐다. 사용자가 "하네스 깔아줘", "harness init", "새 프로젝트 세팅", "프로젝트 하네스 초기화"라고 하거나 /project-harness:harness-init을 입력할 때 사용한다.
---

# 하네스 초기화

현재 작업 디렉터리를 프로젝트 루트로 보고, 프로젝트 전용 하네스를 만든다. 템플릿은 이 스킬의 기본 디렉터리 아래 `templates/`에 있다.

## 1. 현재 상태 파악

- 이미 `CLAUDE.md`나 `.claude/settings.json`이 있으면 **덮어쓰지 않는다**. 빠진 섹션이나 항목만 보강하자고 제안한다.
- 스택을 감지한다.
  - `package.json`이 있으면 Node/TypeScript. lock 파일로 패키지 매니저를 정한다(`pnpm-lock.yaml` → pnpm, `yarn.lock` → yarn, `bun.lockb` → bun, 그 외 → npm). `package.json`의 `scripts`에서 test·lint·typecheck·build·format 명령을 찾는다.
  - `pyproject.toml`, `requirements.txt`, `uv.lock`이 있으면 Python. `uv.lock`이 있으면 uv, 아니면 pip로 본다. pytest·ruff·mypy 설정이 있는지 확인한다.
  - 둘 다 없으면 스택 무관으로 본다.
- 감지되지 않거나 애매하면 추측하지 말고 사용자에게 묻는다: 프로젝트가 하는 일 한 줄, 테스트·린트 명령.

## 2. 파일 생성

1. `templates/CLAUDE.md`를 바탕으로 프로젝트 루트에 `CLAUDE.md`를 만든다. 확인한 사실만 채우고, 모르는 칸은 `TODO`로 남긴다. 실제로 없는 명령을 지어내지 않는다.
2. 스택에 맞는 settings 템플릿을 `.claude/settings.json`으로 쓴다.
   - Node: `templates/settings.node.json`, Python: `templates/settings.python.json`, 그 외: `templates/settings.base.json`
   - 템플릿의 `npm`은 감지한 패키지 매니저로 바꾸고, 프로젝트에 없는 스크립트에 해당하는 allow 항목은 뺀다.
3. 프로젝트에 포매터(prettier, ruff format 등)가 **실제로 설치되어 있을 때만** 편집 후 포맷하는 PostToolUse 훅을 추가할지 사용자에게 묻는다.
4. `.gitignore`에 `.claude/settings.local.json`이 없으면 추가한다.

## 3. 마무리 보고

만든 파일과 채운 내용, 남은 `TODO`를 짧게 보고한다. 그리고 작업하다가 Claude가 같은 실수를 반복하거나 같은 지시를 여러 번 하게 되면 `/project-harness:harness-improve`로 하네스를 보강하면 된다고 안내한다.
