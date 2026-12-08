"""排队顺序（2026-11-23，用户定）：裂变出图（worker 领任务）和套图（交 mooya）共用一套规则 day_person。

- 更早那天上传的先出；同一天之内按人轮流：当前在出最少的那个人先领，一样多时排得最久的那个人先领；
  同一个人之内按参考图上传时间先后（同一张图里再按进队先后）。
- 「人」是参考图上传人（seed_uploaders.open_id），认不出的归 NOBODY 一组；「天」是参考图上传那天（timezone）。
  继续裂变、二次大变化、自愈重出都跟着原图的上传日。
- 选款里要求的修改最先：state.claim_job 先在候选里挑出来再交给这里，不归这里管。
- `pick` 给 worker 每次领一个；`ordered` 排出整条队的先后（套图一轮交几套、排队视图算预计时长都用它）：
  给了 capacity 时用「最近开工的 capacity 个」当正在出的，换到下一天时不会按累计数偏向某个人。
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from .util import parse_iso

ORDER = "day_person"
# 认不出上传人的参考图（上线前登记、补登记也没认出来的）算一个人
NOBODY = ""
_DIGITS = re.compile(r"\d+")


def _num(ident: str | None) -> int:
    found = _DIGITS.findall(str(ident or ""))
    return int(found[-1]) if found else 0


def local_day(ts: str | None, tz: str) -> str:
    """ISO 时间按 timezone 取日期（"2026-11-20"）；空的或认不出的返回空串。"""
    try:
        when = parse_iso(ts)
    except ValueError:
        return ""
    return when.astimezone(ZoneInfo(tz)).date().isoformat() if when else ""


@dataclass(frozen=True)
class Item:
    """队里的一件：任务（J…）或一套套图（SS…）。"""

    key: str
    seed_id: str
    day: str
    person: str
    uploaded_at: str
    arrived: str
    payload: Any = field(default=None, compare=False)

    @property
    def rank(self) -> tuple:
        """同一个人之内的先后：参考图上传时间 → 参考图编号 → 进队时间 → 自己的编号。"""
        return (
            self.uploaded_at,
            _num(self.seed_id),
            self.arrived,
            _num(self.key),
            self.key,
        )


def item(
    *,
    key: str,
    seed_id: str | None,
    uploaded_at: str | None,
    open_id: str | None,
    arrived: str | None,
    tz: str,
    payload: Any = None,
) -> Item:
    """拼一件：没有参考图（挪过批次、旧数据）时按进队那天算，没有上传人归 NOBODY。"""
    day = local_day(uploaded_at, tz) or local_day(arrived, tz)
    return Item(
        key=str(key),
        seed_id=str(seed_id or ""),
        day=day,
        person=str(open_id or NOBODY),
        uploaded_at=str(uploaded_at or arrived or ""),
        arrived=str(arrived or ""),
        payload=payload,
    )


def seed_rows(db: Any, seed_ids: Iterable[str | None]) -> dict[str, dict[str, Any]]:
    """参考图 → {uploaded_at, open_id}（没登记上传人的 open_id 为 None）；db 是 ctx.db。"""
    ids = sorted({s for s in seed_ids if s})
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        for r in db.q(
            "SELECT s.seed_id, s.created_at, u.open_id FROM seeds s"
            " LEFT JOIN seed_uploaders u ON u.seed_id = s.seed_id"
            f" WHERE s.seed_id IN ({','.join('?' for _ in chunk)})",
            tuple(chunk),
        ):
            out[r["seed_id"]] = {
                "uploaded_at": r["created_at"],
                "open_id": r["open_id"],
            }
    return out


def _first_by_person(items: Iterable[Item], day: str) -> dict[str, Item]:
    heads: dict[str, Item] = {}
    for it in items:
        if it.day != day:
            continue
        current = heads.get(it.person)
        if current is None or it.rank < current.rank:
            heads[it.person] = it
    return heads


def _choose(heads: Mapping[str, Item], running: Mapping[str, int]) -> str:
    return min(
        heads,
        key=lambda person: (
            running.get(person, 0),
            heads[person].arrived,
            heads[person].rank,
        ),
    )


def pick(
    items: Iterable[Item], running: Mapping[str, int] | None = None
) -> Item | None:
    """下一个该领的：最早那天里，当前在出最少的人（一样多时他排在最前的那件进队最早）排在最前的那件。"""
    items = list(items)
    if not items:
        return None
    heads = _first_by_person(items, min(it.day for it in items))
    return heads[_choose(heads, running or {})]


def ordered(
    items: Iterable[Item],
    running: Mapping[str, int] | None = None,
    *,
    capacity: int | None = None,
) -> list[Item]:
    """整条队的先后：按 pick 的规则一个个领。running 是现在在出的（按人）；capacity 是同时能出几个——
    领满之后每领一个先让最早开工的那个算出完（不再算在出）；不给 capacity 时只加不减（一轮里连着交几套）。"""
    queues: dict[str, dict[str, deque[Item]]] = defaultdict(dict)
    for it in sorted(items, key=lambda i: (i.day, i.person, i.rank)):
        queues[it.day].setdefault(it.person, deque()).append(it)
    counts: Counter[str] = Counter(
        {p: int(n) for p, n in (running or {}).items() if int(n) > 0}
    )
    # 现在在出的按人交错排进「最近开工」的窗口：谁先出完不知道，交错着算最接近
    window: deque[str] = deque()
    left = dict(counts)
    while any(left.values()):
        for person in sorted(left, key=lambda p: (-left[p], p)):
            if left[person]:
                window.append(person)
                left[person] -= 1
    out: list[Item] = []
    for day in sorted(queues):
        persons = queues[day]
        while True:
            live = {p: q[0] for p, q in persons.items() if q}
            if not live:
                break
            if capacity and len(window) >= capacity:
                counts[window.popleft()] -= 1
            person = _choose(live, counts)
            out.append(persons[person].popleft())
            counts[person] += 1
            window.append(person)
    return out
