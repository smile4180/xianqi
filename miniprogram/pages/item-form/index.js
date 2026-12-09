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

function integer(value, field, optional = false) {
  if (value === '' && optional) return 0;
  if (!/^\d+$/.test(String(value))) throw Object.assign(new Error('请填写整数'), { field });
  return Number(value);
}

Page({
  data: { form: initial, item: null, kind: 'FOOD', mode: 'create', editingBatch: true,
    title: '', state: 'loading', error: '', errorField: '', groups: [], groupIndex: -1, busy: false, saved: false,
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
    this.setData({ state: 'loading', error: '', errorField: '' });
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
  updateField(key, value, extra = {}) {
    const update = { ['form.' + key]: value, ...extra };
    if (this.data.errorField === key || (key === 'opened_rule' && this.data.errorField === 'opened_days')) {
      Object.assign(update, { error: '', errorField: '' });
    }
    this.setData(update);
  },
  input(e) { this.updateField(e.currentTarget.dataset.key, e.detail.value); },
  category(e) {
    const index = Number(e.detail.value);
    this.updateField('category_id', this.data.groups[index].category_id, { groupIndex: index });
  },
  dateKind(e) {
    const index = Number(e.detail.value);
    this.updateField('date_kind', dateKinds[index], { dateIndex: index });
  },
  rule(e) {
    const index = Number(e.detail.value);
    this.updateField('opened_rule', rules[index], { ruleIndex: index });
  },
  useDefault() { this.updateField('opened_days', this.data.item.default_opened_days); },
  showSaveError(cause) {
    let field = Object.prototype.hasOwnProperty.call(initial, cause.field) ? cause.field : '';
    let message = fieldError(cause);
    if (field === 'opened_date' && this.data.editingBatch && this.data.item) {
      field = 'production_or_purchase_date';
      message = '生产或购买日期不能晚于已登记的开封日期 ' + this.data.item.opened_date;
    }
    this.setData({ error: message, errorField: field }, () => {
      if (field && typeof wx.pageScrollTo === 'function') {
        wx.pageScrollTo({ selector: '#field-' + field, duration: 200 });
      }
    });
  },
  async submit() {
    if (this.data.busy || this.data.saved || this.data.state !== 'idle') return;
    this.setData({ busy: true, error: '', errorField: '' });
    const { kind, mode, form, editingBatch } = this.data;
    const service = api(kind);
    try {
      let result;
      if (editingBatch) {
        const payload = { name: form.name, category_id: form.category_id,
          quantity: integer(form.quantity, 'quantity'), date_kind: form.date_kind,
          production_or_purchase_date: form.production_or_purchase_date,
          package_expiry: form.package_expiry, storage_location: form.storage_location, storage_condition: form.storage_condition };
        if (kind === 'MEDICINE') Object.assign(payload, { display_unit: form.display_unit, batch_no: form.batch_no,
          dosage_form: form.dosage_form, min_stock: integer(form.min_stock, 'min_stock', true) });
        result = this.id ? await service.update_item(this.id, payload) : await service.create_item(payload);
      } else if (mode === 'OPEN') {
        const payload = { opened_date: form.opened_date };
        if (kind === 'MEDICINE') payload.opened_rule = form.opened_rule;
        if (kind === 'FOOD' || payload.opened_rule === 'LIMITED') payload.opened_days = integer(form.opened_days, 'opened_days');
        result = await service.open_item(this.id, payload);
      } else {
        const payload = { action: mode, occurred_date: form.occurred_date, reason: form.reason };
        if (mode !== 'STOP') payload.quantity = integer(form.quantity, 'quantity');
        result = await service.process_item(this.id, payload);
      }
      this.resultId = result.save_result.item_id;
      this.setData({ saved: true, resultMessage: result.refresh_completed ? '库存已保存' : '库存已保存，风险与提醒尚未更新' });
      this.finish();
    } catch (e) { this.showSaveError(e); }
    finally { this.setData({ busy: false }); }
  },
  finish() {
    const success = () => wx.showToast({ title: '库存已保存', icon: 'success' });
    if (this.id) wx.navigateBack({ success });
    else wx.redirectTo({ url: '/pages/item-detail/index?item_id=' + this.resultId + '&item_type=' + this.data.kind, success });
  },
});
