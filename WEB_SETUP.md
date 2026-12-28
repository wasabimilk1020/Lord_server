# 웹 관리 화면 사용법

LORDNINE 전용 웹 UI는 아직 연결하지 않았다. 현재는 `python server.py`와 `python main.py`로 게임 서버와 PyQt를 실행한다. 자세한 내용은 [SERVER_SETUP.md](SERVER_SETUP.md)를 참고한다.

향후 전용 React 빌드를 사용할 경우 `python server.py --web --web-dir <Lord 웹 UI 빌드 dist 경로>`로 실행한다.

- 게임: 5010 / GUI: 5011 / 웹: 127.0.0.1:5012 (기본값)
- 웹 접근 키: `Get-Content "$HOME\.lord-web.token"` (로컬 파일, 비공개)
- 외부 접속은 별도 Tailscale HTTPS 매핑을 설정해야 한다. 기존 Lin2M 매핑은 변경하지 않는다.
- 웹 서버 시작 실패 시 게임 서버와 PyQt 연결은 유지된다.

검증: `python -m unittest discover -s tests -v` (PyQt5, python-socketio, gevent, schedule 및 requests 필요).
