const risk = require('../../services/risk');
const { navigate } = require('../../utils/navigation');

Page({
  data: { state: 'idle', message: '', items: [], itemType: '', level: '', name: '',
    types: ['', 'FOOD', 'MEDICINE'], typeLabels: ['全部', '食品', '药品'],
    levels: ['', '正常', '关注', '预警', '紧急'] },
  onShow() { this.load(); },
  onUnload() { this.version = (this.version || 0) + 1; },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    this.setData({ state: 'loading', message: '' });
    try {
      const items = await risk.list_snapshots({ item_type: this.data.itemType, level: this.data.level, name: this.data.name });
      if (version === this.version) this.setData({ state: 'idle', items });
    } catch (error) {
      if (version === this.version) this.setData({ state: 'error', message: error.message, items: [] });
    }
  },
  inputName(e) { this.setData({ name: e.detail.value }); },
  pick(e) {
    const { key, source } = e.currentTarget.dataset;
    this.setData({ [key]: this.data[source][Number(e.detail.value)] });
    this.load();
  },
  detail(e) { navigate('riskDetail', { item_id: e.currentTarget.dataset.id }); },
  openConfig() { navigate('riskConfig'); },
});
