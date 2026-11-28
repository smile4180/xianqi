const reminder = require('../../services/reminder');
const { navigate } = require('../../utils/navigation');

Page({
  data: { state: 'idle', message: '', items: [], unreadCount: 0, filter: 'ALL', itemType: '',
    snoozeUntil: '', filters: ['ALL', 'UNREAD', 'SNOOZED', 'RESOLVED'],
    filterLabels: ['当前', '未读', '稍后', '已解决'], types: ['', 'FOOD', 'MEDICINE'],
    typeLabels: ['全部', '食品', '药品'], busyId: 0 },
  onShow() { this.load(); },
  async load() {
    this.setData({ state: 'loading', message: '' });
    try {
      const result = await reminder.list_reminders({ filter: this.data.filter, item_type: this.data.itemType });
      this.setData({ state: 'idle', items: result.items, unreadCount: result.unread_count });
    } catch (error) { this.setData({ state: 'error', message: error.message, items: [] }); }
  },
  pick(e) {
    const { key, source } = e.currentTarget.dataset;
    this.setData({ [key]: this.data[source][Number(e.detail.value)] });
    this.load();
  },
  date(e) { this.setData({ snoozeUntil: e.detail.value }); },
  async action(e) {
    const id = e.currentTarget.dataset.id;
    const action = e.currentTarget.dataset.action;
    if (this.data.busyId) return;
    this.setData({ busyId: id, message: '' });
    try {
      const payload = { action };
      if (action === 'SNOOZE') payload.snooze_until = this.data.snoozeUntil;
      await reminder.process_reminder(id, payload);
      await this.load();
    } catch (error) { this.setData({ state: 'error', message: error.message }); }
    finally { this.setData({ busyId: 0 }); }
  },
  open(e) {
    const target = e.currentTarget.dataset.target;
    if (target.page === 'plan') navigate('plan');
    else navigate('itemDetail', { item_id: target.item_id, item_type: target.item_type });
  },
});
