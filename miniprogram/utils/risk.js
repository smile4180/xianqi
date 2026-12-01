const factors = ['T', 'O', 'Q', 'S', 'H'];
const names = ['期限', '开封', '数量', '储存信息', '历史提醒'];

function factorRows(snapshot) {
  if (!snapshot.factors || !snapshot.contributions) return [];
  return factors.map((key, index) => ({
    key, label: names[index], value: snapshot.factors[key],
    weight: snapshot.config.risk_weights[index], contribution: snapshot.contributions[key],
  }));
}

function rating(snapshot) {
  if (snapshot.data_state === 'EXPIRED') return '已过期 · 状态分 ' + snapshot.status_score;
  if (snapshot.data_state === 'INFO_REQUIRED') return '开封期限待补充，暂无评分';
  return snapshot.level + ' · ' + snapshot.score + ' 分';
}

module.exports = { factorRows, rating };
