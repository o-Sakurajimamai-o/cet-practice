"""Process-local, bounded, per-conversation reuse. Never cache failed validations."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict

from fastapi import HTTPException

_lock = threading.Lock()
_sessions = OrderedDict()
_active = set()
TTL = 1800
MAX_SESSIONS = 32
MAX_TURNS = 8


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).digest()


def usage_counts(usage):
    """None means unreported, including when billed prompt tokens are unknown."""
    if not isinstance(usage, dict):
        return None
    def valid(n):
        return type(n) is int and n >= 0
    details = usage.get("prompt_tokens_details")
    hits = details.get("cached_tokens") if isinstance(details, dict) else None
    if not valid(hits):
        hits = usage.get("prompt_cache_hit_tokens")
    total = usage.get("prompt_tokens")
    misses = usage.get("prompt_cache_miss_tokens")
    if not valid(total) and valid(hits) and valid(misses):
        total = hits + misses
    return (hits, total) if valid(hits) and valid(total) and 0 < total and hits <= total else None


class Turn:
    """Each validated turn extends the exact same message list. New numbers go at the tail."""
    def __init__(self, task, key, kind, *, follow=False, remember=True):
        self.scope = digest([task.thread, task.exam, kind, task.provider.model_dump(), key])
        self.token = digest(task.model_dump())
        self.retryable = not any(w in getattr(task, "goal", "") for w in
                                 ("换一", "再来", "不要重复", "不重复", "另一组", "没练过"))
        self.persist = bool(task.thread)
        self.remember = remember
        self.follow = follow
        self.metrics = dict(local=0, calls=0, cached_tokens=0, prompt_tokens=0, unknown=0)
        self.new = []
        self.pending = {}
        self.ids = set()
        self.turns = []
        self.cache = {}

    def __enter__(self):
        now = time.monotonic()
        with _lock:
            for k in list(_sessions):
                if now - _sessions[k][0] > TTL:
                    _sessions.pop(k)
            state = _sessions.get(self.scope) if self.persist else None
            if self.follow and (not state or not state[1]):
                raise HTTPException(409, "会话已过期或配置已改变，请先重新生成一轮。")
            if self.persist and self.scope in _active:
                raise HTTPException(409, "上一轮仍在生成，请稍后重试。")
            if self.persist:
                _active.add(self.scope)
        if state:
            _, turns, cache = state
            self.turns = list(turns)
            self.cache = dict(cache)
            # Retry an identical request from its pre-turn state. Tools still read current SQLite rows.
            if self.retryable and self.turns and self.turns[-1][0] == self.token:
                self.turns.pop()
            if len(self.turns) >= MAX_TURNS:
                self.turns = self.turns[-MAX_TURNS//2:]
        return self

    def seen(self):
        return {uid for _, _, ids in self.turns for uid in ids}

    def messages(self, system, data):
        return [{"role":"system","content":system},
                *(msg for _, history, _ in self.turns for msg in history), *self.new,
                {"role":"user","content":json.dumps(data,ensure_ascii=False,sort_keys=True)}]

    def record(self, messages, text, usage, *, reused):
        self.new.extend([messages[-1], {"role":"assistant","content":text}])
        if reused:
            self.metrics["local"] += 1
            return
        self.metrics["calls"] += 1
        counts = usage_counts(usage)
        if counts is None:
            self.metrics["unknown"] += 1
        else:
            self.metrics["cached_tokens"] += counts[0]
            self.metrics["prompt_tokens"] += counts[1]
        self.pending[digest(messages)] = (time.monotonic(), text)

    def lookup(self, messages):
        item = self.cache.get(digest(messages))
        if item and time.monotonic() - item[0] < 600:
            return item[1]
        return None

    def __exit__(self, error, *_):
        if not self.persist:
            return
        with _lock:
            _active.discard(self.scope)
            if error is not None:
                return
            if self.remember:
                self.turns.append((self.token, self.new, self.ids))
            self.cache.update(self.pending)
            _sessions[self.scope] = (time.monotonic(), self.turns, dict(list(self.cache.items())[-16:]))
            _sessions.move_to_end(self.scope)
            while len(_sessions) > MAX_SESSIONS:
                _sessions.popitem(last=False)


def forget(thread, provider, key, exam, kind):
    scope = digest([thread, exam, kind, provider.model_dump(), key])
    with _lock:
        if scope in _active:
            raise HTTPException(409, "请等待当前请求完成后再清除。")
        _sessions.pop(scope, None)
