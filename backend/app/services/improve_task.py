"""诊改任务领域服务：任务分解、认领、执行、验收，含跨模块方案与教研组校验。"""
from __future__ import annotations

from typing import Any

from app.domain.exam_plans import is_exam_plan, plan_class, review_block_reason
from app.domain.exam_thresholds import (
    EXAM_LOCK,
    is_known_class_group,
    normalize_class_name,
)
from app.services.base import BaseModuleService
from app.services.cross_module import check_entity_status


class ImproveTaskService(BaseModuleService):
    MODULE = "improve_task"
    ENTITY = "诊改任务"
    OPERATION_TERM = "认领任务"
    LIST_FIELDS = ["任务描述", "承接方案", "执行人员", "起止日期", "验收标准", "督办人员", "任务权重", "备注说明"]
    REQUIRED_FIELDS = ["任务描述", "承接方案", "执行人员"]
    STATUS_ORDER = ["草稿", "待认领", "执行中", "已验收"]
    ACTION_RULES = {"认领任务": "执行中", "启动执行": "执行中", "申请验收": "已验收"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """创建诊改任务：方案须已审核通过，且执行人员只能接本班适用的建议。"""
        source_plan = str(values.get("承接方案", "") or "").strip()
        executor = str(values.get("执行人员", "") or "").strip()

        if source_plan.startswith("plan:"):
            plan_id_str = source_plan.split(":", 1)[1]
            with EXAM_LOCK:
                plan = check_entity_status(
                    "improve_plan", int(plan_id_str), ["审核通过"],
                    "诊改任务的承接方案"
                )
                if is_exam_plan(plan):
                    block = review_block_reason(plan)
                    if block:
                        raise ValueError(f"诊改任务承接方案不可启动：{block}")
                    self._require_class_executor(plan, executor)

        return super().create_entry(values)

    @staticmethod
    def _require_class_executor(plan: dict[str, Any], executor: str) -> None:
        """教研组只能从适用班级的建议接任务，不能跨班承接。"""
        class_name = plan_class(plan)
        if executor and is_known_class_group(executor):
            if normalize_class_name(executor) != class_name:
                raise ValueError(
                    f"诊改任务承接方案不可启动：建议只适用于{class_name}，"
                    f"教研组「{executor}」不能跨班接任务"
                )

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """执行动作，含状态推进约束。"""
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 认领任务：只能从待认领状态认领
        if action == "认领任务":
            if entry.get("status") not in ("待认领", "草稿"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可认领"

        # 申请验收：必须已在执行中
        if action == "申请验收":
            if entry.get("status") != "执行中":
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，必须先执行再申请验收"

        return super().run_action(entry_id, action)
