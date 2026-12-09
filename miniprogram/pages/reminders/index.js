const reminder = require('../../services/reminder');
const { navigate, takeTabParams } = require('../../utils/navigation');

const typeNames = { EXPIRED: '已过期', INFO: '信息待补充', NEAR: '临期或高优先级',
  LOW_STOCK: '低库存', STOPPED: '停用待处置', PLAN: '计划待办' };
const statusNames = { UNREAD: '未读', READ: '已读', SNOOZED: '稍后提醒', RESOLVED: '已解决' };
function tomorrow(day) {
  const value = new Date(day + 'T00:00:00Z');
  value.setUTCDate(value.getUTCDate() + 1);
  return value.toISOString().slice(0, 10);
}

Page({
  data: { state: 'loading', message: '', items: [], unreadCount: null, counts: [], firstSnoozeDay: '',
    filterIndex: 0, typeIndex: 0, kindIndex: 0, filters: ['ALL', 'UNREAD', 'READ', 'SNOOZED', 'RESOLVED'],
    filterLabels: ['当前', '未读', '已读', '稍后', '已解决'], types: ['', 'FOOD', 'MEDICINE'],
    typeLabels: ['所有物品', '食品', '药品'], kinds: ['', ...Object.keys(typeNames)],
    kindLabels: ['所有原因', ...Object.values(typeNames)], busyId: 0, feedback: '' },
  onShow() {
    this.visible = true;
    const target = takeTabParams('reminders');
    if (target && target.filter === 'UNREAD') {
      this.setData({ filterIndex: this.data.filters.indexOf('UNREAD'), typeIndex: 0, kindIndex: 0, feedback: '' });
    }
    return this.load();
  },
  onHide() { this.visible = false; this.version++; },
  onUnload() { this.onHide(); },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    const d = this.data;
    this.setData({ state: 'loading', message: '', items: [], unreadCount: null, counts: [] });
    try {
      const result = await reminder.list_reminders({ filter: d.filters[d.filterIndex],
        item_type: d.types[d.typeIndex], reminder_type: d.kinds[d.kindIndex] });
      if (version !== this.version) return;
      const firstSnoozeDay = tomorrow(result.calculation_date);
      const items = result.items.map(item => ({ ...item, typeLabel: typeNames[item.reminder_type],
        statusLabel: statusNames[item.status], canSnooze: item.status !== 'RESOLVED' && item.reminder_type !== 'EXPIRED'
          && (!item.due_date || item.due_date >= firstSnoozeDay) }));
      const counts = Object.keys(typeNames).map(key => ({ label: typeNames[key], count: result.counts_by_type[key] }));
      this.setData({ state: 'idle', items, firstSnoozeDay, counts, unreadCount: result.unread_count });
    } catch (error) { if (version === this.version) this.setData({ state: 'error', message: error.message }); }
  },
  pick(e) {
    if (this.data.busyId) return;
    this.setData({ [e.currentTarget.dataset.key]: Number(e.detail.value), feedback: '' });
    return this.load();
  },
  async action(e) {
    const { id, action } = e.currentTarget.dataset;
    if (this.data.busyId || this.data.state !== 'idle') return;
    this.setData({ busyId: id, feedback: '' });
    try {
      const payload = action === 'SNOOZE' ? { action, snooze_until: e.detail.value } : { action };
      await reminder.process_reminder(id, payload);
      if (!this.visible) return;
      this.setData({ feedback: action === 'READ' ? '已标记为已读' : '已设置稍后提醒' });
      await this.load();
    } catch (error) { if (this.visible) this.setData({ feedback: error.message }); }
    finally { this.setData({ busyId: 0 }); }
  },
  async open(e) {
    if (this.data.busyId || this.data.state !== 'idle') return;
    const item = this.data.items.find(row => row.reminder_id === e.currentTarget.dataset.id);
    if (!item || !item.target) return;
    this.setData({ busyId: item.reminder_id, feedback: '' });
    try {
      if (item.status === 'UNREAD' || item.status === 'SNOOZED') {
        const result = await reminder.process_reminder(item.reminder_id, { action: 'READ' });
        if (!this.visible) return;
        const displayed = this.data.items.map(row => row.reminder_id === item.reminder_id
          ? { ...row, status: result.status, statusLabel: statusNames[result.status] } : row);
        this.setData({ items: displayed, unreadCount: result.unread_count });
      }
      const target = item.target;
      if (target.page === 'plan') navigate('plan', {
        plan_id: target.plan_id, entry_id: target.entry_id, item_id: target.item_id,
      });
      else if (item.reminder_type === 'INFO' && item.status !== 'RESOLVED') {
        navigate('itemForm', { item_id: target.item_id, item_type: target.item_type, mode: target.mode || 'OPEN' });
      } else navigate('itemDetail', { item_id: target.item_id, item_type: target.item_type });
    } catch (error) { if (this.visible) this.setData({ feedback: error.message }); }
    finally { this.setData({ busyId: 0 }); }
  },
});
