<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form v-if="meta.key === 'exam_analysis'" class="filter-bar" data-testid="threshold-panel" @submit.prevent="submitCorrection">
      <label class="filter-item">
        <span>班级</span>
        <input v-model="correction.className" data-testid="correction-class" placeholder="如：平行班一组" />
      </label>
      <label class="filter-item">
        <span>更正后阈值</span>
        <input v-model="correction.threshold" data-testid="correction-threshold" placeholder="0~1，如 0.52" />
      </label>
      <button class="btn primary" data-testid="submit-correction" type="submit" :disabled="correcting">
        {{ correcting ? '重算中…' : '更正阈值并重算' }}
      </button>
      <button class="btn ghost" data-testid="load-history" type="button" @click="loadHistory">
        回查改进建议
      </button>
      <span v-if="correctionMessage" class="status-legend" data-testid="correction-message">
        {{ correctionMessage }}
      </span>
    </form>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="meta.key === 'exam_analysis' && historyRows.length" class="modal-backdrop">
      <div class="modal" data-testid="plan-history">
        <h3>改进建议回查（按生成时的样本与阈值）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>建议</th><th>考试</th><th>班级来源</th><th>样本难度</th>
              <th>适用阈值</th><th>建议状态</th><th>接手状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in historyRows" :key="item.plan_id">
              <td>#{{ item.plan_id }}</td>
              <td>{{ item.考试名称 }}</td>
              <td>{{ item.班级来源 }}</td>
              <td>{{ item.样本难度系数 }}</td>
              <td>{{ item.适用阈值 }}</td>
              <td>{{ item.建议状态 }}</td>
              <td>{{ item.接手状态 }}</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn" data-testid="close-history" type="button" @click="historyRows = []">关闭</button>
        </div>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  correctThreshold,
  createEntry,
  downloadEntries,
  listEntries,
  loadPlanHistory,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import type { PlanHistoryItem } from '@/api/backend-service'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const correcting = ref(false)
const correctionMessage = ref('')
const correction = ref({ className: '', threshold: '' })
const historyRows = ref<PlanHistoryItem[]>([])
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

async function submitCorrection() {
  errorMessage.value = ''
  correctionMessage.value = ''
  if (!correction.value.className.trim() || !correction.value.threshold.trim()) {
    errorMessage.value = '请填写班级和更正后的阈值'
    return
  }
  correcting.value = true
  try {
    const result = await correctThreshold(correction.value.className, correction.value.threshold)
    correctionMessage.value = result.说明 || `已按新阈值 ${result.新阈值} 重算`
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '阈值更正失败'
  } finally {
    correcting.value = false
  }
}

async function loadHistory() {
  errorMessage.value = ''
  try {
    historyRows.value = await loadPlanHistory(correction.value.className.trim())
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '改进建议回查失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
