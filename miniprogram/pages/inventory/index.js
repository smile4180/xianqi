const { api, describe } = require('../../utils/stock');
const { categories } = require('../../services/system');
const { navigate, takeTabParams } = require('../../utils/navigation');

function blankFilters() {
  return { name: '', storage_location: '', category_id: '', dosage_form: '', opened: '', level: '', date_state: '', stock_status: '' };
}
Page({
  data: {
    itemType: 'FOOD', filters: blankFilters(), advanced: false, items: [], categories: [],
    categoryText: '全部分类', state: 'idle', message: '', statusText: '', dateText: '',
    levels: ['', '正常', '关注', '预警', '紧急'], levelLabels: ['全部', '正常', '关注', '预警', '紧急'], openedValues: ['', 'false', 'true'],
    dates: ['', 'NORMAL', 'NEAR', 'EXPIRED', 'INFO_REQUIRED'], states: ['', 'ACTIVE', 'STOPPED', 'ARCHIVED'],
    openedLabels: ['全部', '未开封', '已开封'], dateLabels: ['全部', '未临期', '临期', '已过期', '期限待确认'],
    stockLabels: ['全部', '在库', '已停用', '已归档'],
  },
  onShow() {
    const target = takeTabParams('inventory');
    if (target) {
      const { item_type, ...conditions } = target;
      const filters = { ...blankFilters(), ...conditions };
      this.setData({ itemType: item_type, filters, advanced: true, categoryText: '全部分类',
        statusText: this.data.stockLabels[this.data.states.indexOf(filters.stock_status)],
        dateText: this.data.dateLabels[this.data.dates.indexOf(filters.date_state)] });
    }
    return this.load();
  },
  onUnload() { this.version++; },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    const kind = this.data.itemType;
    this.setData({ state: 'loading', message: '', items: [] });
    try {
      const [list, groups] = await Promise.all([api(kind).list_items(this.data.filters), categories({ item_type: kind })]);
      if (version !== this.version) return;
      this.setData({ state: 'idle', items: list.map(describe),
        categories: [{ category_name: '全部分类', category_id: '' }].concat(groups) });
    } catch (e) {
      if (version === this.version) this.setData({ state: 'error', message: e.message });
    }
  },
  changeType(e) {
    this.setData({ itemType: e.currentTarget.dataset.type, filters: blankFilters(), categoryText: '全部分类', categories: [], statusText: '', dateText: '' });
    this.load();
  },
  toggleFilters() { this.setData({ advanced: !this.data.advanced }); },
  input(e) { this.setData({ ['filters.' + e.currentTarget.dataset.key]: e.detail.value }); },
  pick(e) {
    const { key, source } = e.currentTarget.dataset;
    let value = this.data[source][Number(e.detail.value)];
    if (key === 'stock_status') this.setData({ statusText: this.data.stockLabels[e.detail.value] });
    if (key === 'date_state') this.setData({ dateText: this.data.dateLabels[e.detail.value] });
    if (key === 'category_id') {
      this.setData({ categoryText: value.category_name });
      value = value.category_id;
    }
    this.setData({ ['filters.' + key]: value });
    this.load();
  },
  reset() { this.setData({ filters: blankFilters(), categoryText: '全部分类', statusText: '', dateText: '' }); this.load(); },
  create() { navigate('itemForm', { item_type: this.data.itemType }); },
  detail(e) { navigate('itemDetail', { item_type: this.data.itemType, item_id: e.currentTarget.dataset.id }); },
});
