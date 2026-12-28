# 웹 관리 화면 사용법

React/PWA 저장소: https://github.com/wasabimilk1020/lin2m-web

기존 실행 방식은 변하지 않는다. `python server.py`는 기존 게임 Socket.IO와 PyQt TCP만 시작한다.
웹앱을 쓰려면 프런트엔드 저장소에서 `npm ci`, `npm run build` 후 서버를 실행한다.

```powershell
python server.py --web --web-dir "C:\Users\eunsu\Documents\node_js\lin2m-web\dist"
```

- 게임: 기존 5000 / GUI: 기존 5001 / 웹: 127.0.0.1:5002 (기본값)
- 웹 접근 키: `Get-Content "$HOME\.lin2m-web.token"` (로컬 파일, 비공개)
- 개발: Vite 서버에서 5002 로컬 프록시 사용
- 배포: 기존 Python 서버가 빌드 결과를 직접 제공한다. 별도 Node 서비스 불필요.
- 외부 접속: 동일한 Tailscale tailnet에서 `tailscale serve --bg 5002` (HTTPS, Funnel 미사용)
- 웹 서버 시작 실패 시 기존 게임 서버와 PyQt 연결은 계속 실행된다.
- 웹과 PyQt가 기존 서버의 상태, 캐릭터 선택, 명령, 기록, 설정을 공유한다. 운영 DB 및 클라이언트 통신 형식 변경 없음.
- 스크린샷과 DB를 공개 파일로 제공하지 않는다. 웹 키로 인증된 요청만 자료 조회 및 명령 실행 가능하다.
- 현재 웹 연결은 Socket.IO HTTP long-polling을 사용한다. 이벤트 전달은 실시간에 가깝고 별도의 웹소켓 업그레이드는 사용하지 않는다.
- 웹 관리용 버튼 설정은 희귀분해 조건이며 일반 좌표/버튼/묶음 편집은 기존 JSON Editor에서 관리한다.
- 기존 Windows 토스트 설정은 공유한다. 모바일 푸시 알림과 에이전트는 별도 작업이다.

검증: `python -m unittest discover -s tests -v` (PyQt5, python-socketio, gevent, schedule 및 polling 통합 테스트용 requests 필요).
