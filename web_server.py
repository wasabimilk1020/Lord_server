"""웹 관리 인터페이스. 게임 Socket.IO와 별도의 관리 포트."""
import base64
import copy
import datetime
import hashlib
import json
import logging
import mimetypes
import secrets
import socket
import tempfile
from pathlib import Path

import gevent
from gevent import pywsgi
from socketio import Server, WSGIApp

import utils
from shared import ROUTINES, STATUS_MINUTES, MAX_STATUS_MINUTES, WEB_PORT
from storage import RESULT_LABELS, FAILURE_RESULTS, STATUS_BUTTON, EXCLUDED_BUTTONS, retention_start

WEB_HOST = "127.0.0.1"
MAX_IMAGE = 4 * 1024 * 1024
ERROR_EVENTS = frozenset(("request_failed", "save_failed", "delete_failed", "history_error", "diamond_error"))


def access_key(path):
  try:
    key = path.read_text(encoding="ascii").strip()
  except FileNotFoundError:
    key = secrets.token_urlsafe(32)
    with path.open("x", encoding="ascii") as f:
      f.write(key + "\n")
    try:
      path.chmod(0o600)
    except OSError:
      logging.warning("웹 접근 키 파일 권한을 확인해 주세요.")
  if len(key) < 32:
    raise ValueError("웹 접근 키 파일이 잘못되었습니다.")
  return key


class StaticFrontend:
  """빌드 디렉터리만 제공. DB, JSON, 토큰, 스크린샷 경로는 공개하지 않는다."""
  def __init__(self, dist):
    self.dist = Path(dist).resolve()

  def __call__(self, environ, start_response):
    method = environ.get("REQUEST_METHOD")
    raw = environ.get("PATH_INFO", "/")
    relative = Path("index.html" if raw == "/" else raw.lstrip("/"))
    path = (self.dist / relative).resolve()
    allowed = relative.as_posix() in {
      "index.html", "manifest.webmanifest", "sw.js", "offline.html", "offline.css",
      "icon-192.png", "icon-512.png"
    } or (len(relative.parts) >= 2 and relative.parts[0] == "assets"
          and relative.suffix in (".js", ".css", ".png", ".webp", ".svg", ".woff2"))
    status = "200 OK"
    if method not in ("GET", "HEAD"):
      status, body, mime = "405 Method Not Allowed", b"Method not allowed", "text/plain"
    elif not allowed or not path.is_relative_to(self.dist) or any(p.startswith(".") for p in relative.parts) or path != self.dist / relative:
      status, body, mime = "404 Not Found", b"Not found", "text/plain"
    elif not path.is_file():
      if raw == "/" and not (self.dist / "index.html").exists():
        status, body, mime = "503 Service Unavailable", b"Build the LORDNINE web UI and pass --web-dir <dist>.", "text/plain"
      else:
        status, body, mime = "404 Not Found", b"Not found", "text/plain"
    else:
      try:
        body = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".webmanifest":
          mime = "application/manifest+json"
        elif path.suffix == ".js":
          mime = "text/javascript"
      except OSError:
        status, body, mime = "404 Not Found", b"Not found", "text/plain"
    start_response(status, [
      ("Content-Type", mime), ("Content-Length", str(len(body))),
      ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
      ("Referrer-Policy", "no-referrer"),
      ("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
    ])
    return [b"" if method == "HEAD" else body]


class WebController:
  def __init__(self, server, button_dir="json_files/PC_buttons", image_dir="image_files"):
    self.server = server
    self.button_dir = Path(button_dir)
    self.image_dir = Path(image_dir).resolve()
    self.logs = {}
    self.images = {}
    self.history_rev = 0
    self.diamond_rev = 0
    self.image_rev = 0
    self.pending = set()
    self.server_errors = []

  def observe(self, event, *args):
    if event == "log":
      message, name, stamp, _, pc = args
      if name in self.server.characters_by_pc.get(pc, {}):
        self.logs.setdefault(pc, {})[name] = {"message": str(message), "time": stamp}
    elif event in ("set_account", "display_reset"):
      pc = args[0]
      self.logs.pop(pc, None)
    elif event == "client_status" and args[0] == "OFF":
      self.logs.pop(args[1], None)
    elif event == "captured_image":
      name, stamp, path, pc = args
      safe = Path(path).resolve()
      if safe.parent == self.image_dir and safe.suffix.lower() == ".png":
        self.images[pc, str(name)] = (safe, str(stamp))
        self.image_rev += 1
    elif event in ("history_changed", "history_deleted"):
      self.history_rev += 1
    elif event == "diamond_changed":
      self.diamond_rev += 1
    # 조회 응답은 웹 클라이언트에 브로드캐스트하지 않는다.
    return event in ("log", "set_account", "client_status", "command_sent", "task_finished",
                     "errors", "alerts", "schedule_times", "dungeon_schedule", "status_interval",
                     "status_schedule", "selection_changed", "rare_conditions", "history_changed",
                     "history_deleted", "diamond_changed", "captured_image", "display_reset", "buttons_changed")

  def snapshot(self):
    server = self.server
    raw = server.snapshot()
    pcs = []
    for pc in sorted(server.buttons_by_pc):
      groups = []
      for group, items in server.groups_by_pc.get(pc, {}).items():
        if group == utils.BUNDLE_GROUP:
          buttons = [{"name": name, "label": name, "members": config["commands"]}
                     for name, config in items.items()]
        elif group in utils.COMMAND_GROUPS:
          buttons = [{"name": name, "label": config.get("display_name") or name,
                      "subgroup": config.get("subgroup", "")} for name, config in items.items()]
        else:
          continue
        groups.append({"name": group, "buttons": buttons})
      accounts = raw["accounts"].get(pc, {})
      pcs.append({
        "id": pc, "online": pc in raw["online"],
        "characters": list(accounts), "accountKnown": pc in raw["accounts"], "selected": list(raw["selected"].get(pc, ())),
        "running": raw["running"].get(pc, []), "logs": self.logs.get(pc, {}),
        "groups": groups, "rareMask": raw["rare_masks"].get(pc),
        "interval": raw["intervals"].get(pc, STATUS_MINUTES),
        "status": raw["status"].get(pc),
      })
    return {"pcs": pcs, "errors": raw["errors"], "alerts": raw["alerts"],
            "times": raw["times"], "routines": ROUTINES, "dungeons": raw["dungeon_schedule"],
            "today": datetime.date.today().isoformat(),
            "historyRev": self.history_rev, "diamondRev": self.diamond_rev,
            "imageRev": self.image_rev, "resultLabels": RESULT_LABELS,
            "failureResults": sorted(FAILURE_RESULTS), "excludedButtons": sorted(EXCLUDED_BUTTONS),
            "serverErrors": self.server_errors.copy()}

  def pc(self, value):
    if not isinstance(value, str) or value not in self.server.buttons_by_pc:
      raise ValueError("등록되지 않은 PC")
    return value

  @staticmethod
  def boolean(value):
    if type(value) is not bool:
      raise ValueError("잘못된 ON/OFF 값")
    return value

  def targets(self, data):
    pc = self.pc(data.get("pc"))
    return list(self.server.buttons_by_pc) if self.boolean(data.get("all", False)) else [pc]

  def run(self, data):
    server = self.server
    name = data.get("name")
    if not isinstance(name, str) or not name or len(name) > 100:
      raise ValueError("잘못된 명령")
    if not any(name in server.buttons_by_pc[pc] or name in server.bundles_by_pc[pc]
               for pc in self.targets(data)) and name != "status_check_button":
      raise ValueError("등록되지 않은 명령")
    if name in ("재시작", "로그삭제") and data.get("confirmed") is not True:
      raise ValueError("실행 확인이 필요합니다.")
    results = {}
    for pc in self.targets(data):
      if not (name in server.buttons_by_pc[pc] or name in server.bundles_by_pc[pc] or name == "status_check_button"):
        results[pc] = "미등록"
        continue
      if pc not in server.pcList:
        results[pc] = "미접속"
        continue
      members = server.bundles_by_pc[pc].get(name, (name,))
      conflicts = set(members)
      for member in members:
        if member.endswith("ON"):
          conflicts.add(member[:-2] + "OFF")
        elif member.endswith("OFF"):
          conflicts.add(member[:-3] + "ON")
      if pc in self.pending or conflicts.intersection(server.running[pc]):
        results[pc] = "실행 중"
        continue
      if name not in utils.NON_QUEUE_COMMANDS and name != "status_check_button" and not server.selected_by_pc.get(pc):
        results[pc] = "캐릭터 미선택"
        continue
      self.pending.add(pc)
      try:
        ok = server.send_command(pc, name, "all_pcs" if data.get("all") else "web")
        results[pc] = "전송 완료" if ok else "전송 실패"
      finally:
        self.pending.discard(pc)
    return results

  def save_rare(self, pc, mask):
    server = self.server
    path = self.button_dir / f"{pc}_btn.json"
    saved = utils.load_button_json(path)
    group = next((g for g in utils.COMMAND_GROUPS if utils.RARE_ON in saved.get(g, {})), None)
    current = server.groups_by_pc[pc]
    if group is None or utils.RARE_ON not in current.get(group, {}):
      raise ValueError("희귀분해ON 버튼을 찾을 수 없습니다.")
    saved[group][utils.RARE_ON]["charging"] = mask
    temp = path.with_suffix(".web.tmp")
    try:
      utils.write_json(temp, saved)
      temp.replace(path)
    finally:
      temp.unlink(missing_ok=True)
    current[group][utils.RARE_ON]["charging"] = mask
    server.set_buttons(pc, current)
    server.notify("rare_conditions", pc, mask)

  @staticmethod
  def button_version(groups):
    # 명령의 순서도 변경 감지 대상이다. 설정 키의 순서만 무시한다.
    ordered = [(group, list(items.items())) for group, items in groups.items()]
    return hashlib.sha256(json.dumps(ordered, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

  def button_config(self, pc):
    groups = self.server.groups_by_pc[pc]
    return {
      "groups": [{"name": group, "rows": [{"name": name, "config": copy.deepcopy(config)}
                 for name, config in items.items()]} for group, items in groups.items()],
      "versions": {owner: self.button_version(data)
                   for owner, data in self.server.groups_by_pc.items()},
    }

  @staticmethod
  def validate_button_config(groups):
    if not isinstance(groups, list):
      raise ValueError("잘못된 버튼 설정")
    data = {}
    seen = set()
    valid_groups = (*utils.COMMAND_GROUPS, utils.BUNDLE_GROUP)
    for group in groups:
      if not isinstance(group, dict) or group.get("name") not in valid_groups:
        raise ValueError("잘못된 버튼 그룹")
      name, rows = group["name"], group.get("rows")
      if name in data or not isinstance(rows, list):
        raise ValueError("중복되거나 잘못된 버튼 그룹")
      data[name] = {}
      for row in rows:
        if not isinstance(row, dict):
          raise ValueError("잘못된 버튼 행")
        button, config = row.get("name"), row.get("config")
        if not isinstance(button, str) or not button.strip() or len(button) > 100:
          raise ValueError(f"{name}: 버튼 이름을 확인해 주세요.")
        if button in seen or button == "status_check_button":
          raise ValueError(f"중복 또는 예약된 버튼 이름: {button}")
        seen.add(button)
        if not isinstance(config, dict):
          raise ValueError(f"{button}: 잘못된 버튼 설정")
        if name == utils.BUNDLE_GROUP:
          data[name][button] = {"commands": config.get("commands")}
          continue
        values = {}
        for key in ("x", "y", "xRange", "yRange", "charging"):
          value = config.get(key, 0)
          if type(value) is not int:
            raise ValueError(f"{button}: {key} 값은 정수여야 합니다.")
          values[key] = value
        if button == utils.RARE_ON:
          utils.rare_condition_mask(values["charging"])
        elif button == utils.RARE_OFF:
          values["charging"] = 0
        for key in ("subgroup", "display_name"):
          value = config.get(key, "")
          if not isinstance(value, str):
            raise ValueError(f"{button}: 잘못된 {key} 값")
          if value.strip():
            values[key] = value.strip()
        data[name][button] = values
    return utils.normalize_button_data(data)

  def save_button_config(self, payload):
    targets = self.targets(payload)
    if payload.get("all") and payload.get("confirmed") is not True:
      raise ValueError("전체 PC 덮어쓰기 확인이 필요합니다.")
    versions = payload.get("versions")
    if not isinstance(versions, dict):
      raise ValueError("저장 전 버튼 설정을 다시 불러와 주세요.")
    groups = self.validate_button_config(payload.get("groups"))
    # 전체 저장의 유효성 및 편집 충돌을 모든 대상에서 먼저 확인한다.
    for pc in targets:
      current = self.server.groups_by_pc[pc]
      path = self.button_dir / f"{pc}_btn.json"
      try:
        saved = utils.load_button_json(path)
      except (OSError, ValueError):
        raise ValueError(f"{pc}: 기존 JSON을 읽을 수 없습니다.") from None
      version = self.button_version(current)
      if self.button_version(saved) != version:
        raise ValueError(f"{pc}: JSON 파일이 외부에서 변경되었습니다. 서버 재시작 후 다시 불러와 주세요.")
      if versions.get(pc) != version:
        raise ValueError(f"{pc}: 다른 곳에서 버튼 설정이 변경되었습니다. 다시 불러와 주세요.")
      if pc in self.pending:
        raise ValueError(f"{pc}: 명령 전송 중입니다. 잠시 후 저장해 주세요.")

    results = {}
    for pc in targets:
      path = self.button_dir / f"{pc}_btn.json"
      temp = None
      try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as f:
          temp = Path(f.name)
        utils.write_json(temp, groups)
        temp.replace(path)
      except OSError:
        logging.exception("버튼 설정 저장 실패: %s", pc)
        results[pc] = "저장 실패"
        continue
      finally:
        if temp is not None:
          temp.unlink(missing_ok=True)
      self.server.set_buttons(pc, groups)
      self.server.notify("buttons_changed", pc, groups)
      results[pc] = "저장 완료"
    return results

  def image_names(self, pc):
    names = set(self.server.characters_by_pc.get(pc, {}))
    names.update(r[1] for r in self.server.diamonds.records() if r[0] == pc)
    names.update(name for owner, name in self.images if owner == pc)
    output = {}
    for name in sorted(names):
      record = self.images.get((pc, name))
      if record is None:
        # 등록 캐릭터명에 대해서만 기존 파일을 조회한다.
        if Path(name).name != name or "/" in name or "\\" in name or ":" in name:
          continue
        path = (self.image_dir / (name + ".png")).resolve()
        if path.parent != self.image_dir or not path.is_file():
          continue
        record = (path, datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(" ", "seconds"))
      output[name] = record
    return output

  def dispatch(self, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
      raise ValueError("잘못된 웹 요청")
    action = payload["action"]
    s = self.server
    if action == "snapshot":
      return self.snapshot()
    if action == "button_config":
      return self.button_config(self.pc(payload.get("pc")))
    if action == "save_button_config":
      return self.save_button_config(payload)
    if action == "run":
      return self.run(payload)
    if action == "select":
      pc = self.pc(payload.get("pc"))
      names = payload.get("names")
      characters = s.characters_by_pc.get(pc)
      if characters is None or not isinstance(names, list) or any(
          not isinstance(n, str) or n not in characters for n in names):
        raise ValueError("현재 접속한 캐릭터만 선택 가능합니다.")
      s.set_selection(pc, list(dict.fromkeys(names)))
      return None
    if action == "account":
      return {pc: s.request_account(pc) for pc in self.targets(payload)}
    if action == "status":
      enabled = self.boolean(payload.get("enabled"))
      for pc in self.targets(payload):
        s.set_status(pc, enabled)
      return None
    if action == "interval":
      minutes = payload.get("minutes")
      if type(minutes) is not int or not 1 <= minutes <= MAX_STATUS_MINUTES:
        raise ValueError("주기는 1~1440분이어야 합니다.")
      for pc in self.targets(payload):
        s.set_status_interval(pc, minutes)
        if s.scheduler.intervals.get(pc, STATUS_MINUTES) != minutes:
          raise ValueError(f"{pc}: 주기 저장 실패")
      return None
    if action == "alerts":
      s.set_alerts(self.boolean(payload.get("enabled")))
      return None
    if action == "push_status":
      return s.push.status(payload.get("endpoint"))
    if action == "push_register":
      return s.push.register(payload.get("subscription"), payload.get("mode"))
    if action == "push_remove":
      return s.push.remove(payload.get("endpoint"))
    if action == "push_test":
      return s.push.test(payload.get("endpoint"))
    if action == "schedule":
      s.set_time()
      return None
    if action == "dungeon":
      group, command = payload.get("group"), payload.get("name")
      options = s.dungeon_schedule_state()["options"]
      if not isinstance(group, str) or not isinstance(command, str) or command not in options.get(group, {}):
        raise ValueError("등록되지 않은 예약 던전")
      s.set_dungeon_schedule(group, command)
      if s.dungeon_schedule.get(group) != command:
        raise ValueError("던전 예약 저장 실패")
      return None
    if action in ("history", "report"):
      day = datetime.date.fromisoformat(payload.get("day", ""))
      today = datetime.date.today()
      if not retention_start(today) <= day <= today:
        raise ValueError("최근 30일만 조회할 수 있습니다.")
      records = s.history.records(day)
      if action == "report":
        # 표는 전체 일자의 최신 결과를 집계한다. 상세 이력의 전송 제한과 무관하다.
        latest = {}
        for row in records:
          if row[3] != STATUS_BUTTON:
            latest.setdefault(tuple(row[1:4]), row)
        return {"records": list(latest.values())}
      pc = self.pc(payload["pc"]) if "pc" in payload else None
      name, routine = payload.get("name"), payload.get("routine")
      if any(value is not None and not isinstance(value, str) for value in (name, routine)):
        raise ValueError("잘못된 이력 필터")
      scope = [r for r in records if pc is None or r[1] == pc]
      names = list(dict.fromkeys(r[2] for r in scope))
      routines = list(dict.fromkeys(r[3] for r in scope))
      records = [r for r in scope if (not name or r[2] == name) and (not routine or r[3] == routine)]
      return {"records": records[:10000], "truncated": len(records) > 10000,
              "names": names, "routines": routines}
    if action == "resolve":
      pc = self.pc(payload.get("pc"))
      failure_id, stamp = payload.get("id"), payload.get("stamp")
      manual = self.boolean(payload.get("manual"))
      if type(failure_id) is not int or not isinstance(stamp, str):
        raise ValueError("잘못된 이력")
      if not s.history.resolve(pc, failure_id, stamp, manual):
        raise ValueError("이미 처리되었거나 변경된 오류입니다.")
      s.publish_errors()
      s.notify("history_changed")
      return None
    if action == "reset":
      pc = self.pc(payload.get("pc"))
      s.reset_errors(pc)
      s.set_selection(pc, list(s.characters_by_pc.get(pc, {})))
      return None
    if action == "delete_history":
      if payload.get("confirmed") is not True:
        raise ValueError("삭제 확인이 필요합니다.")
      s.history.delete_all()
      s.publish_errors()
      s.notify("history_deleted")
      return None
    if action == "diamonds":
      return s.diamonds.records()
    if action == "game_server":
      pc = self.pc(payload.get("pc"))
      name, value = payload.get("name"), payload.get("value")
      if not isinstance(name, str) or not isinstance(value, str) or len(value) > 80:
        raise ValueError("잘못된 게임 서버 설정")
      if not any(r[0] == pc and r[1] == name for r in s.diamonds.records()):
        raise ValueError("등록되지 않은 캐릭터")
      s.diamonds.set_game_server(pc, name, value.strip())
      s.notify("diamond_changed")
      return None
    if action == "rare":
      mask = utils.rare_condition_mask(payload.get("mask"))
      results = {}
      for pc in self.targets(payload):
        try:
          self.save_rare(pc, mask)
          results[pc] = "저장 완료"
        except (OSError, ValueError) as exc:
          logging.warning("희귀분해 조건 저장 실패: %s %s", pc, exc)
          results[pc] = "저장 실패"
      return results
    if action == "images":
      return [{"name": name, "time": record[1]} for name, record in self.image_names(self.pc(payload.get("pc"))).items()]
    if action == "image":
      pc = self.pc(payload.get("pc"))
      name = payload.get("name")
      if not isinstance(name, str) or name not in self.image_names(pc):
        raise ValueError("저장된 이미지가 없습니다.")
      path, stamp = self.image_names(pc)[name]
      if path.resolve().parent != self.image_dir or path.stat().st_size > MAX_IMAGE:
        raise ValueError("이미지 크기 또는 경로 오류")
      with path.open("rb") as f:
        binary = f.read(MAX_IMAGE + 1)
      if len(binary) > MAX_IMAGE or not binary.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("PNG 이미지가 아닙니다.")
      return {"data": "data:image/png;base64," + base64.b64encode(binary).decode("ascii"), "time": stamp}
    raise ValueError("지원하지 않는 웹 요청")


class WebServer:
  def __init__(self, server, port=WEB_PORT, dist=None, token_path=None, host=WEB_HOST):
    self.server = server
    self.port = port
    self.host = host
    self.token_path = Path(token_path) if token_path else Path.home() / ".lord-web.token"
    self.key = access_key(self.token_path)
    self.controller = WebController(server)
    self.sio = Server(async_mode="gevent", ping_interval=15, ping_timeout=20,
                      allow_upgrades=False, max_http_buffer_size=100 * 1024)
    self.frontend = StaticFrontend(dist or Path(__file__).resolve().parent / "web_dist")
    self.listener = None
    self.clients = set()
    self.flush_job = None
    self.sio.on("connect", self.connect)
    self.sio.on("disconnect", self.disconnect)
    self.sio.on("request", self.request)

  def connect(self, sid, environ, auth):
    supplied = auth.get("token") if isinstance(auth, dict) else None
    if not isinstance(supplied, str) or len(supplied) > 128 or not secrets.compare_digest(supplied.encode(), self.key.encode()):
      return False
    if len(self.clients) >= 16:
      return False
    self.clients.add(sid)
    return True

  def disconnect(self, sid, reason=None):
    self.clients.discard(sid)

  def request(self, sid, payload):
    if sid not in self.clients:
      return {"ok": False, "error": "인증이 필요합니다."}
    try:
      result = self.controller.dispatch(payload)
      # 상태 변동 여부를 기존 notify로 전달하고, 오류 없는 응답만 전송한다.
      if payload.get("action") not in ("snapshot", "history", "report", "diamonds", "images", "image", "button_config",
                                       "push_status", "push_register", "push_remove", "push_test"):
        self.queue_state()
      return {"ok": True, "data": result}
    except (ValueError, TypeError) as exc:
      return {"ok": False, "error": str(exc)}
    except Exception:
      logging.exception("웹 요청 처리 실패")
      return {"ok": False, "error": "요청 처리 실패. server.log를 확인해 주세요."}

  def observe(self, event, *args):
    if event in ERROR_EVENTS:
      # DB 조회가 실패해 상태 스냅샷을 만들 수 없어도 오류 자체는 독립적으로 전송한다.
      error = {"id": secrets.token_hex(8), "event": event, "message": str(args[0]),
               "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
      self.controller.server_errors = (self.controller.server_errors + [error])[-10:]
      for sid in tuple(self.clients):
        self.sio.emit("server_error", error, to=sid)
      return
    if self.controller.observe(event, *args):
      self.queue_state()

  def queue_state(self):
    if self.clients and self.flush_job is None:
      self.flush_job = gevent.spawn_later(0.08, self.flush)

  def flush(self):
    self.flush_job = None
    try:
      state = self.controller.snapshot()
      for sid in tuple(self.clients):
        self.sio.emit("state", state, to=sid)
    except Exception:
      logging.exception("웹 상태 갱신 실패")

  def start(self):
    sock = socket.create_server((self.host, self.port))
    try:
      sock.setblocking(False)
      self.listener = pywsgi.WSGIServer(sock, WSGIApp(self.sio, self.frontend), log=None)
      self.listener.start()
      self.server.web_observer = self.observe
    except Exception:
      sock.close()
      raise

  def stop(self):
    self.server.web_observer = None
    if self.flush_job is not None:
      self.flush_job.kill(block=False)
      self.flush_job = None
    for sid in tuple(self.clients):
      self.sio.disconnect(sid)
    if hasattr(self.sio, "shutdown"):
      self.sio.shutdown()
    if self.listener is not None:
      self.listener.stop()
