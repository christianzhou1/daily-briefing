"""Cluster a picked slate into same-story groups and name those groups.

Selection stays in `pick_reader_slate()`. This module only groups the items
already chosen. Matching is deterministic and stricter than History coverage
clustering: History can join two titles on two shared words, which over-groups
similar local headlines. The edition matcher uses title and excerpt tokens,
drops the same fillers History drops, and requires stronger overlap.

The optional namer may label a cluster and write one cited sentence. It may
not pick, drop, merge, split, or add facts that the cited items do not support.
On a missing key or a rejected name, the edition keeps these groups and the
plain fallback label.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from typing import Any, Callable

from briefing.history import STOPWORDS, tokenize

NamerFn = Callable[[dict[str, Any]], dict[str, Any]]

# History joins titles when they share two tokens. Edition matching asks for
# more, and for distinctive (longer) words, so "library" plus "hours" is not
# enough. "hours" is already a History filler and never counts here.
MIN_SHARED_TOKENS = 3
MIN_LONG_SHARED = 2
LONG_TOKEN_LEN = 5
HIGH_TITLE_JACCARD = 0.5
LABEL_MAX_LEN = 80
CITED_LINE_MAX_LEN = 240
SHARED_LABEL_WORDS = 4

# Words a cited sentence may use as glue without counting as a new fact.
CLAIM_GLUE = frozenset(
    """
    according cite cited cites citation coverage covered covers covering
    item items report reports reported reporting source sources story
    stories
    """.split()
)

ITEM_ID_RE = re.compile(r"\b[\w.-]{2,}\b")


class _UnionFind:
    def __init__(self, ids: list[str]):
        self.parent = {item_id: item_id for item_id in ids}

    def find(self, item_id: str) -> str:
        parent = self.parent[item_id]
        if parent != item_id:
            self.parent[item_id] = self.find(parent)
        return self.parent[item_id]

    def union(self, left: str, right: str) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left != root_right:
            self.parent[root_right] = root_left


def title_token_set(item: dict[str, Any]) -> set[str]:
    return set(tokenize(item.get("title") or ""))


def story_tokens(item: dict[str, Any]) -> set[str]:
    """Title tokens plus excerpt tokens. Headline-only items stay on those fields.

    Source names in the excerpt are not story evidence. Paywalled pages are
    never fetched here; the stored headline and feed excerpt are enough.
    """
    title = item.get("title") or ""
    excerpt = item.get("excerpt") or ""
    tokens = set(tokenize(title))
    if excerpt and excerpt.strip() != title.strip():
        tokens.update(tokenize(excerpt))
    tokens -= set(tokenize(str(item.get("source_title") or "")))
    return tokens


def same_story(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """True when two slate items share a story, not merely a local topic word."""
    left_story = story_tokens(left)
    right_story = story_tokens(right)
    if not left_story or not right_story:
        return False
    shared = left_story & right_story
    left_title = title_token_set(left)
    right_title = title_token_set(right)
    shared_title = left_title & right_title
    long_shared = {token for token in shared if len(token) >= LONG_TOKEN_LEN}

    # Strong overlap on distinctive words, with at least one title token in
    # common so two generic excerpt leftovers cannot glue unrelated headlines.
    if (
        len(shared) >= MIN_SHARED_TOKENS
        and len(long_shared) >= MIN_LONG_SHARED
        and len(shared_title) >= 1
    ):
        return True

    # Near-duplicate headlines: two shared title words AND half the title
    # tokens overlap. History would already join on the two words alone.
    title_union = left_title | right_title
    if (
        len(shared_title) >= 2
        and title_union
        and (len(shared_title) / len(title_union)) >= HIGH_TITLE_JACCARD
        and len({token for token in shared_title if len(token) >= LONG_TOKEN_LEN}) >= 1
    ):
        return True
    return False


def cluster_slate(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group slate items. A weak match stays in its own group.

    Every input item appears in exactly one cluster. Order follows the slate.
    """
    if not items:
        return []
    ids = [item["id"] for item in items]
    uf = _UnionFind(ids)
    for i, left in enumerate(items):
        for right in items[i + 1 :]:
            if same_story(left, right):
                uf.union(left["id"], right["id"])
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    order: list[str] = []
    for item in items:
        root = uf.find(item["id"])
        if root not in buckets:
            order.append(root)
        buckets[root].append(item)
    return [buckets[root] for root in order]


def _cite_group_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "title": item.get("title") or "",
            "url": item.get("url") or "",
            "source": item.get("source_title") or item.get("source") or "",
            "kind": item.get("kind") or "article",
        }
        for item in items
    ]


def fallback_label(cluster: list[dict[str, Any]]) -> str:
    """Shared distinctive words for a multi-item group; shortest title for one item."""
    titles = [str(item.get("title") or "").strip() for item in cluster]
    titles = [title for title in titles if title]
    shortest = min(titles, key=len) if titles else "Untitled story"
    if len(cluster) == 1:
        return shortest

    token_sets = [story_tokens(item) for item in cluster]
    shared = set.intersection(*token_sets) if token_sets else set()
    # Keep the shortest title's word order so the label reads like a headline,
    # including short place names such as "Cuba" that length-ranking would drop.
    shortest_item = min(cluster, key=lambda item: len(str(item.get("title") or "")))
    ordered = [token for token in tokenize(shortest_item.get("title") or "") if token in shared]
    if len(ordered) < 2:
        ordered = [token for token in tokenize(shortest_item.get("excerpt") or "") if token in shared]
    words = ordered[:SHARED_LABEL_WORDS]
    if not words:
        return shortest
    return " ".join(word.capitalize() for word in words)


def build_story_groups(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic groups with fallback labels. Naming is applied later."""
    groups = []
    for index, cluster in enumerate(cluster_slate(items), start=1):
        sources = []
        kinds = []
        seen_sources: set[str] = set()
        seen_kinds: set[str] = set()
        for item in cluster:
            source = item.get("source_title") or item.get("source") or ""
            kind = item.get("kind") or "article"
            if source and source not in seen_sources:
                seen_sources.add(source)
                sources.append(source)
            if kind not in seen_kinds:
                seen_kinds.add(kind)
                kinds.append(kind)
        groups.append(
            {
                "id": f"g{index}",
                "label": fallback_label(cluster),
                "cited_line": "",
                "cited_ids": [],
                "item_ids": [item["id"] for item in cluster],
                "items": cluster,
                "sources": sources,
                "kinds": kinds,
                "citations": _cite_group_items(cluster),
                "naming": "fallback",
            }
        )
    return groups


def naming_payload(groups: list[dict[str, Any]]) -> dict[str, Any]:
    """Fields the namer is allowed to see. No bodies, no skip state, no extras."""
    clusters = []
    for group in groups:
        clusters.append(
            {
                "id": group["id"],
                "items": [
                    {
                        "id": item["id"],
                        "title": item.get("title") or "",
                        "excerpt": item.get("excerpt") or "",
                        "source": item.get("source_title") or item.get("source") or "",
                        "kind": item.get("kind") or "article",
                        "url": item.get("url") or "",
                    }
                    for item in group.get("items") or []
                ],
            }
        )
    return {"clusters": clusters}


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _claim_supported(token: str, ground: set[str]) -> bool:
    if token in ground or token in CLAIM_GLUE or token in STOPWORDS:
        return True
    stemmed = _stem(token)
    if stemmed in ground or any(_stem(word) == stemmed for word in ground):
        return True
    if len(token) >= 5:
        prefix = token[:5]
        if any(word.startswith(prefix) or prefix.startswith(word[:5]) for word in ground if len(word) >= 5):
            return True
    return False


def _ground_tokens(items: list[dict[str, Any]]) -> set[str]:
    tokens: set[str] = set()
    for item in items:
        tokens.update(tokenize(item.get("title") or ""))
        tokens.update(tokenize(item.get("excerpt") or ""))
        tokens.update(tokenize(str(item.get("source_title") or item.get("source") or "")))
    return tokens


def _unsupported_claims(
    text: str,
    ground: set[str],
    allowed_ids: set[str],
    *,
    extra_glue: frozenset[str] | None = None,
) -> list[str]:
    cleaned = text or ""
    for item_id in allowed_ids:
        cleaned = cleaned.replace(item_id, " ")
    glue = CLAIM_GLUE
    if extra_glue:
        glue = glue | extra_glue
    bad = []
    for token in tokenize(cleaned):
        if token in glue or token in STOPWORDS:
            continue
        if not _claim_supported(token, ground):
            bad.append(token)
    return bad


def validate_named_groups(
    slate_ids: list[str],
    groups: list[dict[str, Any]],
    named: dict[str, Any],
) -> list[str]:
    """Reject a naming result that regroups the slate or adds unsupported text."""
    errors: list[str] = []
    named_groups = named.get("groups") if isinstance(named, dict) else None
    if not isinstance(named_groups, list):
        return ["naming result must include a groups list"]

    expected = {group["id"]: group for group in groups}
    seen_ids: list[str] = []
    seen_group_ids: set[str] = set()

    for row in named_groups:
        if not isinstance(row, dict):
            errors.append("named group must be an object")
            continue
        group_id = row.get("id")
        if group_id not in expected:
            errors.append(f"unknown cluster id {group_id}")
            continue
        if group_id in seen_group_ids:
            errors.append(f"repeated cluster id {group_id}")
            continue
        seen_group_ids.add(group_id)
        cluster = expected[group_id]
        cluster_ids = list(cluster.get("item_ids") or [])
        cluster_id_set = set(cluster_ids)

        # Naming may not change membership. If the model sends item ids, they
        # must match the deterministic cluster.
        sent_ids = row.get("item_ids")
        if sent_ids is not None:
            if list(sent_ids) != cluster_ids and set(sent_ids) != cluster_id_set:
                errors.append(f"cluster {group_id} item ids changed")
            seen_ids.extend(list(sent_ids))
        else:
            seen_ids.extend(cluster_ids)

        label = row.get("label")
        if not isinstance(label, str) or not label.strip():
            errors.append(f"cluster {group_id} has an empty label")
        elif len(label.strip()) > LABEL_MAX_LEN:
            errors.append(f"cluster {group_id} label is too long")

        cited_ids = row.get("cited_ids") or []
        if not isinstance(cited_ids, list) or not cited_ids:
            errors.append(f"cluster {group_id} cited line must cite cluster item ids")
            cited_ids = []
        for cited in cited_ids:
            if cited not in cluster_id_set:
                errors.append(f"cluster {group_id} cited id {cited} is outside the cluster")

        cited_line = row.get("cited_line")
        if cited_line is None:
            cited_line = ""
        if not isinstance(cited_line, str):
            errors.append(f"cluster {group_id} cited line must be text")
            cited_line = ""
        elif len(cited_line) > CITED_LINE_MAX_LEN:
            errors.append(f"cluster {group_id} cited line is too long")

        cited_items = [
            item for item in cluster.get("items") or [] if item.get("id") in set(cited_ids)
        ]
        ground = _ground_tokens(cited_items or (cluster.get("items") or []))
        if isinstance(label, str) and label.strip():
            extra = _unsupported_claims(label, ground, cluster_id_set)
            if extra:
                errors.append(f"cluster {group_id} label claims unsupported facts: {', '.join(extra)}")
        if cited_line.strip():
            extra = _unsupported_claims(cited_line, ground, cluster_id_set)
            if extra:
                errors.append(f"cluster {group_id} cited line claims unsupported facts: {', '.join(extra)}")
            # The sentence must mention at least one cited id from this cluster.
            mentioned = {token for token in ITEM_ID_RE.findall(cited_line) if token in cluster_id_set}
            if not mentioned and not any(cited in cited_line for cited in cited_ids):
                errors.append(f"cluster {group_id} cited line does not cite a cluster item id")

    missing_groups = [group["id"] for group in groups if group["id"] not in seen_group_ids]
    if missing_groups:
        errors.append("naming result is missing clusters: " + ", ".join(missing_groups))

    # Membership check uses the deterministic groups unless the namer sent ids.
    if not any(isinstance(row, dict) and row.get("item_ids") is not None for row in named_groups):
        seen_ids = [item_id for group in groups for item_id in group.get("item_ids") or []]

    counts: dict[str, int] = defaultdict(int)
    for item_id in seen_ids:
        counts[item_id] += 1
    slate_set = set(slate_ids)
    missing_items = [item_id for item_id in slate_ids if counts.get(item_id, 0) == 0]
    repeated_items = [item_id for item_id, count in counts.items() if count > 1]
    extra_items = [item_id for item_id in counts if item_id not in slate_set]
    if missing_items:
        errors.append("naming result is missing slate items: " + ", ".join(missing_items))
    if repeated_items:
        errors.append("naming result repeated slate items: " + ", ".join(repeated_items))
    if extra_items:
        errors.append("naming result added items outside the slate: " + ", ".join(extra_items))
    return errors


def apply_fallback_names(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    restored = []
    for group in groups:
        row = dict(group)
        row["label"] = fallback_label(group.get("items") or [])
        row["cited_line"] = ""
        row["cited_ids"] = []
        row["naming"] = "fallback"
        restored.append(row)
    return restored


def apply_validated_names(
    groups: list[dict[str, Any]],
    named: dict[str, Any],
) -> list[dict[str, Any]]:
    by_id = {row["id"]: row for row in named.get("groups") or [] if isinstance(row, dict)}
    applied = []
    for group in groups:
        row = dict(group)
        named_row = by_id[group["id"]]
        row["label"] = str(named_row.get("label") or "").strip()
        row["cited_line"] = str(named_row.get("cited_line") or "").strip()
        row["cited_ids"] = list(named_row.get("cited_ids") or [])
        row["naming"] = "model"
        applied.append(row)
    return applied


def default_namer() -> NamerFn | None:
    """Call OpenAI only when a key is set. Morning reader stays stdlib otherwise."""
    key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        try:
            from briefing.env import load_env

            load_env()
        except RuntimeError:
            pass
        key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        return None

    def namer(payload: dict[str, Any]) -> dict[str, Any]:
        from briefing.agent.openai_model import complete_json

        system = (
            "You name already-chosen story clusters for a morning edition. "
            "You may not pick, drop, merge, or split items. "
            "Return JSON only: {\"groups\": [{\"id\", \"label\", \"cited_line\", \"cited_ids\"}]}. "
            "Each label is short. Each cited_line is one sentence that uses only facts "
            "from the cited titles and excerpts, and includes the cited item ids. "
            "cited_ids must be ids from that same cluster."
        )
        user = json.dumps(payload, ensure_ascii=True)
        return complete_json(system=system, user=user, api_key=key)

    return namer


def name_story_groups(
    groups: list[dict[str, Any]],
    slate_ids: list[str],
    *,
    namer: NamerFn | None | bool = None,
) -> list[dict[str, Any]]:
    """Apply optional names. Invalid or missing naming keeps fallback labels."""
    if namer is False:
        return apply_fallback_names(groups)
    chosen = default_namer() if namer is None else namer
    if chosen is None:
        return apply_fallback_names(groups)
    try:
        named = chosen(naming_payload(groups))
    except Exception:
        return apply_fallback_names(groups)
    if not isinstance(named, dict):
        return apply_fallback_names(groups)
    errors = validate_named_groups(slate_ids, groups, named)
    if errors:
        return apply_fallback_names(groups)
    return apply_validated_names(groups, named)


def group_slate_items(
    items: list[dict[str, Any]],
    *,
    namer: NamerFn | None | bool = None,
) -> list[dict[str, Any]]:
    groups = build_story_groups(items)
    return name_story_groups(groups, [item["id"] for item in items], namer=namer)
