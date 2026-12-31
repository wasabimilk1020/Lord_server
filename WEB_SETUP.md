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

## 검증

```powershell
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

PyQt5는 설치하지 않아도 된다.
