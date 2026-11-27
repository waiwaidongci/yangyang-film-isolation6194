import pytest

from src.domain.fixtures import demo_rows
from src.domain.forest import feature_matrix, fit_forest, leaf_signatures, score_matrix
from src.domain.inputs import normalize_rows, split_rows
from src.domain.late_arrivals import triage_for_score, validate_late_rows


@pytest.fixture(scope='module')
def groups():
    return split_rows(normalize_rows(demo_rows()))


@pytest.fixture(scope='module')
def forest(groups):
    return fit_forest(groups)


def test_leaf_signature_shape_and_global_identity(groups, forest):
    matrix = feature_matrix(groups['shift'])
    signatures = leaf_signatures(forest, matrix)
    assert len(signatures) == len(groups['shift'])
    assert all(len(signature) == forest.n_estimators for signature in signatures)
    # 全局叶标识为 (树号, 树内叶节点号)，树号覆盖 0..255。
    tree_indexes = {tree_index for signature in signatures for tree_index, _ in signature}
    assert tree_indexes == set(range(forest.n_estimators))
    # 同条控制条在每棵树只落一个叶：每棵树的标识唯一。
    for signature in signatures:
        assert len({tree_index for tree_index, _ in signature}) == forest.n_estimators


def test_frozen_model_scores_are_deterministic(groups):
    first = fit_forest(groups)
    second = fit_forest(groups)
    matrix = feature_matrix(groups['shift'])
    assert list(score_matrix(first, matrix)) == list(score_matrix(second, matrix))


def test_late_validation_accepts_only_later_shift_rows(groups):
    tank = groups['shift'][0]['tank_id']
    known = {row['id'] for row in groups['shift']}
    after = max(row['sampled_at'] for row in groups['shift'])
    base = {
        'id': 'DH02-261125-13-A', 'split': 'shift', 'tank_id': tank,
        'change_id': 'DH02-261125-13', 'sampled_at': '2026-11-25 14:31',
        'temp_c': 23.8, 'conductivity_us_cm': 1450.0, 'base_fog_od': 0.31,
        'mid_density_od': 0.71, 'density_spread_od': 0.18,
    }
    accepted = validate_late_rows([dict(base)], tank, known, after)
    assert accepted[0]['id'] == base['id']

    with pytest.raises(ValueError):
        validate_late_rows([{**base, 'split': 'reference_fit'}], tank, known, after)
    with pytest.raises(ValueError):
        validate_late_rows([{**base, 'sampled_at': after}], tank, known, after)
    with pytest.raises(ValueError):
        validate_late_rows([{**base, 'id': next(iter(known))}], tank, known, after)
    with pytest.raises(ValueError):
        validate_late_rows([{**base, 'tank_id': 'OTHER'}], tank, known, after)


def test_triage_for_score_bands():
    bands = ((5, 0.60), (10, 0.55), (15, 0.50))
    assert triage_for_score(0.61, bands) == '优先回查'
    assert triage_for_score(0.57, bands) == '当班复查'
    assert triage_for_score(0.52, bands) == '交班观察'
    assert triage_for_score(0.49, bands) == '未触发'
    # 严格档与当前档重合时不返回优先回查。
    collapsed = ((10, 0.55), (10, 0.55), (15, 0.50))
    assert triage_for_score(0.61, collapsed) == '当班复查'
