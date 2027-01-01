"""기기별 Web Push 설정 및 신규 오류 알림. 게임 통신은 블로킹하지 않는다."""
import base64
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import gevent
from gevent.queue import Full, Queue

MODES = ("normal", "silent")
MAX_DEVICES = 16
TTL = 300

# 인증된 웹 요청이라도 임의의 내부/외부 URL로 POST할 수 없도록 제한한다.
PUSH_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com"}
PUSH_SUFFIXES = (".push.apple.com", ".notify.windows.com")


def validate_endpoint(endpoint):
  if not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 4096 or any(c.isspace() for c in endpoint):
    raise ValueError("잘못된 푸시 구독 주소")
  parts = urlsplit(endpoint)
  host = parts.hostname or ""
  if (parts.scheme != "https" or parts.netloc.lower() != host or parts.fragment or
      not re.fullmatch(r"[a-z0-9.-]+", host) or "\\" in endpoint or
      not parts.path or parts.path == "/" or
      not (host in PUSH_HOSTS or any(host.endswith(suffix) for suffix in PUSH_SUFFIXES))):
    raise ValueError("지원하지 않는 푸시 서비스 주소")
  return endpoint


def decode_key(value, size):
  if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value) or len(value) > 100:
    raise ValueError("잘못된 푸시 구독 키")
  raw = base64.urlsafe_b64decode(value.rstrip("=") + "=" * (-len(value.rstrip("=")) % 4))
  if len(raw) != size:
    raise ValueError("잘못된 푸시 구독 키 크기")
  return raw


def validate_subscription(subscription):
  from cryptography.hazmat.primitives.asymmetric import ec

  if not isinstance(subscription, dict) or not isinstance(subscription.get("keys"), dict):
    raise ValueError("잘못된 푸시 구독")
  endpoint = validate_endpoint(subscription.get("endpoint"))
  keys = subscription["keys"]
  raw = decode_key(keys.get("p256dh"), 65)
  ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
  decode_key(keys.get("auth"), 16)
  return {"endpoint": endpoint, "keys": {k: keys[k] for k in ("p256dh", "auth")}}


def send_push(subscription, private_key, payload):
  import requests
  from py_vapid import Vapid
  from pywebpush import WebPushException, webpush

  class NoRedirectSession(requests.Session):
    def request(self, *args, **kwargs):
      kwargs["allow_redirects"] = False
      return super().request(*args, **kwargs)

  # 키/주소/응답 본문에는 민감한 구독 정보가 포함될 수 있어 로그에 남기지 않는다.
  try:
    validate_endpoint(subscription["endpoint"])
    vapid = Vapid.from_pem(private_key.encode("ascii"))
    # RFC 8292 permits an HTTPS contact URI with a path; py-vapid's
    # strict regex accepts only the origin. The contact is a fixed URL.
    vapid.conf["no-strict"] = True
    with NoRedirectSession() as session:
      response = webpush(
        subscription_info=subscription, data=json.dumps(payload, ensure_ascii=False),
        vapid_private_key=vapid,
        vapid_claims={"sub": "https://github.com/wasabimilk1020/Lord_server"},
        ttl=TTL, timeout=5, requests_session=session
      )
      return response.status_code
  except WebPushException as exc:
    return exc.response.status_code if exc.response is not None else None
  except Exception as exc:
    logging.warning("푸시 전송 실패: %s", type(exc).__name__)
    return None


class PushNotifications:
  def __init__(self, data_dir):
    self.path = Path(data_dir) / "web_push.json"
    self.private_key = None
    self.public_key = None
    self.subscriptions = {}
    self.load_failed = False
    self.queue = Queue(maxsize=128)
    self.worker = None
    self.stopped = False
    try:
      state = json.loads(self.path.read_text(encoding="utf-8"))
      key = state["privateKey"]
      public = self.get_public_key(key)
      entries = state["subscriptions"]
      if not isinstance(entries, dict) or len(entries) > MAX_DEVICES:
        raise ValueError("잘못된 구독 목록")
      for endpoint, entry in entries.items():
        if entry["mode"] not in MODES or validate_subscription(entry["subscription"])["endpoint"] != endpoint:
          raise ValueError("잘못된 구독")
      self.private_key, self.public_key, self.subscriptions = key, public, entries
    except FileNotFoundError:
      pass
    except Exception as exc:
      self.load_failed = True
      logging.error("푸시 설정 로드 실패: %s (기존 파일을 유지합니다.)", type(exc).__name__)

  @staticmethod
  def get_public_key(private_key):
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid

    key = Vapid.from_pem(private_key.encode("ascii"))
    raw = key.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

  def save(self, key, entries):
    temp = self.path.with_suffix(".tmp")
    try:
      with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"privateKey": key, "subscriptions": entries}, f, ensure_ascii=False)
      temp.replace(self.path)
    except OSError:
      logging.error("푸시 설정 저장 실패")
      raise ValueError("푸시 설정을 저장하지 못했습니다. 서버 로그를 확인해 주세요.") from None

  def ensure_key(self):
    if self.load_failed:
      raise ValueError("푸시 설정 파일을 읽지 못했습니다. 서버 로그를 확인해 주세요.")
    if self.private_key is not None:
      return
    try:
      from py_vapid import Vapid
      key = Vapid()
      key.generate_keys()
      pem = key.private_pem().decode("ascii")
      public = self.get_public_key(pem)
    except ImportError:
      raise ValueError("서버의 푸시 패키지를 설치해 주세요.") from None
    self.save(pem, self.subscriptions)
    self.private_key, self.public_key = pem, public

  def status(self, endpoint=None):
    if endpoint is not None:
      validate_endpoint(endpoint)
    self.ensure_key()
    return {"publicKey": self.public_key, "mode": self.subscriptions.get(endpoint, {}).get("mode", "off")}

  def register(self, subscription, mode):
    if mode not in MODES:
      raise ValueError("잘못된 푸시 알림 모드")
    self.ensure_key()
    subscription = validate_subscription(subscription)
    endpoint = subscription["endpoint"]
    if endpoint not in self.subscriptions and len(self.subscriptions) >= MAX_DEVICES:
      raise ValueError("푸시 등록 기기 한도에 도달했습니다.")
    entries = {**self.subscriptions, endpoint: {"subscription": subscription, "mode": mode}}
    self.save(self.private_key, entries)
    self.subscriptions = entries
    return {"mode": mode}

  def remove(self, endpoint):
    validate_endpoint(endpoint)
    if self.load_failed:
      raise ValueError("푸시 설정 파일을 읽지 못했습니다.")
    if endpoint in self.subscriptions:
      entries = {k: v for k, v in self.subscriptions.items() if k != endpoint}
      self.save(self.private_key, entries)
      self.subscriptions = entries
    return {"mode": "off"}

  def notify(self, pc, name, routine, message):
    if self.stopped or not self.subscriptions:
      return
    payload = {"title": f"LORDNINE · {pc} · {str(name)[:70]} 오류",
               "body": f"{str(routine)[:100]} · {str(message)[:350]}"}
    try:
      # 등록 전에 발생했던 기존 오류가 신규 기기로 재전송되지 않도록 대상 확정.
      self.queue.put_nowait((time.monotonic(), tuple(self.subscriptions), payload))
    except Full:
      logging.warning("푸시 대기열 초과: 신규 오류 알림을 전송하지 못했습니다.")
      return
    if self.worker is None or self.worker.dead:
      self.worker = gevent.spawn(self.run)

  def run(self):
    while True:
      started, endpoints, payload = self.queue.get()
      for endpoint in endpoints:
        if time.monotonic() - started >= TTL:
          break
        self.deliver(endpoint, payload)

  def deliver(self, endpoint, payload):
    entry = self.subscriptions.get(endpoint)
    if not entry:
      return False
    data = {**payload, "silent": entry["mode"] == "silent"}
    try:
      status = gevent.get_hub().threadpool.apply(send_push, (entry["subscription"], self.private_key, data))
      if status in (404, 410):
        # 전송 중 재등록한 구독은 삭제하지 않는다.
        if self.subscriptions.get(endpoint) is entry:
          self.remove(endpoint)
        logging.info("만료된 푸시 구독 정리")
      elif status is not None and 200 <= status < 300:
        return True
      else:
        logging.warning("푸시 전송 실패: HTTP %s", status)
    except Exception as exc:
      logging.warning("푸시 알림 처리 실패: %s", type(exc).__name__)
    return False

  def test(self, endpoint):
    validate_endpoint(endpoint)
    if endpoint not in self.subscriptions:
      raise ValueError("이 기기의 푸시 알림을 먼저 설정해 주세요.")
    if not self.deliver(endpoint, {"title": "LORDNINE · 테스트 알림", "body": "푸시 알림 설정을 확인합니다."}):
      raise ValueError("테스트 알림을 보내지 못했습니다. 알림 설정과 서버 로그를 확인해 주세요.")
    return None

  def stop(self):
    self.stopped = True
    if self.worker is not None:
      self.worker.kill(block=False)
      self.worker = None
