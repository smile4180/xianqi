const plan = require('../../services/plan');
const { fieldError } = require('../../utils/stock');

function percent(value) {
  return value === null || value === undefined ? '—' : `${value.toFixed(1)}%`;
}

function isoDate(offsetDays) {
  const day = new Date();
  day.setDate(day.getDate() + offsetDays);
  const month = `${day.getMonth() + 1}`.padStart(2, '0');
  const date = `${day.getDate()}`.padStart(2, '0');
  return `${day.getFullYear()}-${month}-${date}`;
}

function describe(stats) {
  const completion = stats.completion || {};
  const reminder = stats.reminder || {};
  return {
    rangeText: `${stats.range.from} 至 ${stats.range.to}`,
    foodText: `食用 ${stats.food.consumed_quantity} ${stats.food.unit} · 丢弃 ${stats.food.discarded_quantity} ${stats.food.unit}`,
    medicineGroups: stats.medicine.groups || [],
    medicineText: stats.medicine.groups.length
      ? ''
      : '这段时间没有药品领用或丢弃记录',
    completionText: `${completion.completed_quantity || 0}/${completion.total_quantity || 0} 份`,
    completionRate: percent(completion.completion_rate),
    skippedText: `含跳过 ${completion.skipped_quantity || 0} 份`,
    potentialWaste: stats.potential_waste,
    stoppedBatchCount: stats.stopped_batch_count,
    reminderText: `${reminder.total_count || 0} 条，已处理 ${reminder.resolved_count || 0} 条`,
    reminderRate: percent(reminder.resolution_rate),
  };
}

Page({
  data: {
    state: 'idle',
    message: '',
    view: null,
    from: '',
    to: '',
    itemType: '',
    types: [
      { value: '', label: '全部' },
      { value: 'FOOD', label: '食品' },
      { value: 'MEDICINE', label: '药品' },
    ],
  },
  onLoad() {
    this.setData({ from: isoDate(-6), to: isoDate(0) });
  },
  onShow() {
    this.load();
  },
  async load() {
    if (!this.data.from || !this.data.to) return;
    this.setData({ state: 'loading', message: '' });
    try {
      const stats = await plan.get_stats({ from: this.data.from, to: this.data.to, item_type: this.data.itemType });
      this.setData({ state: 'idle', view: describe(stats) });
    } catch (error) {
      this.setData({ state: 'error', message: fieldError(error) });
    }
  },
  onFrom(event) {
    this.setData({ from: event.detail.value });
    this.load();
  },
  onTo(event) {
    this.setData({ to: event.detail.value });
    this.load();
  },
  changeType(event) {
    this.setData({ itemType: event.currentTarget.dataset.type });
    this.load();
  },
});
