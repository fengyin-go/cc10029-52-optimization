"""改进方案领域服务：方案登记、审核、驳回，含跨模块关联反馈与审核资格校验。"""
from __future__ import annotations

from typing import Any

from datetime import datetime

from app.domain.exam_plans import is_exam_plan, review_block_reason
from app.domain.exam_thresholds import EXAM_LOCK
from app.services.base import BaseModuleService
from app.services.cross_module import check_entity_status


class ImprovePlanService(BaseModuleService):
    MODULE = "improve_plan"
    ENTITY = "改进方案"
    OPERATION_TERM = "审核方案"
    LIST_FIELDS = [
        "关联反馈", "考试名称", "班级来源", "适用阈值", "样本难度系数", "审核结论",
        "改进目标", "改进措施", "预期产出", "负责教师", "接手状态", "启动日期",
        "完成期限", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联反馈", "改进目标", "改进措施"]
    STATUS_ORDER = ["草稿", "待审核", "审核通过", "已驳回", "已失效"]
    ACTION_RULES = {
        "审核方案": "审核通过",
        "提交审核": "待审核",
        "驳回方案": "已驳回",
    }
    NEGATIVE_ACTIONS = ["驳回方案"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """创建改进方案：关联反馈必须是已签收的反馈单；考试建议须带班级来源。"""
        feedback_ref = str(values.get("关联反馈", "") or "").strip()

        if feedback_ref.startswith("feedback:"):
            fb_id_str = feedback_ref.split(":", 1)[1]
            try:
                check_entity_status(
                    "feedback", int(fb_id_str), ["已签收", "已办结"],
                    "改进方案的关联反馈"
                )
            except ValueError:
                pass  # 非数字ID不阻止创建

        if feedback_ref.startswith("exam:"):
            # 试卷建议必须由审核动作按班级阈值自动生成，手工登记无法保证
            # 班级来源、样本和阈值是同一次审核的快照。
            raise ValueError(
                "改进方案派发冲突：试卷改进建议由试卷分析审核自动生成，不支持手工登记"
            )

        return super().create_entry(values)

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """执行动作，含业务约束：审核资格按建议自带的班级与阈值快照核对。"""
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 试卷建议的接手/复核与阈值更正共用一把锁：要么按旧建议复核，
        # 要么更正先生效、复核被明确告知等重算后的新建议。
        if is_exam_plan(entry):
            with EXAM_LOCK:
                return self._run_exam_plan_action(entry, action)
        return self._run_plan_action(entry, action)

    def _run_exam_plan_action(
        self, entry: dict[str, Any], action: str
    ) -> tuple[dict[str, Any] | None, str]:
        entry_id = int(entry["id"])
        if action in ("审核方案", "接手方案"):
            # 失效/重复建议先给出具体原因，避免只说“当前状态不可审核”。
            block = review_block_reason(entry)
            if block:
                return None, f"{self.ENTITY} {entry_id} {block}"

        if action == "接手方案":
            if entry.get("status") not in ("待审核", "草稿"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可接手"
            entry["接手状态"] = "已接手"
            entry["接手时间"] = datetime.now().isoformat(timespec="seconds")
            entry["pending"] = True
            return entry, f"{self.ENTITY}已接手，等待复核"

        if action == "审核方案":
            if entry.get("status") not in ("待审核", "草稿"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可审核"
            entry["接手状态"] = "已复核"
            entry["接手时间"] = datetime.now().isoformat(timespec="seconds")

        return self._run_plan_action(entry, action)

    def _run_plan_action(
        self, entry: dict[str, Any], action: str
    ) -> tuple[dict[str, Any] | None, str]:
        entry_id = int(entry["id"])

        if action == "审核方案":
            if entry.get("status") not in ("待审核", "草稿"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可审核"

        if action == "提交审核":
            if entry.get("status") not in ("草稿", "已驳回"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可提交审核"
            if is_exam_plan(entry):
                block = review_block_reason(entry)
                if block:
                    return None, f"{self.ENTITY} {entry_id} {block}"

        if action == "驳回方案":
            if entry.get("status") not in ("待审核", "草稿"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可驳回"

        result, message = super().run_action(entry_id, action)
        if result is not None:
            # 只有草稿/待审核算待办；已失效、已驳回、审核通过都不再以“待办”出现。
            result["pending"] = result.get("status") in ("草稿", "待审核")
        return result, message
