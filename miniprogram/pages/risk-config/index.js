const risk = require('../../services/risk');

function text(values) { return (values || []).join(','); }
Page({
  data: { state: 'idle', message: '', itemType: 'FOOD', weights: '', timeWindow: '', quantityBase: '',
    thresholds: '', itemId: '', versions: [], preview: null, busy: false },
  onLoad() { this.load(); },
  async load() {
    this.setData({ state: 'loading', message: '', preview: null });
    try {
      const result = await risk.get_config({ item_type: this.data.itemType });
      const current = result.current;
      this.setData({ state: 'idle', weights: text(current.risk_weights), timeWindow: String(current.time_window),
        quantityBase: current.food_quantity_base === null ? '' : String(current.food_quantity_base),
        thresholds: text(current.level_thresholds), versions: result.versions });
    } catch (error) { this.setData({ state: 'error', message: error.message }); }
  },
  changeType(e) { this.setData({ itemType: e.currentTarget.dataset.type }); this.load(); },
  input(e) { this.setData({ [e.currentTarget.dataset.key]: e.detail.value }); },
  payload() {
    const numbers = (value) => value.split(',').map((part) => Number(part.trim()));
    return { item_type: this.data.itemType, risk_weights: numbers(this.data.weights),
      time_window: Number(this.data.timeWindow),
      food_quantity_base: this.data.itemType === 'FOOD' ? Number(this.data.quantityBase) : null,
      level_thresholds: numbers(this.data.thresholds) };
  },
  async save() {
    if (this.data.busy) return;
    this.setData({ busy: true, message: '', preview: null });
    try {
      const result = await risk.save_config(this.payload());
      await this.load();
      this.setData({ state: 'success', message: `已保存模型 ${result.model_version}` });
    } catch (error) { this.setData({ state: 'error', message: error.message }); }
    finally { this.setData({ busy: false }); }
  },
  async preview() {
    if (this.data.busy) return;
    this.setData({ busy: true, message: '', preview: null });
    try {
      const result = await risk.preview_config({ ...this.payload(), item_id: Number(this.data.itemId) });
      this.setData({ state: 'idle', preview: result });
    } catch (error) { this.setData({ state: 'error', message: error.message }); }
    finally { this.setData({ busy: false }); }
  },
});
