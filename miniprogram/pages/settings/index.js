const { health } = require('../../services/system');
const reminder = require('../../services/reminder');

Page({
  data: { state: 'idle', message: '', calculationDate: '', serverTime: '', preferenceState: 'idle',
    preferenceMessage: '', preferences: { food_lead_days: 3, medicine_lead_days: 30,
      low_stock_enabled: true, plan_enabled: true } },
  onLoad() { this.alive = true; this.loadPreferences(); },
  onUnload() { this.alive = false; },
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
    this.setData({ preferenceState: 'loading', preferenceMessage: '' });
    try {
      const preferences = await reminder.get_preferences();
      if (this.alive) this.setData({ preferenceState: 'idle', preferences });
    } catch (error) { if (this.alive) this.setData({ preferenceState: 'error', preferenceMessage: error.message }); }
  },
  preferenceInput(e) { this.setData({ ['preferences.' + e.currentTarget.dataset.key]: Number(e.detail.value) }); },
  preferenceSwitch(e) { this.setData({ ['preferences.' + e.currentTarget.dataset.key]: e.detail.value }); },
  async savePreferences() {
    if (this.data.preferenceState === 'loading') return;
    this.setData({ preferenceState: 'loading', preferenceMessage: '' });
    const p = this.data.preferences;
    try {
      const preferences = await reminder.save_preferences({ food_lead_days: p.food_lead_days,
        medicine_lead_days: p.medicine_lead_days, low_stock_enabled: p.low_stock_enabled,
        plan_enabled: p.plan_enabled });
      if (this.alive) this.setData({ preferenceState: 'success', preferenceMessage: '提醒偏好已保存', preferences });
    } catch (error) { if (this.alive) this.setData({ preferenceState: 'error', preferenceMessage: error.message }); }
  },
});
