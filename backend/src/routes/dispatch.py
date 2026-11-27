from fastapi import APIRouter

from src.controllers.dependencies import Actor, Db, Writer
from src.schemas.dispatch import DispatchPublish, LateSupplement
from src.services import dispatch

router = APIRouter(prefix='/runs/{run_id}/dispatch')


@router.get('/board')
def view_board(run_id: int, session: Db, actor: Actor):
    """整版回查清单：交班只读，不产生占位。"""
    return dispatch.board(session, run_id)


@router.put('/publish')
def publish(run_id: int, payload: DispatchPublish, session: Db, actor: Writer):
    return dispatch.publish(session, run_id, payload, actor)


@router.post('/orders/{change_id}/accept', status_code=201)
def accept(run_id: int, change_id: str, session: Db, actor: Actor):
    """工位接单（viewer 即接单工位也可调用）；并发接单按新占位重算再发布。"""
    return dispatch.accept_order(session, run_id, change_id, actor)


@router.post('/late')
def supplement(run_id: int, payload: LateSupplement, session: Db, actor: Writer):
    """迟到控制条用冻结的原模型补算，未接单批次可随之重排。"""
    return dispatch.supplement(session, run_id, payload, actor)
