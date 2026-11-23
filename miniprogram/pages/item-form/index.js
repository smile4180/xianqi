const { categories, health } = require('../../services/system');
const { api, fieldError, labels } = require('../../utils/stock');

const rules = ['LIMITED', 'NONE', 'UNKNOWN'];
const dateKinds = ['PURCHASE', 'PRODUCTION'];
const initial = {
  name: '', category_id: null, quantity: '', display_unit: '', date_kind: 'PURCHASE',
  production_or_purchase_date: '', package_expiry: '', storage_location: '', storage_condition: '',
  dosage_form: '', batch_no: '', min_stock: '0', opened_date: '', opened_days: '',
  opened_rule: 'UNKNOWN', occurred_date: '', reason: '',
};

function integer(value, label, optional = false) {
  if (value === '' && optional) return 0;
  if (!/^\d+$/.test(String(value))) throw new Error(label + '请填写整数');
  return Number(value);
}

Page({
  data: { form: initial, item: null, kind: 'FOOD', mode: 'create', editingBatch: true,
    title: '', state: 'loading', error: '', groups: [], groupIndex: -1, busy: false, saved: false,
    ruleNames: rules.map(r => labels[r]), dateNames: ['购买', '生产'], ruleIndex: 2, dateIndex: 0 },
  onLoad(options) {
    this.id = options.item_id;
    const kind = options.item_type === 'MEDICINE' ? 'MEDICINE' : 'FOOD';
    const mode = options.mode || (this.id ? 'edit' : 'create');
    const editingBatch = ['edit', 'create'].includes(mode);
    const title = editingBatch ? (this.id ? '编辑' : '新增') + (kind === 'FOOD' ? '食品' : '药品') : labels[mode];
    this.setData({ kind, mode, editingBatch, title });
    return this.load();
  },
  async load() {
    this.setData({ state: 'loading', error: '' });
    const { kind, editingBatch } = this.data;
    try {
      const [item, groups, clock] = await Promise.all([
        this.id ? api(kind).get_item(this.id) : null, editingBatch ? categories({ item_type: kind }) : [],
        this.id ? null : health(),
      ]);
      if (editingBatch && !groups.length) throw new Error('暂无分类，请在服务端执行 init-db 初始化分类');
      const day = item ? item.calculation_date : clock.calculation_date;
      const form = Object.assign({}, initial, { production_or_purchase_date: day }, item || {});
      form.opened_date = form.opened_date || day;
      form.occurred_date = day;
      form.opened_days = form.opened_days || '';
      if (!editingBatch) form.quantity = '';
      this.setData({ state: 'idle', item, form, groups, day,
        groupIndex: groups.findIndex(c => c.category_id === form.category_id),
        dateIndex: dateKinds.indexOf(form.date_kind), ruleIndex: rules.indexOf(form.opened_rule),
      });
    } catch (e) { this.setData({ state: 'error', error: e.message }); }
  },
  input(e) { this.setData({ ['form.' + e.currentTarget.dataset.key]: e.detail.value }); },
  category(e) {
    const index = Number(e.detail.value);
    this.setData({ groupIndex: index, 'form.category_id': this.data.groups[index].category_id });
  },
  dateKind(e) {
    const index = Number(e.detail.value);
    this.setData({ dateIndex: index, 'form.date_kind': dateKinds[index] });
  },
  rule(e) {
    const index = Number(e.detail.value);
    this.setData({ ruleIndex: index, 'form.opened_rule': rules[index] });
  },
  useDefault() { this.setData({ 'form.opened_days': this.data.item.default_opened_days }); },
  async submit() {
    if (this.data.busy || this.data.saved || this.data.state !== 'idle') return;
    this.setData({ busy: true, error: '' });
    const { kind, mode, form, editingBatch } = this.data;
    const service = api(kind);
    try {
      let result;
      if (editingBatch) {
        const payload = { name: form.name, category_id: form.category_id,
          quantity: integer(form.quantity, '数量'), date_kind: form.date_kind,
          production_or_purchase_date: form.production_or_purchase_date,
          package_expiry: form.package_expiry, storage_location: form.storage_location, storage_condition: form.storage_condition };
        if (kind === 'MEDICINE') Object.assign(payload, { display_unit: form.display_unit, batch_no: form.batch_no,
          dosage_form: form.dosage_form, min_stock: integer(form.min_stock, '最低库存', true) });
        result = this.id ? await service.update_item(this.id, payload) : await service.create_item(payload);
      } else if (mode === 'OPEN') {
        const payload = { opened_date: form.opened_date };
        if (kind === 'MEDICINE') payload.opened_rule = form.opened_rule;
        if (kind === 'FOOD' || payload.opened_rule === 'LIMITED') payload.opened_days = integer(form.opened_days, '开封后天数');
        result = await service.open_item(this.id, payload);
      } else {
        const payload = { action: mode, occurred_date: form.occurred_date, reason: form.reason };
        if (mode !== 'STOP') payload.quantity = integer(form.quantity, '处理数量');
        result = await service.process_item(this.id, payload);
      }
      this.resultId = result.save_result.item_id;
      this.setData({ saved: true, resultMessage: result.refresh_completed ? '库存已保存' : '库存已保存，风险与提醒尚未更新' });
      this.finish();
    } catch (e) { this.setData({ error: fieldError(e) }); }
    finally { this.setData({ busy: false }); }
  },
  finish() {
    const success = () => wx.showToast({ title: '库存已保存', icon: 'success' });
    if (this.id) wx.navigateBack({ success });
    else wx.redirectTo({ url: '/pages/item-detail/index?item_id=' + this.resultId + '&item_type=' + this.data.kind, success });
  },
});
