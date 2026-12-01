const risk = require('../../services/risk');
const { navigate } = require('../../utils/navigation');
const { factorRows, rating } = require('../../utils/risk');

Page({
  data: { state: 'loading', message: '', item: null, factors: [], rating: '' },
  onLoad(options) { this.itemId = options.item_id; },
  onShow() { return this.load(); },
  onUnload() { this.version++; },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    this.setData({ state: 'loading', message: '', item: null });
    try {
      const item = await risk.get_snapshot(this.itemId);
      if (version === this.version) this.setData({ state: 'idle', item, rating: rating(item), factors: factorRows(item) });
    } catch (error) { if (version === this.version) this.setData({ state: 'error', message: error.message }); }
  },
  openBatch() {
    const item = this.data.item;
    if (item) navigate(item.data_state === 'INFO_REQUIRED' ? 'itemForm' : 'itemDetail',
      { item_id: item.item_id, item_type: item.item_type, mode: item.data_state === 'INFO_REQUIRED' ? 'OPEN' : undefined });
  },
});
