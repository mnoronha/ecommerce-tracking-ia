from __future__ import annotations

from types import SimpleNamespace

from app.core.command_center import build_grouped_tasks, normalize_action_queue_item
from app.core.product_daily_facts import promote_op07_shadow_to_queue


class _FakeTable:
    def __init__(self, store, name: str):
        self.store = store
        self.name = name
        self._filters: dict = {}
        self._upsert_rows: list[dict] | None = None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self._filters[k] = v
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, *_a, **_k):
        return self

    def upsert(self, rows, **_k):
        self._upsert_rows = rows
        return self

    def execute(self):
        if self._upsert_rows is not None:
            target = self.store.queue
            for row in self._upsert_rows:
                idx = next(
                    (i for i, r in enumerate(target) if r["client_id"] == row["client_id"] and r["action_key"] == row["action_key"]),
                    None,
                )
                if idx is not None:
                    target[idx] = dict(row)
                else:
                    target.append(dict(row))
            return SimpleNamespace(data=self._upsert_rows)

        rows = self.store.shadow if self.name == "shadow_opportunities" else self.store.queue
        matched = [r for r in rows if all(r.get(k) == v for k, v in self._filters.items())]
        return SimpleNamespace(data=matched)


class _FakeSB:
    def __init__(self):
        self.shadow = [
            {
                "client_id": "uuid-lk",
                "rule_code": "OP-07",
                "subject_type": "ai_presence_prompt",
                "subject_id": "prompt-1",
                "title": "Onde comprar New Balance 9060 original no Brasil?",
                "evidence": {
                    "intent": "categoria",
                    "surfaces_absent": ["ai_mode", "chatgpt"],
                    "cited_domains": ["newbalance.com.br", "netshoes.com.br"],
                    "recommendation": "Conteúdo e SEO da página para responder à consulta sem marca.",
                    "shadow_mode": True,
                },
            }
        ]
        self.queue = [
            {
                "client_id": "uuid-lk",
                "action_key": "op07:prompt-1",
                "subject_type": "ai_presence_prompt",
                "subject_id": "prompt-1",
                "state": "APPROVED",
                "evidence": {},
            }
        ]

    def table(self, name: str):
        return _FakeTable(self, name)


def test_promote_op07_preserves_state_and_groups_into_ai_presence():
    sb = _FakeSB()
    res = promote_op07_shadow_to_queue("uuid-lk", "lk-sneakers", sb=sb)
    assert res["promoted"] == 1
    assert res["updated_existing"] == 1
    assert sb.queue[0]["state"] == "APPROVED"
    assert "shadow_mode" not in sb.queue[0]["evidence"]

    norm = normalize_action_queue_item(sb.queue[0])
    assert norm["rules"] == ["OP-07"]
    assert norm["title"] == "Onde comprar New Balance 9060 original no Brasil?"

    tasks = build_grouped_tasks([norm])
    ai_tasks = [t for t in tasks if t["group_key"] == "ai_presence_findings"]
    other_tasks = [t for t in tasks if t["group_key"] == "other_adjustments"]
    assert len(ai_tasks) == 1
    assert len(ai_tasks[0]["items"]) == 1
    assert other_tasks == []
