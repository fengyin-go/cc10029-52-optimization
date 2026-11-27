import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

export type ThresholdCorrectionResult = {
  ok: boolean
  班级: string
  原阈值: string
  新阈值: string
  已失效建议: { plan_id: number; 考试名称: string; 原适用阈值: string }[]
  重算样本: {
    analysis_id: number
    考试名称: string
    难度系数: string
    原审核结论: string
    重算结论: string
    需要整改: boolean
    原适用阈值: string
    新适用阈值: string
  }[]
  新建议: { plan_id: number; 考试名称: string; 适用阈值: string; 审核结论: string }[]
  说明: string
}

export type PlanHistoryItem = {
  plan_id: number
  考试名称: string
  班级来源: string
  样本难度系数: string
  适用阈值: string
  审核结论: string
  建议状态: string
  接手状态: string
  失效原因: string
  生成时间: string
  失效时间: string
}

export async function correctThreshold(
  className: string,
  threshold: string,
): Promise<ThresholdCorrectionResult> {
  const response = await request('/api/exam_analysis/threshold-corrections', {
    method: 'POST',
    body: JSON.stringify({ class_name: className, threshold: Number(threshold) }),
  })
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.detail ?? '阈值更正失败')
  return payload as ThresholdCorrectionResult
}

export async function loadPlanHistory(className = ''): Promise<PlanHistoryItem[]> {
  const query = className ? `?class_name=${encodeURIComponent(className)}` : ''
  const response = await request(`/api/exam_analysis/plan-history${query}`)
  if (!response.ok) throw new Error('改进建议回查失败')
  const payload = await response.json()
  return payload.items as PlanHistoryItem[]
}
