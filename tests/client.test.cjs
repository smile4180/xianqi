const { test, afterEach } = require('node:test');
const assert = require('node:assert/strict');
const { request } = require('../miniprogram/utils/request');
const { navigate } = require('../miniprogram/utils/navigation');

afterEach(() => { delete global.wx; });

test('request unwraps data and keeps false and zero query values', async () => {
  global.wx = { request(options) {
    assert.deepEqual(options.data, { opened: false, count: 0 });
    assert.match(options.url, /\/api\/items$/);
    options.success({ statusCode: 200, data: { ok: true, data: null } });
  } };
  assert.equal(await request({ path: '/items', data: { opened: false, count: 0, name: '', missing: undefined } }), null);
});

test('request preserves server error code, field and HTTP status', async () => {
  global.wx = { request(options) {
    options.success({ statusCode: 400, data: { ok: false, error: { error_code: 'VALIDATION_ERROR', message: '数量无效', field: 'quantity' } } });
  } };
  await assert.rejects(request({ path: '/food/items', method: 'POST', data: { quantity: -1 } }),
    (error) => error.code === 'VALIDATION_ERROR' && error.field === 'quantity' && error.status === 400);
});

test('write failure is not retried and 501 is not treated as empty success', async () => {
  let calls = 0;
  global.wx = { request(options) {
    calls += 1;
    options.success({ statusCode: 501, data: { ok: false, error: { error_code: 'NOT_IMPLEMENTED', message: '尚未实现' } } });
  } };
  await assert.rejects(request({ path: '/food/items', method: 'POST' }), { code: 'NOT_IMPLEMENTED' });
  assert.equal(calls, 1);
});

test('malformed service responses are errors', async () => {
  global.wx = { request(options) { options.success({ statusCode: 200, data: '<html>error</html>' }); } };
  await assert.rejects(request({ path: '/health' }), { code: 'INVALID_RESPONSE' });
});

test('network timeout is readable and not automatically retried', async () => {
  let calls = 0;
  global.wx = { request(options) { calls += 1; options.fail({ errMsg: 'request:fail timeout' }); } };
  await assert.rejects(request({ path: '/health' }), { code: 'TIMEOUT' });
  assert.equal(calls, 1);
});

test('navigation uses tab API for tabs and encodes detail query', () => {
  const calls = [];
  global.wx = { switchTab: (o) => calls.push(['tab', o.url]), navigateTo: (o) => calls.push(['detail', o.url]) };
  navigate('inventory');
  navigate('itemDetail', { item_id: 1, item_type: 'FOOD', label: 'a&b' });
  assert.deepEqual(calls, [
    ['tab', '/pages/inventory/index'],
    ['detail', '/pages/item-detail/index?item_id=1&item_type=FOOD&label=a%26b'],
  ]);
  assert.throws(() => navigate('missing'));
});

// 运行页面实际提交函数，通过 wx.request 检查跨前后端的字段和重入保护。
function loadPage(name) {
  let page;
  const path = require.resolve(`../miniprogram/pages/${name}/index`);
  global.Page = (definition) => {
    page = { ...definition, data: structuredClone(definition.data), setData(update) {
      for (const [key, value] of Object.entries(update)) {
        if (key.includes('.')) {
          const [group, field] = key.split('.');
          this.data[group][field] = value;
        }
        else this.data[key] = value;
      }
    } };
  };
  try { delete require.cache[path]; require(path); } finally { delete global.Page; }
  return page;
}

test('medicine form submits STOP once without quantity and keeps the saved receipt', async () => {
  const page = loadPage('item-form');
  const writes = [];
  global.wx = {
    request(options) {
      if (options.method === 'POST') { writes.push(options); return; }
      options.success({ statusCode: 200, data: { ok: true, data: {
        item_id: 7, item_type: 'MEDICINE', name: '样例批次', calculation_date: '2026-11-04', quantity: 5,
        date_kind: 'PURCHASE', display_unit: '片', opened_rule: 'UNKNOWN',
      } } });
    },
    navigateBack() {},
  };
  await page.onLoad({ item_type: 'MEDICINE', item_id: '7', mode: 'STOP' });
  page.setData({ 'form.reason': '暂停领用' });
  const first = page.submit();
  await page.submit();
  assert.equal(writes.length, 1);
  assert.match(writes[0].url, /\/medicine\/items\/7\/action$/);
  assert.deepEqual(writes[0].data, { action: 'STOP', occurred_date: '2026-11-04', reason: '暂停领用' });
  writes[0].success({ statusCode: 200, data: { ok: true, data: { save_result: { item_id: 7 }, refresh_completed: false } } });
  await first;
  await page.submit();
  assert.equal(writes.length, 1);
  assert.equal(page.data.saved, true);
});

test('food form keeps input and displays server field error for a rejected opening date', async () => {
  const page = loadPage('item-form');
  global.wx = { request(options) {
    if (options.method === 'GET') {
      options.success({ statusCode: 200, data: { ok: true, data: {
        item_id: 1, quantity: 2, calculation_date: '2026-11-04', opened_rule: 'UNKNOWN', default_opened_days: 3,
      } } });
    } else {
      assert.deepEqual(options.data, { opened_date: '2026-11-05', opened_days: 3 });
      options.success({ statusCode: 400, data: { ok: false, error: { field: 'opened_date', message: '不能晚于计算日' } } });
    }
  } };
  await page.onLoad({ item_type: 'FOOD', item_id: '1', mode: 'OPEN' });
  assert.equal(page.data.form.opened_days, '');
  page.useDefault();
  page.setData({ 'form.opened_date': '2026-11-05' });
  await page.submit();
  assert.match(page.data.error, /开封日期/);
  assert.equal(page.data.form.opened_date, '2026-11-05');
  assert.equal(page.data.saved, false);
  assert.equal(page.data.busy, false);
});

function event(dataset, value) { return { currentTarget: { dataset }, detail: { value } }; }
function receive(call, data) { call.success({ statusCode: 200, data: { ok: true, data } }); }
function riskConfig(type) {
  return { item_type: type, model_version: type + '-default', time_window: type === 'FOOD' ? 7 : 30,
    food_quantity_base: type === 'FOOD' ? 5 : null, risk_weights: [50, 15, 20, 10, 5],
    level_thresholds: [25, 50, 75], is_current: true };
}

test('configuration ignores an older type response and keeps the confirmed version without a second write', async () => {
  const calls = [];
  global.wx = { request(o) { calls.push(o); } };
  const page = loadPage('risk-config');
  const first = page.onLoad();
  const second = page.changeType(event({ type: 'MEDICINE' }));
  const food = riskConfig('FOOD');
  const medicine = riskConfig('MEDICINE');
  receive(calls[1], { current: medicine, default: medicine, versions: [] });
  await second;
  receive(calls[0], { current: food, default: food, versions: [] });
  await first;
  assert.equal(page.data.timeWindow, '30');
  page.input(event({ key: 'weights' }, '50,15,,30,5'));
  await page.save();
  assert.equal(calls.length, 2);
  assert.match(page.data.feedback, /整数/);
  page.input(event({ key: 'weights' }, '50,15,0,30,5'));
  const save = page.save();
  await page.save();
  assert.equal(calls.length, 3);
  assert.equal(calls[2].data.item_type, 'MEDICINE');
  receive(calls[2], { ...medicine, ...calls[2].data, config_id: 1, model_version: 'MEDICINE-v1' });
  await save;
  assert.equal(page.data.versions.length, 1);
  assert.equal(page.data.modelVersion, 'MEDICINE-v1');
  assert.equal(calls.length, 3);
});

test('failed preference reads never expose writable defaults, and blank input cannot silently save zero', async () => {
  const calls = [];
  global.wx = { request(o) { calls.push(o); } };
  const page = loadPage('settings');
  const first = page.onLoad();
  calls[0].fail({ errMsg: 'offline' });
  await first;
  await page.savePreferences();
  assert.equal(page.data.preferences, null);
  assert.equal(calls.length, 1);
  const retry = page.loadPreferences();
  const prefs = { food_lead_days: 9, medicine_lead_days: 35, low_stock_enabled: false, plan_enabled: true };
  receive(calls[1], { ...prefs, defaults: {} });
  await retry;
  page.editPreference(event({ key: 'food_lead_days' }, ''));
  await page.savePreferences();
  assert.equal(calls.length, 2);
  assert.equal(page.data.preferences.food_lead_days, '');
  page.editPreference(event({ key: 'food_lead_days' }, '0'));
  const save = page.savePreferences();
  assert.deepEqual(calls[2].data, { ...prefs, food_lead_days: 0 });
  receive(calls[2], { ...prefs, food_lead_days: 0, defaults: {} });
  await save;
  assert.equal(page.data.preferences.food_lead_days, 0);
});

function reminderList(items, unread = 1) {
  return { items, unread_count: unread, calculation_date: '2026-12-01',
    counts_by_type: { NEAR: 0, LOW_STOCK: 0, INFO: 1, PLAN: 0, EXPIRED: 0, STOPPED: 0 } };
}

test('reminders discard older filter results and distinguish unavailable counts from an empty list', async () => {
  const calls = [];
  global.wx = { request(o) { calls.push(o); } };
  const page = loadPage('reminders');
  const initial = page.onShow();
  const latest = page.pick(event({ key: 'filterIndex' }, 1));
  calls[1].fail({ errMsg: 'offline' });
  await latest;
  receive(calls[0], reminderList([]));
  await initial;
  assert.equal(page.data.state, 'error');
  assert.equal(page.data.unreadCount, null);
  const retry = page.load();
  receive(calls[2], reminderList([], 0));
  await retry;
  assert.equal(page.data.state, 'idle');
  assert.equal(page.data.unreadCount, 0);
});

test('opening an information reminder marks it read before navigating to its own medicine opening form', async () => {
  const calls = []; const destinations = [];
  global.wx = { request(o) { calls.push(o); }, navigateTo(o) { destinations.push(o.url); } };
  const page = loadPage('reminders');
  const show = page.onShow();
  receive(calls[0], reminderList([{ reminder_id: 11, status: 'UNREAD', reminder_type: 'INFO',
    target: { page: 'itemDetail', item_type: 'MEDICINE', item_id: 42 } }]));
  await show;
  const failed = page.open(event({ id: 11 }));
  assert.deepEqual(calls[1].data, { action: 'READ' });
  calls[1].fail({ errMsg: 'timeout' });
  await failed;
  assert.equal(destinations.length, 0);
  assert.equal(page.data.items[0].status, 'UNREAD');
  const retry = page.open(event({ id: 11 }));
  receive(calls[2], { status: 'READ', unread_count: 0 });
  await retry;
  assert.equal(page.data.unreadCount, 0);
  assert.deepEqual(destinations, ['/pages/item-form/index?item_id=42&item_type=MEDICINE&mode=OPEN']);
});

test('plan tab receives the selected entry ID once without a query string', async () => {
  const calls = []; const tabs = [];
  global.wx = { request(o) { calls.push(o); }, switchTab(o) { tabs.push(o.url); } };
  const reminders = loadPage('reminders');
  const show = reminders.onShow();
  receive(calls[0], reminderList([{ reminder_id: 12, status: 'READ', reminder_type: 'PLAN',
    target: { page: 'plan', item_id: 42, entry_id: 19, plan_id: 5 } }]));
  await show;
  await reminders.open(event({ id: 12 }));
  assert.deepEqual(tabs, ['/pages/plan/index']);
  const plan = loadPage('plan');
  plan.onShow();
  assert.deepEqual(plan.data.reminderTarget, { item_id: 42, entry_id: 19, plan_id: 5 });
  plan.onShow();
  assert.equal(plan.data.reminderTarget, null);
});

test('risk results keep expired status scores, missing scores and ordinary zero scores distinct', () => {
  const { rating } = require('../miniprogram/utils/risk');
  assert.match(rating({ data_state: 'EXPIRED', status_score: 100, score: null }), /已过期.*状态分 100/);
  assert.match(rating({ data_state: 'INFO_REQUIRED', status_score: null, score: null }), /暂无评分/);
  assert.equal(rating({ data_state: 'READY', level: '正常', score: 0 }), '正常 · 0 分');
});
