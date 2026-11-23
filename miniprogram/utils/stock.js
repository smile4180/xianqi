const food = require('../services/food');
const medicine = require('../services/medicine');

const labels = {
  ACTIVE: '在库', STOPPED: '已停用', ARCHIVED: '已归档',
  NORMAL: '未临期', NEAR: '临期', EXPIRED: '已过期', INFO_REQUIRED: '开封期限待确认',
  LIMITED: '有明确天数', NONE: '确认无额外期限', UNKNOWN: '尚未确认',
  IN: '入库', EDIT: '盘点修改', OPEN: '登记开封', TAKE: '领用', STOP: '停用',
  DISCARD: '丢弃', CONSUME: '食用', PRODUCTION: '生产', PURCHASE: '购买',
};
const fieldLabels = {
  name: '名称', category_id: '分类编号', quantity: '数量', display_unit: '单位',
  production_or_purchase_date: '生产或购买日期', package_expiry: '包装到期日',
  date_kind: '日期类别', storage_location: '存放位置', storage_condition: '储存说明',
  batch_no: '批号', dosage_form: '剂型', min_stock: '最低库存', opened_date: '开封日期',
  opened_rule: '开封规则', opened_days: '开封后天数', effective_expiry: '有效截止日',
  stock_status: '库存状态', occurred_date: '发生日期', reason: '原因',
};
function api(kind) { return kind === 'MEDICINE' ? medicine : food; }
function describe(item) {
  return Object.assign({}, item, {
    statusText: labels[item.stock_status], dateText: labels[item.date_state],
    ruleText: labels[item.opened_rule], kindText: labels[item.date_kind],
    canTake: item.item_type === 'MEDICINE' && item.stock_status === 'ACTIVE'
      && item.days_left !== null && item.days_left >= 0 && item.date_state !== 'EXPIRED',
  });
}
function fieldError(error) {
  return (fieldLabels[error.field] ? fieldLabels[error.field] + '：' : '') + error.message;
}
module.exports = { labels, fieldLabels, api, describe, fieldError };
