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
