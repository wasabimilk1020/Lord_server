import json
import logging
from pathlib import Path


GUI_HOST = "127.0.0.1"
GAME_PORT = 5010
GUI_PORT = 5011
WEB_PORT = 5012
PC_COUNT = 3
STATUS_MINUTES = 30
MAX_STATUS_MINUTES = 1440

# 표시 이름, 실행 시각(시). 분은 스케줄 설정 시 결정한다.
ROUTINES = (
  (("오전 라탄", "11"), ("저녁 라탄", "19")),
)
ROUTINE_MINUTE_RANGE = (50, 55)

# LORDNINE에는 던전 선택형 예약 슬롯이 없다.
DUNGEON_DEFAULTS = {}
DUNGEON_SLOTS = {command: group for group, command in DUNGEON_DEFAULTS.items()}


def dungeon_options(buttons_by_pc):
  options = {group: {} for group in DUNGEON_DEFAULTS}
  if not buttons_by_pc:
    return options
  first = next(iter(buttons_by_pc.values()))
  for name, config in first.items():
    group = config.get("subgroup")
    if group not in options:
      continue
    if all(buttons.get(name, {}).get("subgroup") == group for buttons in buttons_by_pc.values()):
      options[group][name] = config.get("display_name") or name
  return options


def load_dungeon_schedule(path):
  selected = DUNGEON_DEFAULTS.copy()
  try:
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(saved, dict):
      raise ValueError("잘못된 던전 예약 설정")
  except FileNotFoundError:
    return selected
  except (OSError, ValueError):
    logging.exception("던전 예약 설정 로드 실패. 기본값을 사용합니다.")
    return selected
  for group in selected:
    command = saved.get(group)
    if isinstance(command, str) and command:
      selected[group] = command
  return selected


def save_dungeon_schedule(path, selected):
  temp = path.with_suffix(".tmp")
  temp.write_text(json.dumps(selected, ensure_ascii=False, indent=2), encoding="utf-8")
  temp.replace(path)


def token_file(port):
  return Path.home() / f".lord-gui-{port}.token"


def encode(event, *args):
  return (json.dumps([event, args], ensure_ascii=False) + "\n").encode("utf-8")
