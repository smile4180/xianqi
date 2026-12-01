const { takePlanEntry } = require('../../utils/navigation');

Page({
  data: { reminderTarget: null },
  onShow() { this.setData({ reminderTarget: takePlanEntry() }); },
});
