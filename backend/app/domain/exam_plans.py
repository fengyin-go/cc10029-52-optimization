"""试卷分析自动生成的改进方案：共用判定与审核资格校验。"""
from __future__ import annotations

from typing import Any

from app.domain.exam_thresholds import normalize_class_name, parse_difficulty
from app.store import store

# 可启动 = 还没被更正失效、也没被驳回/执行的建议。
ACTIVE_PLAN_STATUSES = ("草稿", "待审核", "审核通过")
INACTIVE_PLAN_STATUSES = ("已失效", "已驳回")


def is_exam_plan(plan: dict[str, Any]) -> bool:
    return str(plan.get("关联反馈", "")).startswith("exam:")


def plan_class(plan: dict[str, Any]) -> str:
    return normalize_class_name(plan.get("班级来源"))


def plan_matches(plan: dict[str, Any], class_name: str, exam_name: str) -> bool:
    return (
        is_exam_plan(plan)
        and plan_class(plan) == normalize_class_name(class_name)
        and str(plan.get("考试名称", "") or "").strip() == str(exam_name or "").strip()
    )


def active_plan_for(
    class_name: str, exam_name: str, *, exclude_id: int | None = None
) -> dict[str, Any] | None:
    """同一班级同一次考试只应有一份可启动建议。"""
    for plan in store.rows("improve_plan"):
        if plan.get("status") not in ACTIVE_PLAN_STATUSES:
            continue
        if exclude_id is not None and int(plan.get("id", 0)) == exclude_id:
            continue
        if plan_matches(plan, class_name, exam_name):
            return plan
    return None


EXECUTED_TASK_STATUSES = ("执行中", "已验收")


def executed_plan_ids() -> set[int]:
    """已执行 = 已有诊改任务进入执行/验收；这类建议不再被阈值更正改写。"""
    ids: set[int] = set()
    for task in store.rows("improve_task"):
        if task.get("status") not in EXECUTED_TASK_STATUSES:
            continue
        ref = str(task.get("承接方案", "") or "").strip()
        if not ref.startswith("plan:"):
            continue
        try:
            ids.add(int(ref.split(":", 1)[1]))
        except ValueError:
            continue
    return ids


def is_executed(plan: dict[str, Any]) -> bool:
    try:
        plan_id = int(plan.get("id", 0))
    except (TypeError, ValueError):
        return False
    return plan_id in executed_plan_ids()


def review_block_reason(plan: dict[str, Any]) -> str | None:
    """返回阻止该建议进入复核/启动的原因；None 表示具备审核资格。"""
    if not is_exam_plan(plan):
        return None

    status = plan.get("status", "")
    if status == "已失效":
        return (
            "该建议基于更正前的阈值生成，已失效，不能进入复核；"
            "请等重算后按新建议处理"
        )
    if status == "已驳回":
        return "该建议已被驳回，不能进入复核"

    class_name = plan_class(plan)
    exam_name = str(plan.get("考试名称", "") or "").strip()
    if not class_name:
        return "该建议缺少班级来源，无法确认适用标准"

    sibling = active_plan_for(class_name, exam_name, exclude_id=int(plan.get("id", 0)))
    if sibling is not None:
        return (
            f"同一班级同一次考试已存在可启动建议 #{sibling.get('id')}，"
            "本建议不可重复启动"
        )

    sample = parse_difficulty(plan.get("样本难度系数"))
    threshold = parse_difficulty(plan.get("适用阈值"))
    if sample is None or threshold is None:
        return "该建议缺少生成时的样本或阈值快照，无法核对审核资格"
    if sample <= threshold:
        return (
            f"按建议上的阈值快照，样本{sample:.2f}未高于阈值{threshold:.2f}，"
            "不具备整改依据"
        )
    return None
