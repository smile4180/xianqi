const plan = require('../../services/plan');
const { categories, health } = require('../../services/system');
const { takeTabParams } = require('../../utils/navigation');
const { fieldError, labels } = require('../../utils/stock');

const STATUS_TEXT = { PENDING: '待完成', COMPLETED: '已完成', SKIPPED: '已跳过' };

function percent(value) {
  return value === null || value === undefined ? '—' : `${value.toFixed(1)}%`;
}

function describeEntry(entry) {
  return Object.assign({}, entry, {
    statusText: STATUS_TEXT[entry.entry_status] || entry.entry_status,
    // 批次可能在计划生成后停用或归档，处理按钮只对“当前计划里的待完成项”开放。
    canAction: entry.entry_status === 'PENDING',
    expiryText: entry.effective_expiry || '待确认',
    levelText: entry.level ? labels[entry.level] || entry.level : '',
  });
}

function describePlan(plan_) {
  if (!plan_) return null;
  return Object.assign({}, plan_, {
    days: plan_.days.map((day) => Object.assign({}, day, { entries: day.entries.map(describeEntry) })),
    progressText: `已完成 ${plan_.progress.completed_quantity}/${plan_.progress.total_quantity} 份`,
    progressRate: percent(plan_.progress.completion_rate),
    unassignedText: (plan_.unassigned_details || []).map((item) => `${item.item_id} 号批次 ${item.quantity} 份：${item.reason}`),
  });
}

Page({
  data: {
    state: 'loading',
    message: '',
    view: null,
    startDate: '',
    capacity: '2',
    replaceCurrent: false,
    foodCategories: [],
    categoryIndex: 0,
    location: '',
    reminderTarget: null,
    selectedEntryId: 0,
    targetMessage: '',
    busy: false,
    adjusting: 0,
    adjustDate: '',
    adjustQuantity: '',
  },
  onShow() {
    this.setData({ reminderTarget: takeTabParams('plan'), selectedEntryId: 0, targetMessage: '' });
    return this.load();
  },
  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh());
  },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    this.setData({ state: 'loading', message: '' });
    try {
      const [current, day, groups] = await Promise.all([
        plan.get_current_plan(),
        this.data.startDate || health().then(result => result.calculation_date),
        this.data.foodCategories.length ? this.data.foodCategories :
          categories({ item_type: 'FOOD' }).then(rows => [{ category_id: '', category_name: '全部食品' }, ...rows]),
      ]);
      if (version !== this.version) return;
      const target = this.data.reminderTarget;
      const selected = target && current && target.plan_id === current.plan_id &&
        current.entries.find(row => row.entry_id === target.entry_id && row.item_id === target.item_id);
      this.setData({
        state: 'idle',
        view: describePlan(current),
        startDate: this.data.startDate || day,
        foodCategories: groups,
        selectedEntryId: selected ? selected.entry_id : 0,
        targetMessage: target && !selected ? '这条提醒关联的计划项已移出当前计划。' : '',
      }, () => {
        if (selected) wx.pageScrollTo({ selector: '#plan-entry-' + selected.entry_id, duration: 250 });
      });
    } catch (error) {
      if (version === this.version) this.setData({ state: 'error', message: fieldError(error) });
    }
  },
  onStartDate(event) {
    this.setData({ startDate: event.detail.value });
  },
  onCapacity(event) {
    this.setData({ capacity: event.detail.value });
  },
  onCategory(event) {
    this.setData({ categoryIndex: Number(event.detail.value) });
  },
  onLocation(event) {
    this.setData({ location: event.detail.value });
  },
  onReplace(event) {
    this.setData({ replaceCurrent: event.detail.value });
  },
  async generate() {
    if (this.data.busy || this.data.state !== 'idle') return;
    this.setData({ busy: true });
    try {
      const group = this.data.foodCategories[this.data.categoryIndex];
      const scope = {};
      if (group.category_id) scope.category_id = group.category_id;
      if (this.data.location.trim()) scope.storage_location = this.data.location.trim();
      const data = await plan.generate_plan({
        start_date: this.data.startDate,
        daily_capacity: Number(this.data.capacity),
        replace_current: this.data.replaceCurrent,
        scope,
      });
      if (data.plan) {
        this.setData({ view: describePlan(data.plan), selectedEntryId: 0, targetMessage: '',
          reminderTarget: null, adjusting: 0 });
      }
      this.setData({ busy: false, replaceCurrent: false });
      wx.showToast({ title: data.message, icon: data.plan ? 'success' : 'none' });
    } catch (error) {
      this.setData({ busy: false });
      // 已有当前计划时后端返回 409 + field=replace_current：先让用户确认，再带 replace_current 重试。
      if (error.field === 'replace_current') {
        const result = await this.confirm('替换当前计划', '已存在当前计划，替换后旧计划转为历史记录，仍可查询。');
        if (result) {
          this.setData({ replaceCurrent: true });
          await this.generate();
        }
        return;
      }
      wx.showToast({ title: fieldError(error), icon: 'none' });
    }
  },
  confirm(title, content) {
    return new Promise((resolve) => {
      wx.showModal({ title, content, success: (res) => resolve(res.confirm), fail: () => resolve(false) });
    });
  },
  async complete(event) {
    const entry = event.currentTarget.dataset.entry;
    if (!(await this.confirm('完成处理', `确认已处理 ${entry.quantity} ${entry.display_unit}「${entry.name}」？`))) return;
    await this.submit(entry.entry_id, { action: 'COMPLETE' });
  },
  async skip(event) {
    const entry = event.currentTarget.dataset.entry;
    const reason = await new Promise((resolve) => {
      wx.showModal({
        title: '跳过这一项',
        editable: true,
        placeholderText: '跳过原因（可不填）',
        success: (res) => resolve(res.confirm ? res.content || '' : null),
        fail: () => resolve(null),
      });
    });
    if (reason === null) return;
    await this.submit(entry.entry_id, { action: 'SKIP', reason });
  },
  openAdjust(event) {
    const entry = event.currentTarget.dataset.entry;
    this.setData({ adjusting: entry.entry_id, adjustDate: entry.plan_date, adjustQuantity: `${entry.quantity}` });
  },
  closeAdjust() {
    this.setData({ adjusting: 0 });
  },
  onAdjustDate(event) {
    this.setData({ adjustDate: event.detail.value });
  },
  onAdjustQuantity(event) {
    this.setData({ adjustQuantity: event.detail.value });
  },
  async submitAdjust(event) {
    const entry = event.currentTarget.dataset.entry;
    await this.submit(entry.entry_id, {
      action: 'ADJUST',
      new_date: this.data.adjustDate,
      new_quantity: Number(this.data.adjustQuantity),
    });
  },
  async submit(entryId, payload) {
    if (this.data.busy) return;
    this.setData({ busy: true });
    try {
      const data = await plan.process_entry(entryId, payload);
      this.setData({ busy: false, adjusting: 0 });
      const notes = [];
      if (data.already_completed) notes.push('这一项此前已完成，未重复扣减库存');
      if (data.refresh_completed === false) notes.push('风险与提醒刷新未完成，稍后可重试');
      wx.showToast({ title: notes.length ? notes[0] : '已更新', icon: 'none' });
      await this.load();
    } catch (error) {
      this.setData({ busy: false });
      wx.showToast({ title: fieldError(error), icon: 'none' });
    }
  },
  async reschedule() {
    if (!this.data.view || this.data.busy) return;
    if (!(await this.confirm('按余量重排', '已完成的项保留，其余按当前库存重新安排到今天之后的可用日。'))) return;
    this.setData({ busy: true });
    try {
      const data = await plan.reschedule_plan(this.data.view.plan_id);
      this.setData({ busy: false, view: describePlan(data.plan), reminderTarget: null,
        selectedEntryId: 0, targetMessage: '', adjusting: 0 });
      wx.showToast({ title: data.message, icon: 'none' });
    } catch (error) {
      this.setData({ busy: false });
      wx.showToast({ title: fieldError(error), icon: 'none' });
    }
  },
});
