const risk = require('../../services/risk');
const { navigate } = require('../../utils/navigation');
const { rating } = require('../../utils/risk');

Page({
  data: { state: 'loading', message: '', items: [], typeIndex: 0, levelIndex: 0, name: '', location: '',
    types: ['', 'FOOD', 'MEDICINE'], typeLabels: ['全部', '食品', '药品'],
    levels: ['', '正常', '关注', '预警', '紧急'], levelLabels: ['全部', '正常', '关注', '预警', '紧急'] },
  onShow() { return this.load(); },
  onUnload() { this.version++; },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    const d = this.data;
    this.setData({ state: 'loading', message: '', items: [] });
    try {
      const list = await risk.list_snapshots({ item_type: d.types[d.typeIndex], level: d.levels[d.levelIndex],
        name: d.name, storage_location: d.location });
      if (version === this.version) this.setData({ state: 'idle', items: list.map(item => ({ ...item, rating: rating(item) })) });
    } catch (error) {
      if (version === this.version) this.setData({ state: 'error', message: error.message });
    }
  },
  input(e) { this.setData({ [e.currentTarget.dataset.key]: e.detail.value }); },
  pick(e) {
    this.setData({ [e.currentTarget.dataset.key]: Number(e.detail.value) });
    return this.load();
  },
  reset() {
    this.setData({ typeIndex: 0, levelIndex: 0, name: '', location: '' });
    return this.load();
  },
  detail(e) { navigate('riskDetail', { item_id: e.currentTarget.dataset.id }); },
  openConfig() { navigate('riskConfig'); },
});
