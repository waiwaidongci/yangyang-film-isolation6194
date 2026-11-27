"""森林叶覆盖排单。

复测位不够时，只在当前档越线批的主条里挑选：各工位不超名额，让入选主条在当次森林里
覆盖的叶子最多；同一棵树落到同一叶只算一次，覆盖数打平时沿用回查单原顺序。已接单主条
保留原主条并作为占位，其叶子始终计入覆盖、不参与重排；未接单主条每次发布重新计算。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class DispatchCandidate:
    rank: int
    change_id: str
    strip_id: str
    owner: str
    priority: str
    score: float
    leaves: frozenset[tuple[int, int]]


@dataclass(frozen=True)
class DispatchHold:
    rank: int
    change_id: str
    strip_id: str
    owner: str
    priority: str
    score: float
    leaves: frozenset[tuple[int, int]]
    accepted_at: str


def plan_dispatch(candidates, holds, caps):
    """返回排单结果。caps 缺省的工位视为不限名额；名额须为正整数。"""
    for owner, cap in caps.items():
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
            raise ValueError(f'工位 {owner} 的复测名额须为正整数')

    held_changes = {hold.change_id for hold in holds}
    covered: set[tuple[int, int]] = set()
    occupied: dict[str, int] = {}
    orders = []
    for hold in sorted(holds, key=lambda item: item.rank):
        covered.update(hold.leaves)
        occupied[hold.owner] = occupied.get(hold.owner, 0) + 1
        orders.append(_order(hold, 'held', 0, len(covered)))

    pool = sorted((item for item in candidates if item.change_id not in held_changes),
                  key=lambda item: item.rank)
    chosen = set(held_changes)
    while pool:
        best = None
        best_gain = 0
        for candidate in pool:
            if candidate.change_id in chosen:
                continue
            if candidate.owner in caps and occupied.get(candidate.owner, 0) >= caps[candidate.owner]:
                continue
            gain = len(candidate.leaves - covered)
            # 打平沿用原顺序：rank 更小者胜出，rank 来自回查单，本身唯一。
            if gain > best_gain or (gain == best_gain and best is not None and candidate.rank < best.rank):
                best = candidate
                best_gain = gain
        if best is None or best_gain == 0:
            break
        covered.update(best.leaves)
        occupied[best.owner] = occupied.get(best.owner, 0) + 1
        chosen.add(best.change_id)
        orders.append(_order(best, 'planned', best_gain, len(covered)))
        pool.remove(best)

    leaf_universe = set()
    for item in (*candidates, *holds):
        leaf_universe.update(item.leaves)
    skipped = [
        {
            'rank': item.rank,
            'change_id': item.change_id,
            'strip_id': item.strip_id,
            'owner': item.owner,
            'reason': '工位名额已满' if item.owner in caps and occupied.get(item.owner, 0) >= caps[item.owner]
            else '无新增叶子覆盖',
        }
        for item in pool
    ]
    return {
        'orders': sorted(orders, key=lambda item: item['rank']),
        'skipped': sorted(skipped, key=lambda item: item['rank']),
        'covered_leaf_count': len(covered),
        'leaf_universe_count': len(leaf_universe),
        'station_usage': dict(sorted(occupied.items())),
        'station_caps': dict(sorted(caps.items())),
    }


def _order(item, status, added_leaves, covered_leaves):
    return {
        'rank': item.rank,
        'change_id': item.change_id,
        'strip_id': item.strip_id,
        'owner': item.owner,
        'priority': item.priority,
        'score': item.score,
        'status': status,
        'accepted_at': getattr(item, 'accepted_at', None),
        'added_leaves': added_leaves,
        'covered_leaves': covered_leaves,
    }
