"""业务路由汇总：通用资源路由之外，试卷审核另有两个专用端点。"""
from __future__ import annotations

from app.routers import exam_thresholds, resource

# 专用端点必须先注册：/api/exam_analysis/plan-history 与
# 通用路由的 /api/{module}/{entry_id} 同形，晚注册会被动态路径抢走。
ROUTERS = [exam_thresholds, resource]
