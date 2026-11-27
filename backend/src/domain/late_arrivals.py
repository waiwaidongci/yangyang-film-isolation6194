"""迟到控制条补算。

运行发布后才到的当班控制条不重新拟合森林：沿用冻结的原模型补算分数，再按运行时的
严格/当前/宽松三档阈值判定回查等级。录入校验与台账导入同口径，但只接受当班分组。
"""
from .inputs import COLUMNS, FEATURES, FIELDS, read_code, read_measurement, read_timestamp


LATE_LIMIT = 1000


def validate_late_rows(raw_rows, tank_id, known_ids, after_time):
    if not raw_rows or len(raw_rows) > LATE_LIMIT:
        raise ValueError(f'迟到控制条一次补录 1 至 {LATE_LIMIT} 条')
    records = []
    seen = set()
    for offset, row in enumerate(raw_rows):
        line = offset + 2
        if not isinstance(row, dict) or row.keys() != FIELDS.keys():
            raise ValueError(f'迟到记录第 {offset + 1} 行列名不符，应为 {", ".join(COLUMNS)}')
        split = row['split'].strip() if isinstance(row['split'], str) else ''
        if split != 'shift':
            raise ValueError(f'迟到记录第 {offset + 1} 行只能补录当班待筛（shift）控制条')
        record = {key: read_code(row[key], key, line) for key in ('id', 'tank_id', 'change_id')}
        if record['id'] in known_ids or record['id'] in seen:
            raise ValueError(f"控制条编号 {record['id']} 已在运行台账或本次补录中存在")
        seen.add(record['id'])
        if record['tank_id'] != tank_id:
            raise ValueError(f'迟到记录 {record["id"]} 的显影槽与运行台账的 {tank_id} 不同')
        sampled_at = read_timestamp(row['sampled_at'], line)
        if sampled_at <= after_time:
            raise ValueError(f'迟到记录 {record["id"]} 的取样时间须晚于运行当班最后取样 {after_time}')
        record['split'] = split
        record['sampled_at'] = sampled_at
        record.update({key: read_measurement(row[key], key, line) for key in FEATURES})
        records.append({key: record[key] for key in COLUMNS})
    return records


def triage_for_score(score, bands):
    """bands 为 (tail_pct, cutoff) 三元组，顺序严格档、当前档、宽松档。"""
    strict, current, loose = bands
    if score > strict[1]:
        return '优先回查' if strict[0] < current[0] else '当班复查'
    if score > current[1]:
        return '当班复查'
    if score > loose[1]:
        return '交班观察'
    return '未触发'
