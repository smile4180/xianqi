const { api, describe } = require('../../utils/stock');
const { navigate } = require('../../utils/navigation');

Page({
  data: { item: null, state: 'idle', message: '' },
  onLoad(options) { this.itemId = options.item_id; this.kind = options.item_type; },
  onShow() { this.load(); },
  async load() {
    this.setData({ state: 'loading', item: null });
    try {
      const item = await api(this.kind).get_item(this.itemId);
      this.setData({ state: 'idle', item: describe(item) });
    } catch (e) { this.setData({ state: 'error', message: e.message }); }
  },
  open(e) {
    const mode = e.currentTarget.dataset.mode;
    navigate(mode === 'events' ? 'events' : 'itemForm', { item_id: this.itemId, item_type: this.kind, mode });
  },
});
