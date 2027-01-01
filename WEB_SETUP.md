# 웹 관리 화면 사용법

React/PWA 저장소: https://github.com/wasabimilk1020/lord_web

서버는 게임 Socket.IO와 웹 관리 화면을 기본으로 시작한다. PyQt와 GUI TCP 포트(5011)는 제거되었다. 자세한 내용은 [SERVER_SETUP.md](SERVER_SETUP.md)를 참고한다.

프런트엔드 저장소에서 최초 설치 또는 코드 갱신 시 `npm ci`, `npm run build`를 실행한다. 기존 빌드가 있다면 다시 빌드할 필요는 없다.

서버 저장소 폴더에서 실행한다.

```powershell
python -m pip install -r requirements.txt
python server.py --web-dir "C:\Users\eunsu\Documents\node_js\lord_web\dist"
```

- 게임: 0.0.0.0:5010 / 웹: 127.0.0.1:5012 (기본값)
- 기존 `--web` 옵션은 계속 사용할 수 있다. 빌드 경로 생략 시 서버 기준 `web_dist`를 제공한다.
- 웹 접근 키: `Get-Content "$HOME\.lord-web.token"` (로컬 파일, 비공개)
- 외부 접속은 별도 Tailscale HTTPS 매핑을 사용한다. 기존 Lin2M 매핑은 변경하지 않는다. 기존 직접 접속 설정에서 필요한 경우 `--web-host 0.0.0.0` 옵션을 유지한다.
- 웹 서버 시작 실패 시 게임 서버는 계속 실행된다.
- 클라이언트 통신 형식, 운영 DB 및 JSON 설정은 변경되지 않는다.
- 스케줄과 Status Check는 기존과 동일하게 서버 재시작 후 웹 화면에서 활성화한다. 웹 접속 해제만으로는 예약이 중지되지 않는다.
- 웹 JSON Editor에서 버튼·좌표·묶음·분해 조건을 편집한다.
- 기존 Windows 토스트 설정을 유지한다.

## 모바일 푸시 알림

1. 서버 저장소에서 `python -m pip install -r requirements.txt`를 실행한 후 서버를 재시작한다.
2. 웹 UI의 최신 빌드를 제공하고 Tailscale Serve HTTPS 주소로 접속한다. 스마트폰에서 기존 PWA 또는 브라우저의 웹 UI를 새로고침한다.
3. 모바일 화면의 서버 제어 → **모바일 알림** → 일반 또는 무음을 선택한 후 알림 권한을 허용한다. OFF는 이 기기의 구독을 해제한다.
4. 테스트 알림 버튼으로 실제 기기 수신을 확인한다.

- Windows 토스트와 같은 신규 오류 기준(PC/캐릭터에 미해결 오류가 없던 경우)을 사용한다. 기존 오류, 반복 보고, 성공, 초기 접속·재접속에는 푸시가 발생하지 않는다.
- 모바일 모드는 기기별로 서버에 저장되며 서버 재시작 및 웹 앱 종료 후에도 유지된다. 알림을 중지하려면 OFF를 선택한다. 단순 연결 종료는 푸시를 끄지 않는다.
- 일반 모드는 스마트폰 설정을 따르고 무음 모드는 소리/진동 없이 표시하도록 요청한다. 실제 동작은 OS/브라우저 정책에 따른다.
- 서버는 Google 등 브라우저 푸시 서비스로 HTTPS 송신해야 한다. Tailscale Funnel이나 외부 포트 개방은 필요 없다. 전송 시간 제한 및 5분 TTL을 적용하며, 만료된 구독(404/410)을 정리한다. 실패 시 재전송하지 않고 로그를 남긴다.
- `web_push.json`은 서버 폴더에 자동 생성되는 비공개 VAPID 키/구독 파일이다. Git에 올리지 말고 백업한다. 분실 기기의 구독을 일괄 해제하려면 서버를 중지하고 이 파일을 삭제한 다음 재시작하고 사용할 기기에서 다시 등록한다. 기존 웹 접속 키와 운영 DB는 별개다.

## 검증

```powershell
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

PyQt5는 설치하지 않아도 된다.
