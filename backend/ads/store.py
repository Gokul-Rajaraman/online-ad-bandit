"""Redis keys and the atomic scripts that change impression state.

Every change to an impression's click window runs as one Lua script. Redis runs a script to the end
before anything else touches the data, so a click and a window closing at the same moment can't both
win: whichever runs first decides, and the other sees its result.

Who writes what:
  API     impression hashes, the pending/paused sets, per-user dismissed sets, events
  worker  the posterior counts (exp:{e}:arms), arm status, and closing windows
"""

from __future__ import annotations

import time

import redis
from django.conf import settings

ACTIVE = "active_experiment"
EVENTS = "events"
PENDING = "pending"  # impression id -> deadline (epoch seconds)
PAUSED = "paused"  # impression id -> when it was paused
WORKER_LAST_ID = "worker:last_id"
SLOTS_MS = "metrics:slots_ms"  # recent /api/slots durations, newest first
BOTS_RUN = "bots:run"  # hash: experiment, scenario, rate, until (read by bots_runner.service)


def arms_key(exp: int) -> str:
    """Hash of counts per arm: '{arm}:s' clicks, '{arm}:f' no-clicks, '{arm}:d' dismissals,
    '{arm}:n' impressions served and '{arm}:nb' impressions served to bots."""
    return f"exp:{exp}:arms"


def status_key(exp: int) -> str:
    """Hash arm -> 'paused'. Arms missing from it are active."""
    return f"exp:{exp}:status"


def stats_key(exp: int) -> str:
    return f"stats:{exp}"


def imp_key(imp_id: str) -> str:
    return f"imp:{imp_id}"


def dismissed_key(exp: int, user: str) -> str:
    return f"exp:{exp}:user:{user}:dismissed"


def now() -> float:
    """Server time. Tests replace this to move the clock."""
    return time.time()


_client: redis.Redis | None = None
_client_url: str | None = None


def client() -> redis.Redis:
    global _client, _client_url
    if _client is None or _client_url != settings.REDIS_URL:
        _client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        _client_url = settings.REDIS_URL
        _scripts.clear()
    return _client


# --- Lua scripts ---------------------------------------------------------------------------

# KEYS: imp hash, events   ARGV: user, now, impression id
_CLICK = """
local imp = KEYS[1]
if redis.call('EXISTS', imp) == 0 or redis.call('HGET', imp, 'user') ~= ARGV[1] then
  return {'unknown', ''}
end
local arm = redis.call('HGET', imp, 'arm')
if redis.call('HEXISTS', imp, 'clicked_at') == 1 then return {'duplicate', arm} end
local now = tonumber(ARGV[2])
local outcome = 'counted'
if redis.call('HEXISTS', imp, 'closed') == 1 then
  outcome = 'late'
elseif redis.call('HEXISTS', imp, 'paused_remaining') == 0
    and now > tonumber(redis.call('HGET', imp, 'deadline')) then
  outcome = 'late'
end
redis.call('HSET', imp, 'clicked_at', ARGV[2], 'click_outcome', outcome)
local f = redis.call('HMGET', imp, 'experiment', 'served_at')
redis.call('XADD', KEYS[2], '*', 'type', 'click', 'imp', ARGV[3], 'experiment', f[1],
           'arm', arm, 'served_at', f[2], 'at', ARGV[2], 'outcome', outcome)
return {outcome, arm}
"""

# KEYS: imp hash, events, pending, paused   ARGV: user, now, impression id, dismissed ttl
# A dismissed ad leaves the screen at once, so its window closes now (as a no-click).
_DISMISS = """
local imp = KEYS[1]
if redis.call('EXISTS', imp) == 0 or redis.call('HGET', imp, 'user') ~= ARGV[1] then
  return 'unknown'
end
if redis.call('HEXISTS', imp, 'dismissed_at') == 1 then return 'duplicate' end
redis.call('HSET', imp, 'dismissed_at', ARGV[2])
local f = redis.call('HMGET', imp, 'experiment', 'arm')
local dkey = 'exp:' .. f[1] .. ':user:' .. ARGV[1] .. ':dismissed'
redis.call('SADD', dkey, f[2])
redis.call('EXPIRE', dkey, tonumber(ARGV[4]))
if redis.call('HEXISTS', imp, 'closed') == 0 then
  redis.call('HDEL', imp, 'paused_remaining')
  redis.call('ZREM', KEYS[4], ARGV[3])
  redis.call('ZADD', KEYS[3], ARGV[2], ARGV[3])
end
redis.call('XADD', KEYS[2], '*', 'type', 'dismiss', 'imp', ARGV[3], 'experiment', f[1],
           'arm', f[2], 'at', ARGV[2])
return 'counted'
"""

# KEYS: pending, paused   ARGV: user, now, ttl, id1, id2, ...
# Stop the clock on open windows. A window that already has a counted click is left alone.
_PAUSE = """
local n = 0
for i = 4, #ARGV do
  local id = ARGV[i]
  local imp = 'imp:' .. id
  if redis.call('HGET', imp, 'user') == ARGV[1]
      and redis.call('HEXISTS', imp, 'closed') == 0
      and redis.call('HEXISTS', imp, 'paused_remaining') == 0
      and redis.call('HGET', imp, 'click_outcome') ~= 'counted'
      and redis.call('ZSCORE', KEYS[1], id) then
    local remaining = tonumber(redis.call('HGET', imp, 'deadline')) - tonumber(ARGV[2])
    if remaining < 0 then remaining = 0 end
    redis.call('HSET', imp, 'paused_remaining', tostring(remaining))
    redis.call('ZREM', KEYS[1], id)
    redis.call('ZADD', KEYS[2], ARGV[2], id)
    redis.call('EXPIRE', imp, tonumber(ARGV[3]))
    n = n + 1
  end
end
return n
"""

# KEYS: pending, paused   ARGV: user, now, ttl, id1, ...   Restart paused windows with their time left.
_RESUME = """
local n = 0
for i = 4, #ARGV do
  local id = ARGV[i]
  local imp = 'imp:' .. id
  if redis.call('HGET', imp, 'user') == ARGV[1]
      and redis.call('HEXISTS', imp, 'closed') == 0
      and redis.call('HEXISTS', imp, 'paused_remaining') == 1 then
    local deadline = tonumber(ARGV[2]) + tonumber(redis.call('HGET', imp, 'paused_remaining'))
    redis.call('HSET', imp, 'deadline', tostring(deadline))
    redis.call('HDEL', imp, 'paused_remaining')
    redis.call('ZREM', KEYS[2], id)
    redis.call('ZADD', KEYS[1], deadline, id)
    redis.call('EXPIRE', imp, tonumber(ARGV[3]))
    n = n + 1
  end
end
return n
"""

# KEYS: pending, paused   ARGV: user, now, id1, ...   The page is closing: end its windows now.
_LEAVE = """
local n = 0
for i = 3, #ARGV do
  local id = ARGV[i]
  local imp = 'imp:' .. id
  if redis.call('HGET', imp, 'user') == ARGV[1] and redis.call('HEXISTS', imp, 'closed') == 0 then
    redis.call('HDEL', imp, 'paused_remaining')
    redis.call('ZREM', KEYS[2], id)
    redis.call('ZADD', KEYS[1], ARGV[2], id)
    n = n + 1
  end
end
return n
"""

# Run by the worker only.  KEYS: pending, paused, events
# ARGV: impression id, now, mode ('due' or 'stale'), pause limit
# Closes one window: a counted click means reward 1 (already added to the posterior when the
# click event was read); anything else is a no-click, added to the posterior here.
_CLOSE = """
local id = ARGV[1]
local now = tonumber(ARGV[2])
if ARGV[3] == 'due' then
  local s = redis.call('ZSCORE', KEYS[1], id)
  if not s or tonumber(s) > now then return -1 end
else
  local s = redis.call('ZSCORE', KEYS[2], id)
  if not s or tonumber(s) > now - tonumber(ARGV[4]) then return -1 end
end
redis.call('ZREM', KEYS[1], id)
redis.call('ZREM', KEYS[2], id)
local imp = 'imp:' .. id
if redis.call('EXISTS', imp) == 0 or redis.call('HEXISTS', imp, 'closed') == 1 then return -1 end
redis.call('HSET', imp, 'closed', ARGV[2])
local f = redis.call('HMGET', imp, 'experiment', 'arm', 'click_outcome')
local reward = 0
if f[3] == 'counted' then reward = 1 end
local akey = 'exp:' .. f[1] .. ':arms'
if reward == 0 and redis.call('EXISTS', akey) == 1 then
  redis.call('HINCRBY', akey, f[2] .. ':f', 1)
end
redis.call('XADD', KEYS[3], '*', 'type', 'close', 'imp', id, 'experiment', f[1], 'arm', f[2],
           'reward', reward, 'at', ARGV[2])
return reward
"""

_sources = {
    "click": _CLICK,
    "dismiss": _DISMISS,
    "pause": _PAUSE,
    "resume": _RESUME,
    "leave": _LEAVE,
    "close": _CLOSE,
}
_scripts: dict = {}


def script(name: str):
    if name not in _scripts:
        _scripts[name] = client().register_script(_sources[name])
    return _scripts[name]
