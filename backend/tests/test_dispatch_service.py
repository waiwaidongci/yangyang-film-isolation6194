from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.config.database import Base
from src.constants.workflow import Role, RunStatus
from src.domain.fixtures import demo_rows
from src.models import Account
from src.models.dataset import Dataset
from src.models.dispatch import DispatchCap, DispatchOrder, LateStrip
from src.models.run import Run
from src.services import dispatch as dsvc
from src.services.catalog import add_dataset
from src.services.execution import calculate
from src.utils.time import utc_stamp


@pytest.fixture()
def session_factory():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture()
def run_context(session_factory):
    with session_factory.begin() as session:
        actor = Account(email='a@demo.local', role=Role.ANALYST, password_hash='x')
        session.add(actor)
        session.flush()
        dataset = add_dataset(session, 'demo.csv', demo_rows(), actor.id)
        result, error = calculate(dataset.rows, {})
        assert error is None
        run = Run(label='run', dataset_id=dataset.id, created_by=actor.id,
                  created_at=utc_stamp(), settings={}, result=result,
                  error=None, status=RunStatus.COMPLETED)
        session.add(run)
        session.flush()
        return session_factory, run.id, actor.id


def _caps(value):
    return SimpleNamespace(caps=value)


def test_publish_caps_and_greedy_board(run_context):
    factory, run_id, actor_id = run_context
    with factory() as session:
        actor = session.get(Account, actor_id)
        board = dsvc.publish(session, run_id, _caps({'检片员': 1, '配液值班员': 1, '冲洗班长': 1}), actor)
        # 名额各 1：09（检片）、07（配液）、04（班长，边际覆盖高于 03）入选，03 因班长名额被跳过。
        assert {o['change_id'] for o in board['orders']} == {
            'DH02-261125-09', 'DH02-261125-07', 'DH02-261125-04'}
        assert all(o['status'] == 'planned' for o in board['orders'])
        assert board['skipped'][0]['change_id'] == 'DH02-261125-03'
        cap = session.get(DispatchCap, run_id)
        assert cap.caps == {'检片员': 1, '配液值班员': 1, '冲洗班长': 1}


def test_accept_holds_primary_and_recomputes(run_context):
    factory, run_id, actor_id = run_context
    with factory() as session:
        actor = session.get(Account, actor_id)
        dsvc.publish(session, run_id, _caps({'检片员': 1, '配液值班员': 1, '冲洗班长': 2}), actor)
        board = dsvc.accept_order(session, run_id, 'DH02-261125-09', actor)
        held = next(o for o in board['orders'] if o['change_id'] == 'DH02-261125-09')
        assert held['status'] == 'held' and held['strip_id'] == 'DH02-261125-09-A'
        order = session.query(DispatchOrder).filter_by(run_id=run_id).one()
        assert order.strip_id == 'DH02-261125-09-A' and order.accepted_by == actor_id
        # 重试不重复占位。
        with pytest.raises(HTTPException) as exc:
            dsvc.accept_order(session, run_id, 'DH02-261125-09', actor)
        assert exc.value.status_code == 409
        assert session.query(DispatchOrder).filter_by(run_id=run_id).count() == 1


def test_late_supplement_uses_frozen_model_and_freezes_held_primary(run_context):
    factory, run_id, actor_id = run_context
    with factory() as session:
        actor = session.get(Account, actor_id)
        dsvc.publish(session, run_id, _caps({'检片员': 1, '配液值班员': 2, '冲洗班长': 2}), actor)
        dsvc.accept_order(session, run_id, 'DH02-261125-09', actor)

        late = [
            {'id': f'DH02-261125-13-{strip}', 'split': 'shift', 'tank_id': 'DH-02',
             'change_id': 'DH02-261125-13', 'sampled_at': f'2026-11-25 14:3{idx}',
             'temp_c': 23.8, 'conductivity_us_cm': 1450.0, 'base_fog_od': 0.31,
             'mid_density_od': 0.71, 'density_spread_od': 0.18}
            for idx, strip in enumerate(('A', 'B'), start=1)
        ]
        board = dsvc.supplement(session, run_id, SimpleNamespace(rows=late, note='迟到'), actor)
        assert {item['strip_id'] for item in board['late_strips']} == {
            'DH02-261125-13-A', 'DH02-261125-13-B'}
        assert all(item['current_hit'] for item in board['late_strips'])
        assert session.query(LateStrip).filter_by(run_id=run_id).count() == 2

        # 迟到批次接单后，再补更高分 C 条，主条仍冻结为接单时的 13-A。
        board = dsvc.accept_order(session, run_id, 'DH02-261125-13', actor)
        assert next(o for o in board['orders'] if o['change_id'] == 'DH02-261125-13')['strip_id'] \
            == 'DH02-261125-13-A'
        extra = [{'id': 'DH02-261125-13-C', 'split': 'shift', 'tank_id': 'DH-02',
                  'change_id': 'DH02-261125-13', 'sampled_at': '2026-11-25 14:40',
                  'temp_c': 24.5, 'conductivity_us_cm': 1480.0, 'base_fog_od': 0.33,
                  'mid_density_od': 0.66, 'density_spread_od': 0.21}]
        board = dsvc.supplement(session, run_id, SimpleNamespace(rows=extra, note=None), actor)
        held = next(o for o in board['orders'] if o['change_id'] == 'DH02-261125-13')
        assert held['status'] == 'held' and held['strip_id'] == 'DH02-261125-13-A'
        assert session.query(LateStrip).filter_by(run_id=run_id).count() == 3


def test_board_is_read_only_and_unpublished_covers_all(run_context):
    factory, run_id, actor_id = run_context
    with factory() as session:
        # 未发布（无名额限制）时所有当前档越线批主条都入选。
        board = dsvc.board(session, run_id)
        assert session.get(DispatchCap, run_id) is None
        assert len(board['orders']) == len(board['candidates']) == 4
        assert session.query(DispatchOrder).filter_by(run_id=run_id).count() == 0
        assert board['coverage']['covered_leaf_count'] == board['coverage']['leaf_universe_count']


def test_unknown_station_rejected(run_context):
    factory, run_id, actor_id = run_context
    with factory() as session:
        actor = session.get(Account, actor_id)
        with pytest.raises(ValueError):
            dsvc.publish(session, run_id, _caps({'不存在工位': 1}), actor)
        assert session.get(DispatchCap, run_id) is None


def test_held_order_keeps_snapshot_fields_and_fresh_rank(run_context):
    factory, run_id, actor_id = run_context
    with factory() as session:
        actor = session.get(Account, actor_id)
        dsvc.publish(session, run_id, _caps({'检片员': 1, '配液值班员': 2, '冲洗班长': 2}), actor)
        dsvc.accept_order(session, run_id, 'DH02-261125-09', actor)

        late = [{'id': 'DH02-261125-13-A', 'split': 'shift', 'tank_id': 'DH-02',
                 'change_id': 'DH02-261125-13', 'sampled_at': '2026-11-25 14:31',
                 'temp_c': 23.8, 'conductivity_us_cm': 1450.0, 'base_fog_od': 0.31,
                 'mid_density_od': 0.71, 'density_spread_od': 0.18}]
        board = dsvc.supplement(session, run_id, SimpleNamespace(rows=late, note=None), actor)
        held = next(o for o in board['orders'] if o['change_id'] == 'DH02-261125-09')
        # 接单快照里的工位动作与时限随看板返回；更高分迟到批把它从 rank 1 挤到 rank 2。
        assert held['status'] == 'held'
        assert held['rank'] == 2
        assert held['owner'] == '检片员'
        assert held['next_step'] and held['respond_by'] and held['route']
        assert held['accepted_at'] is not None
