from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field

from ralph.logging import audit


@dataclass(frozen=True)
class LearningSignal:
    created_at: float
    query_hash: str
    intent_label: str
    outcome: str
    cited_source_count: int
    source_gaps: tuple[str, ...] = ()


@dataclass
class LearningSignalRecorder:
    enabled: bool = True
    max_signals: int = 1000
    _signals: deque[LearningSignal] = field(default_factory=deque)

    def record(
        self,
        logger,
        *,
        query_hash: str,
        intent_label: str,
        outcome: str,
        cited_source_count: int,
        source_gaps: tuple[str, ...] = (),
    ) -> None:
        if not self.enabled:
            return
        signal = LearningSignal(
            created_at=time.time(),
            query_hash=query_hash,
            intent_label=intent_label,
            outcome=outcome,
            cited_source_count=cited_source_count,
            source_gaps=tuple(source_gaps[:5]),
        )
        self._signals.append(signal)
        while len(self._signals) > self.max_signals:
            self._signals.popleft()
        audit(
            logger,
            "learning_signal_recorded",
            query_hash=query_hash,
            intent_label=intent_label,
            outcome=outcome,
            cited_source_count=cited_source_count,
            source_gap_count=len(signal.source_gaps),
        )

    def recent(self) -> tuple[LearningSignal, ...]:
        return tuple(self._signals)
