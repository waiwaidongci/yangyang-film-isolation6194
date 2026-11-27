import numpy as np
from sklearn.ensemble import IsolationForest

from .inputs import FEATURES


FOREST_SEED = 261125
TREE_COUNT = 256
SAMPLE_LIMIT = 128


def feature_matrix(rows):
    return np.asarray([[row[key] for key in FEATURES] for row in rows], dtype=np.float32)


def fit_forest(groups):
    """按业务口径冻结 256 棵隔离树；迟到控制条补算沿用同一模型，不重新拟合。"""
    fit = feature_matrix(groups['reference_fit'])
    if np.count_nonzero(np.ptp(fit, axis=0)) < 2:
        raise ValueError('历史拟合组至少需要两项读数有变化，请核对是否导入了重复或占位读数')
    if len(np.unique(fit, axis=0)) < 16:
        raise ValueError('历史拟合组至少需要 16 种不同的读数组合，请补充独立取样')
    forest = IsolationForest(
        n_estimators=TREE_COUNT,
        max_samples=min(SAMPLE_LIMIT, len(fit)),
        max_features=1.0,
        contamination='auto',
        random_state=FOREST_SEED,
        n_jobs=1,
    )
    forest.fit(fit)
    return forest


def score_matrix(forest, matrix):
    return -forest.score_samples(matrix)


def score_groups(groups):
    forest = fit_forest(groups)
    return {
        split: score_matrix(forest, feature_matrix(groups[split]))
        for split in ('reference_cal', 'shift')
    }


def leaf_signatures(forest, matrix):
    """每条控制条返回 256 个全局叶标识 (树号, 树内叶节点号)。

    同一棵树落到同一叶只算一次：集合化由排单方完成，这里只保证标识可直接当键使用。
    """
    # estimators_apply 形状 (样本数, 树数)，每列是对应树的叶节点编号。
    applied = np.column_stack([tree.apply(matrix) for tree in forest.estimators_])
    return [[(tree_index, int(node_id)) for tree_index, node_id in enumerate(nodes)]
            for nodes in applied]
