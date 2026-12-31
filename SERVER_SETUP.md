# LORDNINE 서버 연결

기존 Lin2M 서버와 동시에 운영할 수 있도록 포트를 분리한다. 두 서버는 반드시 각자의 저장소 폴더에서 실행한다.

| 용도 | Lin2M | LORDNINE |
| --- | --- | --- |
| 게임 클라이언트 Socket.IO | 5000 | 5010 |
| 웹 관리 | 5002 | 5012 |

## 실행

```powershell
cd C:\Users\eunsu\Documents\python\Lord_server
python -m pip install -r requirements.txt
python server.py --web-dir "C:\Users\eunsu\Documents\node_js\lord_web\dist"
```

기본 게임 서버 바인딩 주소는 0.0.0.0이며 LAN과 Tailscale을 포함한 모든 IPv4 인터페이스에서 접속을 받는다. 특정 인터페이스로 제한하려면 `python server.py --host <서버의 IP>`로 지정한다. 게임 클라이언트가 연결할 IP/포트의 Windows 방화벽 허용 여부를 확인한다.

웹 관리 화면은 기본적으로 127.0.0.1:5012에서 제공한다. PyQt 실행 및 5011 포트는 더 이상 필요하지 않다. 웹 빌드 및 Tailscale 접근 설정은 [WEB_SETUP.md](WEB_SETUP.md)를 참고한다.

클라이언트 저장소 Lordnine_client의 각 PC에서 `config_json/client_config.json`의 `server_url`을 `http://<서버의 LAN 또는 Tailscale IP>:5010`으로 수정한다. 기존 `computer_id`는 PC01~PC03 중 해당 PC의 값을 유지한다.

현재 JSON이 존재하는 PC01~PC03을 사용한다. 추가 PC가 필요하면 shared.py의 PC_COUNT를 늘리고 해당 PC의 JSON을 추가한다.

스케줄 설정 시 및 이후 매일 자정에 라탄 오전 11:50~11:55, 저녁 19:50~19:55의 분을 각각 무작위로 선택한다. 기존 Lin2M 모닝·우편·던전 예약은 등록하지 않는다. PC별 상태 확인은 기존 주기와 아이템분해 순서를 유지한다. 스케줄 및 상태 확인 활성화는 웹 화면에서 수행한다.

Lin2M의 자동 모닝 분리 변환은 제거했다. LORDNINE JSON의 모닝은 기존 클라이언트의 단일 루틴으로 전송한다.
