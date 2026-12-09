const routes = {
  home: '/pages/home/index',
  inventory: '/pages/inventory/index',
  reminders: '/pages/reminders/index',
  plan: '/pages/plan/index',
  risk: '/pages/risk/index',
  riskDetail: '/pages/risk-detail/index',
  riskConfig: '/pages/risk-config/index',
  stats: '/pages/stats/index',
  settings: '/pages/settings/index',
  itemDetail: '/pages/item-detail/index',
  itemForm: '/pages/item-form/index',
  events: '/pages/events/index',
};
const tabs = ['home', 'inventory', 'reminders', 'plan'];
// switchTab 不接受查询串。目标页只在本次进入时读取跳转条件。
const tabParams = {};

function navigate(key, params = {}) {
  if (!routes[key]) throw new Error(`Unknown page: ${key}`);
  if (tabs.includes(key)) {
    const target = Object.keys(params).length ? { ...params } : null;
    tabParams[key] = target;
    wx.switchTab({ url: routes[key], fail() {
      if (tabParams[key] === target) delete tabParams[key];
      wx.showToast({ title: '无法打开页面', icon: 'none' });
    } });
    return;
  }
  const query = Object.keys(params)
    .filter((name) => params[name] !== undefined && params[name] !== null)
    .map((name) => `${encodeURIComponent(name)}=${encodeURIComponent(params[name])}`)
    .join('&');
  wx.navigateTo({ url: routes[key] + (query ? `?${query}` : '') });
}

function takeTabParams(key) {
  const target = tabParams[key] || null;
  delete tabParams[key];
  return target;
}

module.exports = { navigate, routes, takeTabParams };
