"""试卷审核的阈值更正与历史回查接口（仅试卷分析模块使用）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.exam_analysis import ExamAnalysisService

router = APIRouter(prefix="/api/exam_analysis", tags=["试卷审核阈值"])
_SERVICE = ExamAnalysisService()


class ThresholdCorrection(BaseModel):
    class_name: str
    threshold: float


@router.post("/threshold-corrections")
def correct_threshold(payload: ThresholdCorrection) -> dict[str, Any]:
    """更正班级适用阈值，并重算该班尚未执行的建议。"""
    try:
        return _SERVICE.correct_threshold(payload.class_name, payload.threshold)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/plan-history")
def plan_history(class_name: str | None = None) -> dict[str, Any]:
    """回查按当时样本和阈值生成的建议记录。"""
    items = _SERVICE.plan_history(class_name)
    return {"items": items, "total": len(items)}
