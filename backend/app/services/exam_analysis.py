"""试卷分析领域服务：分班审核、按班级阈值形成建议、更正重算与历史回查。

判定规则：
- 每份分析记录用自己的班级适用阈值判定，绝不把不同班级的样本合并后判定；
- 审核时把当时的样本、阈值和审核结论快照到分析记录和自动生成的改进方案；
- 同一班级同一次考试最多只有一份可启动的改进建议；
- 更正班级阈值时，只重算尚未执行的待审核建议，已执行记录保留原快照供回查。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.domain.exam_plans import (
    active_plan_for,
    is_executed,
    is_exam_plan,
    plan_matches,
)
from app.domain.exam_thresholds import (
    EXAM_LOCK,
    correct_class_threshold,
    format_threshold,
    normalize_class_name,
    parse_difficulty,
    threshold_for,
)
from app.services.base import BaseModuleService
from app.store import store


def _timestamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _exam_name(entry: dict[str, Any]) -> str:
    return str(entry.get("考试名称", "") or "").strip()


def _class_label(class_name: Any) -> str:
    return normalize_class_name(class_name) or "未分班"


class ExamAnalysisService(BaseModuleService):
    MODULE = "exam_analysis"
    ENTITY = "分析记录"
    OPERATION_TERM = "审核分析"
    LIST_FIELDS = [
        "考试名称", "任课教师", "班级", "参考人数", "平均得分", "难度系数",
        "区分度", "适用阈值", "审核结论", "分析日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["考试名称", "任课教师", "班级", "参考人数"]
    STATUS_ORDER = ["草稿", "待审核", "审核通过", "已存档"]
    ACTION_RULES = {"审核分析": "审核通过", "退回重填": "草稿", "存档分析": "已存档"}
    NEGATIVE_ACTIONS = []

    # ----- 审核 ---------------------------------------------------------
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """审核分析时按该记录所属班级的阈值判定，并同步生成改进方案待办。"""
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "审核分析":
            if entry.get("status") not in ("待审核", "草稿"):
                return None, f"{self.ENTITY} {entry_id} 当前状态为'{entry.get('status')}'，不可审核"

            with EXAM_LOCK:
                class_name = normalize_class_name(entry.get("班级"))
                threshold = threshold_for(class_name)
                sample = parse_difficulty(entry.get("难度系数"))
                entry["适用阈值"] = format_threshold(threshold)
                # 重新审核时清掉上一次更正留下的重算信息，避免混淆历史快照。
                for stale_field in ("重算阈值", "重算结论", "重算时间"):
                    entry.pop(stale_field, None)

                if sample is None:
                    entry["审核结论"] = "难度系数无效，未形成整改建议"
                else:
                    conclusion, needs_improvement = self._conclusion(
                        class_name, sample, threshold
                    )
                    entry["审核结论"] = conclusion

                result_entry, message = super().run_action(entry_id, action)

                if result_entry and sample is not None and needs_improvement:
                    self._create_exam_plan(
                        entry, sample, threshold, entry["审核结论"]
                    )

            return result_entry, message

        return super().run_action(entry_id, action)

    @staticmethod
    def _conclusion(
        class_name: str, sample: float, threshold: float
    ) -> tuple[str, bool]:
        label = _class_label(class_name)
        if sample > threshold:
            return (
                f"{label}难度系数{sample:.2f}高于本班适用阈值{threshold:.2f}，建议整改",
                True,
            )
        return (
            f"{label}难度系数{sample:.2f}未高于本班适用阈值{threshold:.2f}，无需整改",
            False,
        )

    # ----- 改进方案派发 ------------------------------------------------
    def _create_exam_plan(
        self,
        analysis: dict[str, Any],
        sample: float,
        threshold: float,
        conclusion: str,
    ) -> dict[str, Any] | None:
        """同一班级同一次考试只保留一份可启动建议。"""
        class_name = normalize_class_name(analysis.get("班级"))
        exam_name = _exam_name(analysis)
        existing = active_plan_for(class_name, exam_name)
        if existing is not None:
            return None

        plan_rows = store.rows("improve_plan")
        new_id = max((int(row.get("id", 0)) for row in plan_rows), default=0) + 1
        label = _class_label(class_name)
        plan_rows.append({
            "id": new_id,
            "关联反馈": f"exam:{analysis.get('id')}",
            "考试名称": exam_name,
            "班级来源": label,
            "适用阈值": format_threshold(threshold),
            "样本难度系数": format_threshold(sample),
            "审核结论": conclusion,
            "改进目标": f"将{exam_name}（{label}）难度系数从{sample:.2f}降至{threshold:.2f}以下",
            "改进措施": f"按{label}适用阈值{threshold:.2f}调整教学策略和考核方式",
            "预期产出": "",
            "负责教师": analysis.get("任课教师", ""),
            "启动日期": "",
            "完成期限": "",
            "备注说明": f"由{label}试卷分析审核通过后自动生成，样本取自分析记录#{analysis.get('id')}",
            "status": "待审核",
            "pending": True,
            "abnormal": False,
            "接手状态": "待接手",
            "生成时间": _timestamp(),
        })
        return plan_rows[-1]

    # ----- 阈值更正与重算 ----------------------------------------------
    def correct_threshold(
        self, class_name: str, new_threshold: Any
    ) -> dict[str, Any]:
        """更正某个班级的适用阈值，并重算该班尚未执行的建议。

        处理顺序（全程持有 EXAM_LOCK）：
        1. 更新班级阈值；
        2. 把该班待审核/草稿状态的建议标记为已失效，保留原阈值和样本快照；
        3. 用同一份样本按新阈值重算：仍超标且该班该考试没有审核通过的方案时生成新建议；
        4. 已审核通过/已存档的分析记录不重写原审核结论，只追加重算信息，
           原审核结论与方案快照继续供回查。
        """
        with EXAM_LOCK:
            class_key = normalize_class_name(class_name)
            old_value, new_value = correct_class_threshold(class_key, new_threshold)
            label = _class_label(class_key)
            now = _timestamp()

            # 每个（班级，考试）只取最新一份已审核但未存档的分析作为重算样本，
            # 避免同班多次记录重复派发，也绝不跨班合并样本。
            samples: dict[str, dict[str, Any]] = {}
            for row in store.rows(self.MODULE):
                if normalize_class_name(row.get("班级")) != class_key:
                    continue
                if row.get("status") != "审核通过":
                    continue
                exam_name = _exam_name(row)
                current = samples.get(exam_name)
                if current is None or int(row.get("id", 0)) > int(current.get("id", 0)):
                    samples[exam_name] = row

            invalidated: list[dict[str, Any]] = []
            recalculated: list[dict[str, Any]] = []
            created: list[dict[str, Any]] = []

            for exam_name, analysis in samples.items():
                sample = parse_difficulty(analysis.get("难度系数"))
                if sample is None:
                    continue

                # 1) 尚未审核通过的建议按旧阈值失效，保留快照；已审核通过
                #    （已进入复核）或已执行的建议不动，历史仍按原快照回查。
                for plan in store.rows("improve_plan"):
                    if plan.get("status") not in ("草稿", "待审核"):
                        continue
                    if not plan_matches(plan, class_key, exam_name):
                        continue
                    if is_executed(plan):
                        continue
                    plan["status"] = "已失效"
                    plan["pending"] = False
                    plan["abnormal"] = True
                    plan["接手状态"] = "需按新建议处理"
                    plan["失效原因"] = (
                        f"{label}适用阈值由{format_threshold(old_value)}更正为"
                        f"{format_threshold(new_value)}，原建议基于旧阈值"
                        f"{plan.get('适用阈值', '')}生成，已失效"
                    )
                    plan["失效时间"] = now
                    invalidated.append({
                        "plan_id": plan.get("id"),
                        "考试名称": exam_name,
                        "原适用阈值": plan.get("适用阈值", ""),
                    })

                conclusion, needs_improvement = self._conclusion(
                    class_key, sample, new_value
                )
                analysis["重算阈值"] = format_threshold(new_value)
                analysis["重算结论"] = conclusion
                analysis["重算时间"] = now

                new_plan = None
                has_approved_plan = any(
                    plan.get("status") == "审核通过"
                    and plan_matches(plan, class_key, exam_name)
                    for plan in store.rows("improve_plan")
                )
                if needs_improvement and not has_approved_plan:
                    # 已审核通过的方案视为已执行：不覆盖，也不重复派发。
                    new_plan = self._create_exam_plan(
                        analysis, sample, new_value, conclusion
                    )
                recalculated.append({
                    "analysis_id": analysis.get("id"),
                    "考试名称": exam_name,
                    "难度系数": format_threshold(sample),
                    "原审核结论": analysis.get("审核结论", ""),
                    "重算结论": conclusion,
                    "需要整改": needs_improvement,
                    "已有审核通过的方案": has_approved_plan,
                    "原适用阈值": analysis.get("适用阈值", ""),
                    "新适用阈值": format_threshold(new_value),
                })
                if new_plan is not None:
                    created.append({
                        "plan_id": new_plan["id"],
                        "考试名称": exam_name,
                        "适用阈值": new_plan["适用阈值"],
                        "审核结论": new_plan["审核结论"],
                    })

            return {
                "ok": True,
                "班级": label,
                "原阈值": format_threshold(old_value),
                "新阈值": format_threshold(new_value),
                "已失效建议": invalidated,
                "重算样本": recalculated,
                "新建议": created,
                "说明": self._correction_message(
                    label, old_value, new_value, invalidated, created
                ),
            }

    @staticmethod
    def _correction_message(
        label: str,
        old_value: float,
        new_value: float,
        invalidated: list[dict[str, Any]],
        created: list[dict[str, Any]],
    ) -> str:
        head = (
            f"{label}适用阈值已由{format_threshold(old_value)}更正为"
            f"{format_threshold(new_value)}。"
        )
        if not invalidated:
            return head + "该班没有需要作废的待审核建议。"
        if created:
            return head + (
                f"已接手的旧建议不能进入复核，已按新阈值重算并生成新建议"
                f"（#{'、#'.join(str(item['plan_id']) for item in created)}），请按新建议处理。"
            )
        return head + (
            "已接手的旧建议不能进入复核；按新阈值重算后该班无需整改，不再生成新建议。"
        )

    # ----- 回查 ---------------------------------------------------------
    def plan_history(self, class_name: str | None = None) -> list[dict[str, Any]]:
        """回查自动生成的建议：保留每份建议生成时的样本、阈值和结论。"""
        target = normalize_class_name(class_name) if class_name else None
        history: list[dict[str, Any]] = []
        with EXAM_LOCK:
            plans = [dict(plan) for plan in store.rows("improve_plan")]
        for plan in plans:
            if not is_exam_plan(plan):
                continue
            if target is not None and normalize_class_name(plan.get("班级来源")) != target:
                continue
            history.append({
                "plan_id": plan.get("id"),
                "考试名称": plan.get("考试名称", ""),
                "班级来源": plan.get("班级来源", ""),
                "样本难度系数": plan.get("样本难度系数", ""),
                "适用阈值": plan.get("适用阈值", ""),
                "审核结论": plan.get("审核结论", ""),
                "建议状态": plan.get("status", ""),
                "接手状态": plan.get("接手状态", ""),
                "失效原因": plan.get("失效原因", ""),
                "接手时间": plan.get("接手时间", ""),
                "生成时间": plan.get("生成时间", ""),
                "失效时间": plan.get("失效时间", ""),
            })
        history.sort(key=lambda item: int(item.get("plan_id") or 0))
        return history
