const risk = require('../../services/risk');

Page({
  data: { state: 'idle', message: '', item: null, factors: [] },
  onLoad(options) { this.itemId = options.item_id; this.load(); },
  async load() {
    this.setData({ state: 'loading', message: '', item: null });
    try {
      const item = await risk.get_snapshot(this.itemId);
      const labels = { T: '期限', O: '开封', Q: '数量', S: '储存信息', H: '历史提醒' };
      const factors = Object.keys(item.factors || {}).map((key) => ({ key, label: labels[key],
        factor: item.factors[key], contribution: item.contributions[key] }));
      this.setData({ state: 'idle', item, factors });
    } catch (error) { this.setData({ state: 'error', message: error.message }); }
  },
});
