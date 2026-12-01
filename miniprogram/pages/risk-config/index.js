const risk = require('../../services/risk');
const { factorRows, rating } = require('../../utils/risk');

function fields(config) {
  return { weights: config.risk_weights.join(','), timeWindow: String(config.time_window),
    quantityBase: config.food_quantity_base === null ? '' : String(config.food_quantity_base),
    thresholds: config.level_thresholds.join(','), modelVersion: config.model_version };
}
function integer(raw, label) {
  if (!/^\d+$/.test(String(raw).trim())) throw new Error(label + '须填写整数');
  return Number(raw);
}

Page({
  data: { state: 'loading', message: '', feedback: '', itemType: 'FOOD', weights: '', timeWindow: '', quantityBase: '',
    thresholds: '', itemId: '', versions: [], defaults: null, modelVersion: '', preview: null, busy: false },
  onLoad() { return this.load(); },
  onUnload() { this.version++; },
  async load() {
    const version = this.version = (this.version || 0) + 1;
    this.setData({ state: 'loading', message: '', feedback: '', versions: [], preview: null, defaults: null });
    try {
      const result = await risk.get_config({ item_type: this.data.itemType });
      if (version === this.version) this.setData({ state: 'idle', ...fields(result.current),
        defaults: fields(result.default), versions: result.versions });
    } catch (error) {
      if (version === this.version) this.setData({ state: 'error', message: error.message });
    }
  },
  changeType(e) {
    const itemType = e.currentTarget.dataset.type;
    if (this.data.busy || itemType === this.data.itemType) return;
    this.setData({ itemType, itemId: '' });
    return this.load();
  },
  input(e) {
    if (!this.data.busy) this.setData({ [e.currentTarget.dataset.key]: e.detail.value, preview: null, feedback: '' });
  },
  payload() {
    const numbers = (raw, label) => raw.split(/[,，]/).map(value => integer(value, label));
    return { item_type: this.data.itemType, risk_weights: numbers(this.data.weights, '权重'),
      time_window: integer(this.data.timeWindow, '期限窗口'),
      food_quantity_base: this.data.itemType === 'FOOD' ? integer(this.data.quantityBase, '食品数量基准') : null,
      level_thresholds: numbers(this.data.thresholds, '等级阈值') };
  },
  async save() {
    if (this.data.busy || this.data.state !== 'idle') return;
    const version = this.version;
    this.setData({ busy: true, feedback: '', preview: null });
    try {
      const result = await risk.save_config(this.payload());
      if (version !== this.version) return;
      const history = this.data.versions.filter(v => v.config_id !== result.config_id).map(v => ({ ...v, is_current: false }));
      this.setData({ ...fields(result), versions: [result, ...history], feedback: '已保存模型 ' + result.model_version });
    } catch (error) { if (version === this.version) this.setData({ feedback: error.message }); }
    finally { if (version === this.version) this.setData({ busy: false }); }
  },
  async previewModel() {
    if (this.data.busy || this.data.state !== 'idle') return;
    const version = this.version;
    this.setData({ busy: true, feedback: '', preview: null });
    try {
      const result = await risk.preview_config({ ...this.payload(), item_id: integer(this.data.itemId, '预览批次编号') });
      if (version !== this.version) return;
      const current = factorRows(result.current);
      const proposed = factorRows(result.proposed);
      this.setData({ preview: { itemId: result.item_id, day: result.calculation_date,
        current: rating(result.current), proposed: rating(result.proposed),
        rows: current.map((row, i) => ({ key: row.key, label: row.label, before: row.contribution, after: proposed[i].contribution })) } });
    } catch (error) { if (version === this.version) this.setData({ feedback: error.message }); }
    finally { if (version === this.version) this.setData({ busy: false }); }
  },
});
