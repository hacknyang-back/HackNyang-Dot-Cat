# dot-cat 0.4.0 확인 기록 · 2027-01-01

[정식 릴리스와 Windows ZIP](https://github.com/hacknyang-back/HackNyang-Dot-Cat/releases/tag/v0.4.0) · [자세한 시험 기록](VALIDATION.md) · [교체 방법](README.md)

## 이번 판에서 확인한 것

- Windows 감지 수정 bd10fc9와 dev/v0.4.0의 개발 이력을 이어 왔습니다. 0.3.0의 설정 폴더와 이름·털색·옷 형식을 그대로 씁니다. 원래 CLI에서 예약을 확인하고 쓰던 글을 복사한 뒤 도트냥만 닫으세요. 새 폴더에 압축을 풀고 켜세요.
- 이 PC의 Windows 회귀시험은 132건이 통과했습니다. 실제 Codex 0.180.0 서버와 모의 응답으로 같은 폴더의 두 대화, 대기 등록과 취소, 감시기 재생성, SSH 중계 단절과 재접속을 확인했습니다. 외부에서 큐를 비운 뒤에도 작업 중에는 잠금이 유지됐고, 대화가 쉰 뒤 대조하여 풀었을 때 추가 요청이 없었습니다.
- Claude Code 2.1.358에서는 임시 홈의 빈 목록을 확인했습니다. 입력과 승인 차단은 실제 Windows 콘솔에 띄운 가짜 Claude로 시험했습니다. [자동 검사](https://github.com/hacknyang-back/HackNyang-Dot-Cat/actions/workflows/build.yml)는 Windows 빌드·자체 점검·EXE 콘솔 입력과 Ubuntu의 sshd·tmux 동작을 검사합니다.
- 공개 ZIP의 SHA-256과 태그 빌드 로그, 제품 버전, 공식 0.3.0에서 시험 설정을 유지한 채 교체·재시작·종료한 결과는 [릴리스 본문](https://github.com/hacknyang-back/HackNyang-Dot-Cat/releases/tag/v0.4.0)에서 확인하세요.

## 사용할 때 주의할 점

- [대조 후 해제]는 원래 CLI에서 확인한 사람이 잠금만 정리하는 기능입니다. 오래전 실행 여부를 증명하지 못합니다. 연결이 끊겼거나 큐를 끝까지 읽지 못하면 풀지 않습니다. 승인과 질문은 원래 CLI에서 처리하세요.
- 작업 DB는 이 PC에만 남습니다. 직접 저장한 초안과 메모는 평문입니다. 설정 폴더를 다른 사람에게 넘기지 마세요.
- 실제 계정 두 종류와 VMware를 동시에 사용한 장기 시험, 실제 IME 조합 중 승인 전환, VM 재부팅·절전, 물리 모니터 사이의 배율 변경, Windows 10과 별도 PC, 실제 사용자 설정으로 교체·복귀는 이번에 실시하지 않았습니다. 제품별 자동 동기화와 원격 자원 심층 분석은 제공하지 않습니다.

---

이전 판의 기록입니다.

# dot-cat 0.3.0 확인 기록 · 2026-12-31

## 학원에서 직접 확인한 것

- Windows에서 Linux 노드의 Claude와 이 PC의 Codex가 한 창에 함께 보였습니다.
- 고양이를 눌러 마지막 답을 확인했습니다.
- 전에 쓰던 설정이 이어졌습니다.

## 시험용 환경에서 확인하는 것

실제 대화와 설정을 건드리지 않도록 임시 폴더를 사용합니다.
같은 폴더의 사용자 대화 두 개, 승인 확인용 보조 대화 숨기기, 첫 글 전의 안내와 실제 오류 구분,
다른 대화로의 전송 차단을 자동 시험에 넣었습니다.
[개발판의 시험과 측정 방법](VALIDATION.md)과 [정식판의 자동 빌드 기록](https://github.com/hacknyang-back/HackNyang-Dot-Cat/actions/workflows/build.yml)을 구분해 보세요.

## NOT RUN

위 세 가지 외의 실사용 조합은 아직 확인하지 않았습니다. 특히 다음 항목이 남아 있습니다.

- 실제 계정으로 두 AI에 글 보내기와 작업 중 예약, 전송 순간 연결 끊기, 실제 승인창과 한글 입력기
- 실제 노드에서 두 AI 동시 실행, 여러 Ubuntu 버전과 서로 다른 노드 다섯 대
- Windows 10, Python이 없는 별도 PC, 모니터 간 이동, 절전과 VM 재시작, 한 시간 이상 사용
- [로드맵의 미확인 항목](ROADMAP.md)

## 설치와 업데이트

[정식 배포 파일](https://github.com/hacknyang-back/HackNyang-Dot-Cat/releases/tag/v0.3.0)의 ZIP과 SHA-256 파일을 받아
[설치 안내](README.md)에 따라 확인하세요. 새 폴더에 압축을 풀고 `dot-cat.exe` 옆에 `_internal`을 그대로 두세요.
이전 창이 켜져 있으면 그 창이 앞으로 옵니다. 하던 일을 마치고 기존 창을 닫은 뒤 새 파일을 실행하면 제목이 `dot-cat 0.3.0`입니다.
