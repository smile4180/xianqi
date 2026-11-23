const { events } = require('../../services/system');
const { labels, fieldLabels } = require('../../utils/stock');

function display(v) { return v === null || v === '' ? '未填写' : labels[v] || String(v); }
Page({
  data: { state: 'idle', records: [], message: '' },
  onLoad(options) { this.itemId = options.item_id; this.load(); },
  async load() {
    this.setData({ state: 'loading', records: [] });
    try {
      const list = await events(this.itemId);
      const records = list.map(event => Object.assign({}, event, {
        title: labels[event.event_type],
        changes: Object.keys(event.change_detail).map(key => {
          const change = event.change_detail[key];
          return (fieldLabels[key] || key) + '：' + display(change.before) + ' → ' + display(change.after);
        }),
      }));
      this.setData({ state: 'idle', records });
    } catch (e) { this.setData({ state: 'error', message: e.message }); }
  },
});
