"""试卷审核按班级阈值派发改进方案的业务测试（分班 + 更正两个场景）。"""
from __future__ import annotations

import threading

import pytest

from app.domain.exam_thresholds import reset_threshold_overrides
from app.services.exam_analysis import ExamAnalysisService
from app.services.improve_plan import ImprovePlanService
from app.services.improve_task import ImproveTaskService
from app.store import store


def clear_all() -> None:
    for name in ("exam_analysis", "improve_plan", "improve_task"):
        store.rows(name).clear()
    reset_threshold_overrides()


def exam_plans(class_name: str | None = None) -> list[dict]:
    rows = [
        row for row in store.rows("improve_plan")
        if str(row.get("关联反馈", "")).startswith("exam:")
    ]
    if class_name is not None:
        rows = [row for row in rows if row.get("班级来源") == class_name]
    return rows


class TestClassSpecificDispatch:
    """分班场景：0.54 在两个班分别按 0.50 和 0.60 判定。"""

    def setup_method(self):
        clear_all()
        self.exam_svc = ExamAnalysisService()
        self.plan_svc = ImprovePlanService()

    def _review(self, class_name: str, difficulty: str, exam_name: str = "期中统考"):
        analysis, missing = self.exam_svc.create_entry({
            "考试名称": exam_name,
            "任课教师": "张老师",
            "班级": class_name,
            "参考人数": "48",
            "难度系数": difficulty,
        })
        assert analysis is not None and missing == []
        _, message = self.exam_svc.run_action(analysis["id"], "审核分析")
        return store.find("exam_analysis", analysis["id"]), message

    def test_same_score_above_threshold_in_group_one(self):
        analysis, _ = self._review("平行班一组", "0.54")

        assert analysis["适用阈值"] == "0.50"
        assert "高于本班适用阈值0.50" in analysis["审核结论"]
        plans = exam_plans("平行班一组")
        assert len(plans) == 1
        assert plans[0]["适用阈值"] == "0.50"
        assert plans[0]["样本难度系数"] == "0.54"
        assert plans[0]["审核结论"] == analysis["审核结论"]
        assert plans[0]["status"] == "待审核"

    def test_same_score_below_threshold_in_group_two(self):
        analysis, _ = self._review("平行班二组", "0.54")

        assert analysis["适用阈值"] == "0.60"
        assert "未高于本班适用阈值0.60" in analysis["审核结论"]
        assert exam_plans("平行班二组") == [], "二组0.54低于本组0.60阈值，不应派发建议"
        assert exam_plans("平行班一组") == []

    def test_samples_from_two_classes_are_not_combined(self):
        self._review("平行班一组", "0.54")
        self._review("平行班二组", "0.54")

        # 两份样本各自独立判定，只有一组形成建议。
        assert len(exam_plans()) == 1
        assert exam_plans()[0]["班级来源"] == "平行班一组"

    def test_group_two_plan_with_group_one_threshold_cannot_be_forged(self):
        # 二组0.54低于本组阈值，不允许靠手工填一组阈值造出整改建议。
        analysis, _ = self._review("平行班二组", "0.54")
        with pytest.raises(ValueError, match="不支持手工登记"):
            self.plan_svc.create_entry({
                "关联反馈": f"exam:{analysis['id']}",
                "考试名称": "期中统考",
                "班级来源": "平行班二组",
                "适用阈值": "0.50",
                "样本难度系数": "0.54",
                "审核结论": "误用一组阈值",
                "改进目标": "错误建议",
                "改进措施": "错误措施",
            })
        assert exam_plans("平行班二组") == []

    def test_exam_plan_requires_class_source(self):
        analysis, _ = self._review("平行班一组", "0.54")
        with pytest.raises(ValueError, match="不支持手工登记"):
            self.plan_svc.create_entry({
                "关联反馈": f"exam:{analysis['id']}",
                "改进目标": "缺少班级",
                "改进措施": "缺少班级",
            })

    def test_unregistered_class_falls_back_to_default_threshold(self):
        analysis, _ = self._review("实验班", "0.54")
        assert analysis["适用阈值"] == "0.50"
        assert len(exam_plans()) == 1


class TestThresholdCorrection:
    """更正场景：已接手但未复核的建议失效，重算后按新建议处理。"""

    def setup_method(self):
        clear_all()
        self.exam_svc = ExamAnalysisService()
        self.plan_svc = ImprovePlanService()
        self.task_svc = ImproveTaskService()
        analysis, _ = self.exam_svc.create_entry({
            "考试名称": "期中统考",
            "任课教师": "张老师",
            "班级": "平行班一组",
            "参考人数": "48",
            "难度系数": "0.54",
        })
        self.exam_svc.run_action(analysis["id"], "审核分析")
        self.plan = exam_plans("平行班一组")[0]
        # 工作人员先接手建议，但还没进入复核。
        self.plan_svc.run_action(self.plan["id"], "接手方案")
        assert self.plan["接手状态"] == "已接手"
        assert self.plan["status"] == "待审核"

    def test_correction_invalidates_taken_over_review(self):
        report = self.exam_svc.correct_threshold("平行班一组", 0.60)

        assert self.plan["status"] == "已失效"
        assert self.plan["pending"] is False
        assert self.plan["接手状态"] == "需按新建议处理"
        assert "已失效" in self.plan["失效原因"]
        assert report["已失效建议"][0]["plan_id"] == self.plan["id"]

        result, message = self.plan_svc.run_action(self.plan["id"], "审核方案")
        assert result is None
        assert "等重算后按新建议处理" in message
        active = [p for p in exam_plans() if p["status"] in ("草稿", "待审核")]
        assert active == [], "新阈值0.60下0.54无需整改，不应产生新建议"

    def test_correction_keeps_still_exceeded_sample_and_reissues_plan(self):
        report = self.exam_svc.correct_threshold("平行班一组", 0.52)

        assert self.plan["status"] == "已失效"
        new_plans = [p for p in exam_plans() if p["status"] != "已失效"]
        assert len(new_plans) == 1
        fresh = new_plans[0]
        assert report["新建议"][0]["plan_id"] == fresh["id"]
        assert fresh["适用阈值"] == "0.52"
        assert fresh["样本难度系数"] == "0.54"
        assert fresh["status"] == "待审核"

        # 新建议可进入复核，旧建议不可。
        result, _ = self.plan_svc.run_action(fresh["id"], "审核方案")
        assert result is not None
        assert result["status"] == "审核通过"
        old_result, _ = self.plan_svc.run_action(self.plan["id"], "审核方案")
        assert old_result is None

    def test_executed_plan_keeps_snapshot_for_history(self):
        self.plan_svc.run_action(self.plan["id"], "审核方案")
        task, _ = self.task_svc.create_entry({
            "任务描述": "调整一组教学策略",
            "承接方案": f"plan:{self.plan['id']}",
            "执行人员": "平行班一组",
        })
        self.task_svc.run_action(task["id"], "认领任务")

        self.exam_svc.correct_threshold("平行班一组", 0.52)

        # 已执行记录不被更正改写，仍按当时的样本/阈值回查。
        assert self.plan["status"] == "审核通过"
        assert self.plan["适用阈值"] == "0.50"
        assert self.plan["审核结论"] == "平行班一组难度系数0.54高于本班适用阈值0.50，建议整改"
        history = self.exam_svc.plan_history("平行班一组")
        assert [item["plan_id"] for item in history] == [self.plan["id"]]
        assert history[0]["适用阈值"] == "0.50"
        assert history[0]["样本难度系数"] == "0.54"

    def test_new_analysis_uses_corrected_threshold(self):
        self.exam_svc.correct_threshold("平行班二组", 0.50)
        analysis, _ = self.exam_svc.create_entry({
            "考试名称": "月考",
            "任课教师": "吴老师",
            "班级": "平行班二组",
            "参考人数": "46",
            "难度系数": "0.54",
        })
        self.exam_svc.run_action(analysis["id"], "审核分析")

        assert analysis["适用阈值"] == "0.50"
        assert len([p for p in exam_plans("平行班二组") if p["status"] != "已失效"]) == 1

    def test_invalid_correction_is_rejected(self):
        with pytest.raises(ValueError, match="0~1"):
            self.exam_svc.correct_threshold("平行班一组", 1.5)
        with pytest.raises(ValueError, match="0~1"):
            self.exam_svc.correct_threshold("平行班一组", "abc")
        with pytest.raises(ValueError, match="班级"):
            self.exam_svc.correct_threshold("", 0.5)

    def test_concurrent_correction_and_pending_review_stay_consistent(self):
        """并发更正与处理待审核建议：结果只能落在一致的两种状态之一。"""
        barrier = threading.Barrier(2)
        outcomes: dict[str, object] = {}

        def correct() -> None:
            barrier.wait()
            outcomes["correction"] = self.exam_svc.correct_threshold("平行班一组", 0.52)

        def review() -> None:
            barrier.wait()
            outcomes["review"] = self.plan_svc.run_action(self.plan["id"], "审核方案")

        threads = [threading.Thread(target=correct), threading.Thread(target=review)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        active = [p for p in exam_plans("平行班一组") if p["status"] in ("草稿", "待审核", "审核通过")]
        assert len(active) <= 1, "同一班同一次考试只能有一份可启动建议"
        assert outcomes["correction"]["ok"] is True
        review_entry, _ = outcomes["review"]
        if review_entry is not None:
            # 复核先拿到锁：建议保持审核通过，更正不改写执行记录。
            assert self.plan["status"] == "审核通过"
            assert active == [self.plan]
        else:
            # 更正先拿到锁：旧建议失效，按新阈值重算并给出新建议。
            assert self.plan["status"] == "已失效"
            assert len(active) == 1 and active[0]["适用阈值"] == "0.52"
            assert active[0]["status"] == "待审核"


class TestTaskTakeover:
    """后续任务：教研组只能从适用班级的建议接任务。"""

    def setup_method(self):
        clear_all()
        self.exam_svc = ExamAnalysisService()
        self.plan_svc = ImprovePlanService()
        self.task_svc = ImproveTaskService()
        analysis, _ = self.exam_svc.create_entry({
            "考试名称": "期中统考",
            "任课教师": "张老师",
            "班级": "平行班一组",
            "参考人数": "48",
            "难度系数": "0.54",
        })
        self.exam_svc.run_action(analysis["id"], "审核分析")
        self.plan = exam_plans("平行班一组")[0]
        self.plan_svc.run_action(self.plan["id"], "审核方案")

    def test_same_class_group_can_take_task(self):
        task, missing = self.task_svc.create_entry({
            "任务描述": "一组难度整改",
            "承接方案": f"plan:{self.plan['id']}",
            "执行人员": "平行班一组",
        })
        assert task is not None and missing == []
        self.task_svc.run_action(task["id"], "认领任务")
        assert task["status"] == "执行中"

    def test_other_class_group_cannot_take_task(self):
        with pytest.raises(ValueError, match="不能跨班接任务"):
            self.task_svc.create_entry({
                "任务描述": "二组替一组整改",
                "承接方案": f"plan:{self.plan['id']}",
                "执行人员": "平行班二组",
            })

    def test_teacher_executor_is_not_treated_as_class_group(self):
        task, missing = self.task_svc.create_entry({
            "任务描述": "任课教师执行",
            "承接方案": f"plan:{self.plan['id']}",
            "执行人员": "张老师",
        })
        assert task is not None and missing == []

    def test_invalidated_plan_cannot_be_taken_as_task(self):
        # 复核前更正阈值：建议失效，不能再承接任务。
        self.plan["status"] = "待审核"
        self.plan["pending"] = True
        self.plan["接手状态"] = "已接手"
        self.exam_svc.correct_threshold("平行班一组", 0.60)
        assert self.plan["status"] == "已失效"
        with pytest.raises(ValueError, match="已失效"):
            self.task_svc.create_entry({
                "任务描述": "基于失效建议的任务",
                "承接方案": f"plan:{self.plan['id']}",
                "执行人员": "平行班一组",
            })
