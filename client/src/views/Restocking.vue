<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budgetTitle') }}</h3>
          <span class="budget-display">{{ money(budget) }}</span>
        </div>
        <div class="budget-controls">
          <input
            type="range"
            class="budget-slider"
            min="0"
            :max="maxBudgetDisplay"
            :step="budgetStep"
            v-model.number="budgetModel"
            :aria-label="t('restocking.budgetSlider')"
          />
          <input
            type="number"
            class="budget-number"
            min="0"
            :max="maxBudgetDisplay"
            :step="budgetStep"
            v-model.number="budgetModel"
            :aria-label="t('restocking.budgetInput')"
          />
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.budgetLabel') }}</div>
          <div class="stat-value">{{ money(budget) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.plannedSpend') }}</div>
          <div class="stat-value">{{ money(plan.total_cost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ money(plan.remaining_budget) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.items') }}</div>
          <div class="stat-value">{{ plan.items.length }}</div>
        </div>
      </div>

      <div v-if="orderError" class="error">{{ orderError }}</div>

      <div v-if="placedOrder" class="card confirmation">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.orderPlaced') }}</h3>
        </div>
        <dl class="confirmation-details">
          <div>
            <dt>{{ t('restocking.orderNumber') }}</dt>
            <dd>{{ placedOrder.order_number }}</dd>
          </div>
          <div>
            <dt>{{ t('restocking.orderTotal') }}</dt>
            <dd>{{ money(placedOrder.total_value) }}</dd>
          </div>
          <div>
            <dt>{{ t('restocking.leadTime') }}</dt>
            <dd>{{ t('restocking.days', { count: placedOrder.lead_time_days }) }}</dd>
          </div>
          <div>
            <dt>{{ t('restocking.expectedDelivery') }}</dt>
            <dd>{{ formatDate(placedOrder.expected_delivery) }}</dd>
          </div>
        </dl>
        <router-link to="/orders" class="confirmation-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">
            {{ t('restocking.recommendations') }} ({{ plan.items.length }})
            <span v-if="refreshing" class="updating">{{ t('restocking.updating') }}</span>
          </h3>
          <button
            type="button"
            class="btn-primary"
            :disabled="!canPlaceOrder"
            @click="placeOrder"
          >
            {{ placing ? t('restocking.placingOrder') : t('restocking.placeOrder') }}
          </button>
        </div>
        <div v-if="fetchError" class="error">{{ fetchError }}</div>
        <div v-else-if="plan.items.length === 0" class="empty-state">{{ t('restocking.noItems') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.sku') }}</th>
                <th>{{ t('restocking.item') }}</th>
                <th>{{ t('restocking.trend') }}</th>
                <th class="num">{{ t('restocking.demandGap') }}</th>
                <th class="num">{{ t('restocking.quantity') }}</th>
                <th class="num">{{ t('restocking.unitCost') }}</th>
                <th class="num">{{ t('restocking.lineTotal') }}</th>
                <th class="num">{{ t('restocking.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in plan.items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ translateProductName(item.item_name) }}</td>
                <td>
                  <span :class="['badge', trendClass(item.trend)]">{{ trendLabel(item.trend) }}</span>
                </td>
                <td class="num">{{ item.demand_gap.toLocaleString() }}</td>
                <td class="num">
                  {{ item.quantity.toLocaleString() }}
                  <span v-if="item.partial" class="badge warning partial-badge">{{ t('restocking.partial') }}</span>
                </td>
                <td class="num">{{ moneyDetailed(item.unit_cost) }}</td>
                <td class="num"><strong>{{ moneyDetailed(item.line_total) }}</strong></td>
                <td class="num">{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals, convertAmount } from '../utils/currency'

// Large budget used once to learn max_budget (cost of restocking every gap)
const DISCOVERY_BUDGET = 1e9
const DEBOUNCE_MS = 300

export default {
  name: 'Restocking',
  setup() {
    const { t, currentLocale, currentCurrency, translateProductName } = useI18n()

    const loading = ref(true)
    const refreshing = ref(false)
    // Full-page error: initial load failure only
    const error = ref(null)
    // Inline error for later plan fetches; keeps the controls mounted so the user can retry
    const fetchError = ref(null)
    const orderError = ref(null)
    const placing = ref(false)
    const placedOrder = ref(null)

    // maxBudget and budget are always USD (API currency), regardless of display currency
    const maxBudget = ref(0)
    const budget = ref(0)
    const plan = ref({ total_cost: 0, remaining_budget: 0, items: [] })

    const money = (amount) => formatCurrency(Number(amount) || 0, currentCurrency.value)

    const moneyDetailed = (amount) =>
      formatCurrencyWithDecimals(Number(amount) || 0, currentCurrency.value, 2)

    // Display-currency units per 1 USD (1 for USD, the JPY rate for JPY)
    const rate = computed(() => convertAmount(1, currentCurrency.value))
    const budgetStep = computed(() => (currentCurrency.value === 'JPY' ? 10000 : 100))
    const maxBudgetDisplay = computed(() => convertAmount(maxBudget.value, currentCurrency.value))

    // Shared by slider and number input. The model is in display currency; the
    // underlying budget stays USD so switching locale does not change the plan.
    // Clamps to [0, maxBudget] and tolerates empty input.
    const budgetModel = computed({
      get: () => convertAmount(budget.value, currentCurrency.value),
      set: (value) => {
        const n = Number(value)
        const usd = Number.isFinite(n) ? n / rate.value : 0
        budget.value = Math.min(Math.max(usd, 0), maxBudget.value)
      }
    })

    // Guards against out-of-order responses overwriting newer results
    let requestSeq = 0
    let debounceTimer = null
    let ready = false
    // Reactive flag so the order button is disabled while a budget change awaits its fetch
    const debouncing = ref(false)

    // Returns true on success; failures are shown inline and the stale plan is cleared
    const fetchPlan = async () => {
      const seq = ++requestSeq
      debouncing.value = false
      refreshing.value = true
      try {
        const data = await api.getRestockRecommendations(budget.value)
        if (seq !== requestSeq) return true
        plan.value = data
        fetchError.value = null
        return true
      } catch (err) {
        if (seq !== requestSeq) return true
        // Clear the stale plan so Place Order cannot submit outdated items
        plan.value = { total_cost: 0, remaining_budget: 0, items: [] }
        fetchError.value = t('restocking.loadFailed')
        console.error('Restocking load error:', err)
        return false
      } finally {
        if (seq === requestSeq) refreshing.value = false
      }
    }

    const init = async () => {
      try {
        const discovery = await api.getRestockRecommendations(DISCOVERY_BUDGET)
        maxBudget.value = discovery.max_budget
        // Default to half of max, rounded to the slider step of 100
        budget.value = Math.round((discovery.max_budget * 0.5) / 100) * 100
        if (!(await fetchPlan())) {
          // Initial load failed: fall back to the full-page error
          error.value = t('restocking.loadFailed')
        }
      } catch (err) {
        error.value = t('restocking.loadFailed')
        console.error('Restocking load error:', err)
      } finally {
        loading.value = false
        // Let the initial budget assignment flush before enabling the watcher
        await nextTick()
        ready = true
      }
    }

    watch(budget, () => {
      if (!ready) return
      placedOrder.value = null
      clearTimeout(debounceTimer)
      debouncing.value = true
      debounceTimer = setTimeout(fetchPlan, DEBOUNCE_MS)
    })

    // Disabled while debouncing too, so the order never uses stale recommendations
    const canPlaceOrder = computed(() =>
      plan.value.items.length > 0 && !fetchError.value && !placedOrder.value && !placing.value && !refreshing.value && !debouncing.value
    )

    const placeOrder = async () => {
      // No-op on double-click, while placing, or once an order is placed
      if (!canPlaceOrder.value || placing.value || placedOrder.value) return
      placing.value = true
      orderError.value = null
      try {
        placedOrder.value = await api.placeRestockOrder({
          budget: budget.value,
          items: plan.value.items.map(i => ({ item_sku: i.item_sku, quantity: i.quantity }))
        })
      } catch (err) {
        orderError.value = err.response?.data?.detail || t('restocking.orderFailed')
      } finally {
        placing.value = false
      }
    }

    const trendClass = (trend) => (['increasing', 'decreasing'].includes(trend) ? trend : 'stable')
    const trendLabel = (trend) => {
      const key = `trends.${trend}`
      const label = t(key)
      return label === key ? trend : label
    }

    const formatDate = (dateString) => {
      const date = new Date(dateString)
      if (isNaN(date.getTime())) return '-'
      return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
        year: 'numeric', month: 'short', day: 'numeric'
      })
    }

    onMounted(init)
    onBeforeUnmount(() => clearTimeout(debounceTimer))

    return {
      t, loading, refreshing, error, fetchError, orderError, placing, placedOrder,
      maxBudget, maxBudgetDisplay, budgetStep, budget, budgetModel, plan, money, moneyDetailed, canPlaceOrder, placeOrder,
      trendClass, trendLabel, formatDate, translateProductName
    }
  }
}
</script>

<style scoped>
.budget-display {
  font-size: 1.25rem;
  font-weight: 600;
  color: #0f172a;
}

.budget-controls {
  display: flex;
  align-items: center;
  gap: 1rem;
  padding: 0.5rem 0 1rem;
}

.budget-slider {
  flex: 1;
  height: 6px;
  appearance: none;
  background: #e2e8f0;
  border-radius: 3px;
  outline: none;
}

.budget-slider::-webkit-slider-thumb {
  appearance: none;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #2563eb;
  border: 2px solid white;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.3);
  cursor: pointer;
}

.budget-slider::-moz-range-thumb {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #2563eb;
  border: 2px solid white;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.3);
  cursor: pointer;
}

.budget-number {
  width: 140px;
  padding: 0.5rem 0.75rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  color: #0f172a;
  font-size: 0.875rem;
}

.budget-number:focus,
.budget-slider:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 2px;
}

.btn-primary {
  background: #2563eb;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1rem;
  font-size: 0.875rem;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.2s;
}

.btn-primary:hover:not(:disabled) {
  background: #1d4ed8;
}

.btn-primary:disabled {
  background: #94a3b8;
  cursor: not-allowed;
}

.num {
  text-align: right;
}

.partial-badge {
  margin-left: 0.5rem;
  font-size: 0.688rem;
}

.updating {
  margin-left: 0.75rem;
  font-size: 0.813rem;
  font-weight: 400;
  color: #64748b;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

.confirmation {
  border-color: #2563eb;
}

.confirmation-details {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 1rem;
  margin: 0 0 1rem;
}

.confirmation-details dt {
  font-size: 0.75rem;
  color: #64748b;
  text-transform: uppercase;
}

.confirmation-details dd {
  margin: 0.25rem 0 0;
  font-weight: 600;
  color: #0f172a;
}

.confirmation-link {
  color: #2563eb;
  font-weight: 500;
  text-decoration: none;
}

.confirmation-link:hover {
  text-decoration: underline;
}
</style>
