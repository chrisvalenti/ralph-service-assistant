from __future__ import annotations

import copy
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConversationMemory:
    ttl_seconds: int = 1800
    max_messages: int = 6
    _messages: dict[str, deque[tuple[float, str]]] = field(default_factory=dict)
    _device_choices: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)

    def add_and_get_context(self, key: str, text: str) -> str:
        now = time.time()
        bucket = self._messages.setdefault(key, deque(maxlen=self.max_messages))
        self._prune(bucket, now)
        if text and (not bucket or bucket[-1][1] != text):
            bucket.append((now, text))
        return "\n".join(message for _, message in bucket)

    def clear(self, key: str) -> None:
        self._messages.pop(key, None)
        self._device_choices.pop(key, None)

    def remember_device_choices(self, key: str, lookup: str, devices: list[dict[str, Any]], url: str = "") -> None:
        now = time.time()
        self._prune_device_choices(now)
        if not devices:
            return
        self._device_choices[key] = (
            now,
            {
                "lookup": lookup,
                "url": url,
                "devices": copy.deepcopy(devices[:10]),
            },
        )

    def get_device_choices(self, key: str) -> dict[str, Any] | None:
        now = time.time()
        self._prune_device_choices(now)
        entry = self._device_choices.get(key)
        if not entry:
            return None
        _, payload = entry
        return copy.deepcopy(payload)

    def _prune(self, bucket: deque[tuple[float, str]], now: float) -> None:
        while bucket and now - bucket[0][0] > self.ttl_seconds:
            bucket.popleft()

    def _prune_device_choices(self, now: float) -> None:
        expired = [key for key, (seen_at, _) in self._device_choices.items() if now - seen_at > self.ttl_seconds]
        for key in expired:
            self._device_choices.pop(key, None)
