"""PreToolUse 가드: 위험한 Bash 명령이면 exit 2로 막고 이유를 Claude에게 알린다."""
import json
import re
import sys

BLOCKED = [
    (r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+(/|~|\$HOME)(\s|/?$|/\*)", "루트나 홈 디렉터리를 통째로 지우는 명령"),
    (r"\bgit\s+push\b.*(--force(?!-with-lease)|\s-f\b).*\b(main|master)\b", "main/master에 강제 push"),
    (r"\bgit\s+push\b.*\b(main|master)\b.*(--force(?!-with-lease)|\s-f\b)", "main/master에 강제 push"),
    (r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(sh|bash|zsh)\b", "인터넷 스크립트를 바로 셸로 실행"),
]

command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
for pattern, reason in BLOCKED:
    if re.search(pattern, command):
        print(f"project-harness 가드가 막음: {reason}. 꼭 필요하면 사용자에게 직접 실행하도록 요청하세요.", file=sys.stderr)
        sys.exit(2)
