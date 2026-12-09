const plan = require('../../services/plan');
const { categories } = require('../../services/system');
const { fieldError } = require('../../utils/stock');

function percent(value) {
  return value === null || value === undefined ? '暂无数据' : `${value.toFixed(1)}%`;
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
    categoryIndex: 0,
    categoryOptions: [],
    types: [
      { value: '', label: '全部' },
      { value: 'FOOD', label: '食品' },
      { value: 'MEDICINE', label: '药品' },
    ],
  },
  onShow() {
    return this.load();
  },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    const { from, to, itemType, categoryIndex, categoryOptions } = this.data;
    const selected = categoryOptions[categoryIndex];
    this.setData({ state: 'loading', message: '' });
    try {
      const [stats, groups] = await Promise.all([
        plan.get_stats({ from, to, item_type: itemType, category_id: selected && selected.category_id }),
        this.allCategories || categories(),
      ]);
      if (version !== this.version) return;
      this.allCategories = groups;
      const options = [{ category_id: '', category_name: '全部分类' },
        ...groups.filter(group => !itemType || group.item_type === itemType)];
      this.setData({ state: 'idle', from: stats.range.from, to: stats.range.to,
        categoryOptions: options, view: describe(stats) });
    } catch (error) {
      if (version === this.version) this.setData({ state: 'error', message: fieldError(error) });
    }
  },
  onFrom(event) {
    this.setData({ from: event.detail.value });
    return this.load();
  },
  onTo(event) {
    this.setData({ to: event.detail.value });
    return this.load();
  },
  changeType(event) {
    this.setData({ itemType: event.currentTarget.dataset.type, categoryIndex: 0, categoryOptions: [] });
    return this.load();
  },
  onCategory(event) {
    this.setData({ categoryIndex: Number(event.detail.value) });
    return this.load();
  },
});
