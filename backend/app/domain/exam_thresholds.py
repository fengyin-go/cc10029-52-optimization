"""试卷难度阈值：按班级（教研组）取适用标准，并保留运行期更正。

阈值是班级自己的标准，不能把不同班级的样本合并后再判。审核时把当时
生效的阈值快照到分析记录和改进方案上，后续更正只影响尚未执行的建议，
已执行的记录仍按原快照回查。
"""
from __future__ import annotations

import threading
from typing import Any

DEFAULT_DIFFICULTY_THRESHOLD = 0.50

# 各班实际适用的难度阈值。未登记班级沿用默认值，避免历史数据无法审核。
CLASS_DIFFICULTY_THRESHOLDS: dict[str, float] = {
    "平行班一组": 0.50,
    "平行班二组": 0.60,
}

_overrides: dict[str, float] = {}

# 审核、更正、方案复核和任务承接共用一把锁：同一场考试的“改阈值”和
# “处理待审核建议”只能串行发生，避免一边读旧阈值一边覆盖建议。
EXAM_LOCK = threading.RLock()


def parse_difficulty(value: Any) -> float | None:
    """把难度系数/阈值解析为 0~1 的浮点数，非法值返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    if number < 0 or number > 1:
        return None
    return number


def format_threshold(value: float) -> str:
    """统一快照格式，保证回查时能按字符串原样展示。"""
    return f"{value:.2f}"


def normalize_class_name(class_name: Any) -> str:
    return str(class_name or "").strip()


def threshold_for(class_name: Any, explicit: Any = None) -> float:
    """取班级适用阈值；显式传入的阈值优先，便于单条记录更正。"""
    explicit_value = parse_difficulty(explicit)
    if explicit_value is not None:
        return explicit_value

    key = normalize_class_name(class_name)
    with EXAM_LOCK:
        if key in _overrides:
            return _overrides[key]
        return CLASS_DIFFICULTY_THRESHOLDS.get(key, DEFAULT_DIFFICULTY_THRESHOLD)


def current_threshold(class_name: Any) -> float:
    return threshold_for(class_name)


def correct_class_threshold(class_name: Any, new_threshold: Any) -> tuple[float, float]:
    """更正班级阈值，返回 (旧阈值, 新阈值)。"""
    key = normalize_class_name(class_name)
    if not key:
        raise ValueError("分析记录未填写班级，无法按班级更正阈值")
    value = parse_difficulty(new_threshold)
    if value is None:
        raise ValueError("更正后的难度阈值必须是 0~1 之间的数字")
    with EXAM_LOCK:
        old = threshold_for(key)
        _overrides[key] = value
        return old, value


def is_known_class_group(value: Any) -> bool:
    """判断一个执行人员/教研组名称是否就是已登记的教学班/教研组。"""
    key = normalize_class_name(value)
    if not key:
        return False
    with EXAM_LOCK:
        return key in CLASS_DIFFICULTY_THRESHOLDS or key in _overrides


def reset_threshold_overrides() -> None:
    """重置运行期更正（测试或重新导入数据时使用）。"""
    with EXAM_LOCK:
        _overrides.clear()
