from __future__ import annotations

from dataclasses import dataclass, field


SECTIONS = frozenset({"tech", "economy", "politics", "other"})


@dataclass
class CuratorConfig:
    timezone: str = "America/New_York"
    max_steps: int = 10
    max_submit_fails: int = 2
    read_budget: int = 15
    read_char_cap: int = 4000
    item_cap: int = 12
    min_items: int = 5
    source_cap: int = 3
    show_cap: int = 1
    cluster_cap: int = 2
    require_inspected_ids: bool = True
    model_retries: int = 3
    model_retry_backoff_sec: float = 0.5
    temperature: float = 0.3


@dataclass
class Profile:
    keywords: dict[str, dict] = field(default_factory=dict)
    # keyword -> {weight, group}
    mutes: list[str] = field(default_factory=list)
    sources: dict[str, dict] = field(default_factory=dict)
