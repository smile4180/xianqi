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
function stockForm() {
  let page;
  const path = require.resolve('../miniprogram/pages/item-form/index');
  global.Page = (definition) => {
    page = { ...definition, data: structuredClone(definition.data), setData(update) {
      for (const [key, value] of Object.entries(update)) {
        if (key.startsWith('form.')) this.data.form[key.slice(5)] = value;
        else this.data[key] = value;
      }
    } };
  };
  try { delete require.cache[path]; require(path); } finally { delete global.Page; }
  return page;
}

test('medicine form submits STOP once without quantity and keeps the saved receipt', async () => {
  const page = stockForm();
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
  const page = stockForm();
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
