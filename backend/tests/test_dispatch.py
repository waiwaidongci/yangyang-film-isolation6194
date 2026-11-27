import pytest

from src.domain.dispatch import DispatchCandidate, DispatchHold, plan_dispatch


def candidate(rank, change, owner, leaves):
    return DispatchCandidate(rank=rank, change_id=change, strip_id=f'{change}-A',
                             owner=owner, priority='当班复查', score=0.6 - rank * 0.01,
                             leaves=frozenset(leaves))


def test_greedy_maximizes_distinct_leaves_with_tree_leaf_dedup():
    # 同一棵树（首元素）落到同一叶只算一次：c1 与 c2 共享 (0, 1)。
    c1 = candidate(1, 'C1', '配液值班员', {(0, 1), (0, 2), (1, 1)})
    c2 = candidate(2, 'C2', '配液值班员', {(0, 1), (1, 2), (1, 3)})
    c3 = candidate(3, 'C3', '检片员', {(2, 9)})
    plan = plan_dispatch([c1, c2, c3], [], {})
    chosen = [o['change_id'] for o in plan['orders']]
    assert chosen == ['C1', 'C2', 'C3']
    # C1 贡献 3；C2 的 (0,1) 与 C1 同树同叶被去重，只新增 2；C3 新增 1。
    gains = {o['change_id']: o['added_leaves'] for o in plan['orders']}
    assert gains == {'C1': 3, 'C2': 2, 'C3': 1}
    assert plan['covered_leaf_count'] == 6


def test_tie_keeps_original_rank_order():
    # 两者新增覆盖相同（互不为子集且新增数相等），rank 小者先选。
    c1 = candidate(1, 'C1', '配液值班员', {(0, 1)})
    c2 = candidate(2, 'C2', '配液值班员', {(1, 1)})
    plan = plan_dispatch([c1, c2], [], {'配液值班员': 1})
    assert [o['change_id'] for o in plan['orders']] == ['C1']
    assert plan['skipped'][0]['change_id'] == 'C2'
    assert plan['skipped'][0]['reason'] == '工位名额已满'


def test_station_cap_blocks_selection():
    c1 = candidate(1, 'C1', '检片员', {(0, 1), (0, 2), (0, 3)})
    c2 = candidate(2, 'C2', '检片员', {(1, 1)})
    c3 = candidate(3, 'C3', '配液值班员', {(2, 1)})
    plan = plan_dispatch([c1, c2, c3], [], {'检片员': 1})
    chosen = [o['change_id'] for o in plan['orders']]
    assert chosen == ['C1', 'C3']
    assert plan['station_usage'] == {'检片员': 1, '配液值班员': 1}


def test_held_orders_always_count_and_are_not_reselected():
    c1 = candidate(1, 'C1', '检片员', {(0, 1), (0, 2)})
    c2 = candidate(2, 'C2', '检片员', {(0, 2), (0, 3)})
    hold = DispatchHold(rank=1, change_id='C1', strip_id='C1-A', owner='检片员',
                        priority='优先回查', score=0.61, leaves=frozenset({(0, 1), (0, 2)}),
                        accepted_at='2026-11-26T10:00:00+00:00')
    plan = plan_dispatch([c1, c2], [hold], {'检片员': 2})
    held = next(o for o in plan['orders'] if o['change_id'] == 'C1')
    assert held['status'] == 'held' and held['accepted_at'] == hold.accepted_at
    # 已占位 C1 的叶子计入覆盖，C2 只新增 (0,3)。
    c2_order = next(o for o in plan['orders'] if o['change_id'] == 'C2')
    assert c2_order['added_leaves'] == 1
    assert plan['covered_leaf_count'] == 3


def test_zero_gain_candidate_is_skipped_not_selected():
    c1 = candidate(1, 'C1', '检片员', {(0, 1), (0, 2)})
    c2 = candidate(2, 'C2', '检片员', {(0, 1)})  # 叶子被完全覆盖
    plan = plan_dispatch([c1, c2], [], {})
    assert [o['change_id'] for o in plan['orders']] == ['C1']
    assert plan['skipped'][0] == {'rank': 2, 'change_id': 'C2', 'strip_id': 'C2-A',
                                  'owner': '检片员', 'reason': '无新增叶子覆盖'}


def test_invalid_cap_raises():
    c1 = candidate(1, 'C1', '检片员', {(0, 1)})
    with pytest.raises(ValueError):
        plan_dispatch([c1], [], {'检片员': 0})
    with pytest.raises(ValueError):
        plan_dispatch([c1], [], {'检片员': True})
