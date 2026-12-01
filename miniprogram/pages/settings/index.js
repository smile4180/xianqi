const { health } = require('../../services/system');
const reminder = require('../../services/reminder');
const { navigate } = require('../../utils/navigation');

function days(raw, label) {
  if (!/^\d+$/.test(String(raw)) || Number(raw) > 365) throw new Error(label + '须填写 0 至 365 的整数');
  return Number(raw);
}

Page({
  data: { state: 'idle', message: '', calculationDate: '', serverTime: '', preferenceState: 'loading',
    preferenceMessage: '', preferences: null, saving: false, saveMessage: '' },
  onLoad() { this.alive = true; return this.loadPreferences(); },
  onUnload() { this.alive = false; },
  openRiskConfig() { navigate('riskConfig'); },
  async checkConnection() {
    if (this.data.state === 'loading') return;
    this.setData({ state: 'loading', message: '', calculationDate: '', serverTime: '' });
    try {
      const result = await health();
      if (!this.alive) return;
      this.setData({ state: 'success', message: '服务连接正常', calculationDate: result.calculation_date, serverTime: result.server_time });
    } catch (error) {
      if (this.alive) this.setData({ state: 'error', message: error.message });
    }
  },
  async loadPreferences() {
    this.setData({ preferenceState: 'loading', preferenceMessage: '', preferences: null, saveMessage: '' });
    try {
      const preferences = await reminder.get_preferences();
      if (this.alive) this.setData({ preferenceState: 'idle', preferences });
    } catch (error) { if (this.alive) this.setData({ preferenceState: 'error', preferenceMessage: error.message }); }
  },
  editPreference(e) {
    if (!this.data.saving && this.data.preferences) this.setData({ ['preferences.' + e.currentTarget.dataset.key]: e.detail.value, saveMessage: '' });
  },
  async savePreferences() {
    if (this.data.saving || !this.data.preferences) return;
    this.setData({ saving: true, saveMessage: '' });
    const p = this.data.preferences;
    try {
      const preferences = await reminder.save_preferences({ food_lead_days: days(p.food_lead_days, '食品提前天数'),
        medicine_lead_days: days(p.medicine_lead_days, '药品提前天数'), low_stock_enabled: p.low_stock_enabled,
        plan_enabled: p.plan_enabled });
      if (this.alive) this.setData({ saveMessage: '提醒偏好已保存', preferences });
    } catch (error) { if (this.alive) this.setData({ saveMessage: error.message }); }
    finally { if (this.alive) this.setData({ saving: false }); }
  },
});
