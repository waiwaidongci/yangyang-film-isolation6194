"""森林叶覆盖排单服务。

发布只写工位名额快照；已接单主条落 DispatchOrder 占位。每次查看或接单都按当前占位用
冻结森林重算再发布：未接单可重排，已接单保留原主条并计入覆盖。
"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.constants.workflow import RunStatus
from src.domain.dispatch import DispatchCandidate, DispatchHold, plan_dispatch
from src.domain.forest import feature_matrix, fit_forest, leaf_signatures, score_matrix
from src.domain.inputs import normalize_rows, split_rows
from src.domain.late_arrivals import triage_for_score, validate_late_rows
from src.domain.revisit import build_revisit_rows
from src.models.dispatch import DispatchCap, DispatchOrder, LateStrip
from src.models.run import Run
from src.services.catalog import get_dataset
from src.utils.time import utc_stamp


ORDER_FIELDS = ('route', 'evidence', 'reference_strip', 'respond_by', 'next_step',
                'current_hits', 'strip_count', 'tank_id', 'sampled_at')


def _load_run(session, run_id):
    run = session.get(Run, run_id)
    if run is None:
        raise LookupError('找不到运行')
    if run.status != RunStatus.COMPLETED or not run.result:
        raise HTTPException(409, '运行未成功完成，无法排单')
    return run


def _table(run, key):
    for table in run.result['tables']:
        if table['key'] == key:
            return table['rows']
    raise LookupError('运行结果缺少结果表')


def _bands(run):
    rows = _table(run, 'threshold_sensitivity')
    by_label = {row['scenario']: (row['tail_pct'], row['cutoff']) for row in rows}
    return by_label['严格档'], by_label['当前档'], by_label['宽松档']


def _late_records(session, run_id):
    return list(session.scalars(select(LateStrip).where(LateStrip.run_id == run_id).order_by(LateStrip.id)))


def _rebuild(session, run):
    """用冻结的原模型重建回查队列、叶签名和迟到补录视图。"""
    dataset = get_dataset(session, run.dataset_id)
    groups = split_rows(normalize_rows(dataset.rows))
    forest = fit_forest(groups)
    current_cutoff = _bands(run)[1][1]

    scored = list(_table(run, 'shift_scores'))
    late = _late_records(session, run.id)
    for item in late:
        row = item.row
        scored.append({
            'id': item.strip_id,
            'change_id': item.change_id,
            'tank_id': row['tank_id'],
            'sampled_at': item.sampled_at,
            **{key: row[key] for key in ('temp_c', 'conductivity_us_cm', 'base_fog_od',
                                         'mid_density_od', 'density_spread_od')},
            'score': item.score,
            'cutoff': current_cutoff,
            'margin': item.score - current_cutoff,
            'current_hit': item.current_hit,
            'triage': item.triage,
        })
    scored.sort(key=lambda row: (-row['score'], row['id']))
    queue = build_revisit_rows(scored, groups['reference_fit'])
    queue_by_change = {row['change_id']: row for row in queue}

    all_rows = groups['shift'] + [item.row for item in late]
    signatures = leaf_signatures(forest, feature_matrix(all_rows))
    leaves_by_strip = {row['id']: frozenset(signature) for row, signature in zip(all_rows, signatures)}
    return groups, queue, queue_by_change, leaves_by_strip, late


def _assemble(session, run):
    groups, queue, queue_by_change, leaves_by_strip, late = _rebuild(session, run)
    cap_row = session.get(DispatchCap, run.id)
    caps = dict(cap_row.caps) if cap_row else {}

    held_rows = list(session.scalars(
        select(DispatchOrder).where(DispatchOrder.run_id == run.id).order_by(DispatchOrder.id)))
    held_changes = {row.change_id for row in held_rows}
    holds = []
    for row in held_rows:
        fresh = queue_by_change.get(row.change_id)
        holds.append(DispatchHold(
            rank=fresh['queue_rank'] if fresh else row.primary_snapshot['queue_rank'],
            change_id=row.change_id,
            strip_id=row.strip_id,
            owner=row.owner,
            priority=row.primary_snapshot['priority'],
            score=row.primary_snapshot['score'],
            leaves=leaves_by_strip[row.strip_id],
            accepted_at=row.accepted_at,
        ))

    candidates = []
    for row in queue:
        if row['current_hits'] < 1 or row['change_id'] in held_changes:
            continue
        candidates.append(DispatchCandidate(
            rank=row['queue_rank'],
            change_id=row['change_id'],
            strip_id=row['strip_id'],
            owner=row['owner'],
            priority=row['priority'],
            score=row['score'],
            leaves=leaves_by_strip[row['strip_id']],
        ))

    known_owners = {item.owner for item in (*candidates, *holds)}
    plan = plan_dispatch(candidates, holds, caps)
    return queue_by_change, candidates, holds, caps, cap_row, known_owners, plan, late


def _enrich(order, queue_by_change, held_snapshots):
    change_id = order['change_id']
    if order['status'] == 'held':
        detail = held_snapshots[change_id]
    else:
        detail = queue_by_change[change_id]
    return {**order, **{key: detail[key] for key in ORDER_FIELDS if key in detail}}


def board(session, run_id):
    run = _load_run(session, run_id)
    queue_by_change, candidates, _, caps, cap_row, known_owners, plan, late = _assemble(session, run)
    held_snapshots = {
        row.change_id: {'queue_rank': row.primary_snapshot.get('queue_rank', 0),
                        **row.primary_snapshot}
        for row in session.scalars(select(DispatchOrder).where(DispatchOrder.run_id == run.id))
    }
    orders = [_enrich(order, queue_by_change, held_snapshots) for order in plan['orders']]
    planned_owners = [order['owner'] for order in orders if order['status'] == 'planned']
    held_owners = [order['owner'] for order in orders if order['status'] == 'held']
    stations = [
        {
            'owner': owner,
            'cap': caps.get(owner),
            'used': plan['station_usage'].get(owner, 0),
            'planned': planned_owners.count(owner),
            'held': held_owners.count(owner),
        }
        for owner in sorted(known_owners)
    ]
    return {
        'run_id': run.id,
        'published_at': cap_row.published_at if cap_row else None,
        'stations': stations,
        'coverage': {
            'covered_leaf_count': plan['covered_leaf_count'],
            'leaf_universe_count': plan['leaf_universe_count'],
            'covered_rate_pct': round(100 * plan['covered_leaf_count'] / plan['leaf_universe_count'], 2)
            if plan['leaf_universe_count'] else 0.0,
        },
        'orders': orders,
        'skipped': plan['skipped'],
        'candidates': [_candidate_view(item, queue_by_change) for item in candidates],
        'late_strips': [_late_view(item) for item in late],
    }


def _candidate_view(item, queue_by_change):
    detail = queue_by_change[item.change_id]
    return {
        'rank': item.rank,
        'change_id': item.change_id,
        'strip_id': item.strip_id,
        'owner': item.owner,
        'priority': item.priority,
        'score': item.score,
        'leaf_count': len(item.leaves),
        'current_hits': detail['current_hits'],
        'strip_count': detail['strip_count'],
        'respond_by': detail['respond_by'],
        'next_step': detail['next_step'],
    }


def _late_view(item):
    return {
        'strip_id': item.strip_id,
        'change_id': item.change_id,
        'sampled_at': item.sampled_at,
        'score': item.score,
        'triage': item.triage,
        'current_hit': item.current_hit,
        'received_at': item.received_at,
        'note': item.note,
    }


def publish(session, run_id, payload, actor):
    run = _load_run(session, run_id)
    caps = payload.caps
    _, _, _, _, _, known_owners, _, _ = _assemble(session, run)
    for owner, cap in caps.items():
        if owner not in known_owners:
            raise ValueError(f'工位 {owner} 不在本运行的接单工位内：{", ".join(sorted(known_owners))}')
    existing = session.get(DispatchCap, run_id)
    if existing is None:
        session.add(DispatchCap(run_id=run_id, caps=caps, published_at=utc_stamp()))
    else:
        existing.caps = caps
        existing.published_at = utc_stamp()
    session.commit()
    return board(session, run_id)


def accept_order(session, run_id, change_id, actor):
    run = _load_run(session, run_id)
    queue_by_change, candidates, _, _, _, _, plan, _ = _assemble(session, run)
    planned = {order['change_id']: order for order in plan['orders'] if order['status'] == 'planned'}
    if change_id not in planned:
        held = {order.change_id for order in session.scalars(
            select(DispatchOrder).where(DispatchOrder.run_id == run_id))}
        if change_id in held:
            raise HTTPException(409, '该批次主条已接单，占位保留不重复接单')
        raise HTTPException(409, '该批次不在当前发布单内，可能已被名额或覆盖规则跳过')
    candidate = next(item for item in candidates if item.change_id == change_id)
    snapshot = _capture_snapshot(candidate, queue_by_change[change_id])
    order = DispatchOrder(run_id=run_id, change_id=change_id, strip_id=candidate.strip_id,
                          owner=candidate.owner, accepted_at=utc_stamp(), accepted_by=actor.id,
                          primary_snapshot=snapshot)
    session.add(order)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, '并发接单：该批次已被其他工位接单，已按新占位重算')
    # 按新占位重算再发布。
    return board(session, run_id)


def _capture_snapshot(candidate, queue_row):
    return {
        'queue_rank': candidate.rank,
        'priority': candidate.priority,
        'score': candidate.score,
        **{key: queue_row[key] for key in ORDER_FIELDS if key in queue_row},
    }


def supplement(session, run_id, payload, actor):
    run = _load_run(session, run_id)
    dataset = get_dataset(session, run.dataset_id)
    groups = split_rows(normalize_rows(dataset.rows))
    forest = fit_forest(groups)
    known_ids = {row['id'] for row in dataset.rows}
    known_ids.update(item.strip_id for item in _late_records(session, run.id))
    after_time = max(row['sampled_at'] for row in groups['shift'])
    records = validate_late_rows(payload.rows, groups['shift'][0]['tank_id'], known_ids, after_time)

    bands = _bands(run)
    scores = score_matrix(forest, feature_matrix(records))
    now = utc_stamp()
    for row, score in zip(records, scores):
        score = float(score)
        triage = triage_for_score(score, bands)
        session.add(LateStrip(
            run_id=run.id, strip_id=row['id'], change_id=row['change_id'], sampled_at=row['sampled_at'],
            score=score, triage=triage, current_hit=score > bands[1][1], row=row,
            received_at=now, note=payload.note,
        ))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, '迟到控制条编号与已有补录冲突，请刷新后重试')
    return board(session, run_id)
