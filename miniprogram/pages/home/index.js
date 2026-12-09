const plan = require('../../services/plan');
const { navigate } = require('../../utils/navigation');
const { fieldError } = require('../../utils/stock');

function percent(value) {
  return value === null || value === undefined ? '—' : `${value.toFixed(1)}%`;
}

function describe(summary) {
  const today = summary.today_plan || { has_plan: false };
  return {
    calculation_date: summary.calculation_date,
    food: summary.food,
    medicine: summary.medicine,
    unread: summary.unread_reminder_count,
    todayPlan: today,
    todayRate: today.has_plan ? percent(today.completion_rate) : '—',
    todaySummary: today.has_plan
      ? `计划 ${today.planned_quantity} 份 · 已完成 ${today.completed_quantity} 份`
      : '今天还没有计划',
  };
}

Page({
  data: {
    state: 'idle',
    message: '',
    view: null,
    entries: [
      { key: 'risk', title: '风险评估', subtitle: '查看管理优先级与原因' },
      { key: 'stats', title: '处理统计', subtitle: '回顾使用、丢弃与计划执行' },
      { key: 'settings', title: '我的设置', subtitle: '提醒偏好与服务连接' },
    ],
  },
  onShow() {
    return this.load();
  },
  async load() {
    this.setData({ state: 'loading', message: '' });
    try {
      const summary = await plan.get_summary();
      this.setData({ state: 'idle', view: describe(summary) });
    } catch (error) {
      this.setData({ state: 'error', message: fieldError(error) });
    }
  },
  goInventory(event) {
    const { group, metric } = event.currentTarget.dataset;
    navigate('inventory', this.data.view[group].detail_query[metric]);
  },
  goReminders() {
    navigate('reminders', { filter: 'UNREAD' });
  },
  goPlan() {
    navigate('plan');
  },
  openPage(event) {
    navigate(event.currentTarget.dataset.route);
  },
});
