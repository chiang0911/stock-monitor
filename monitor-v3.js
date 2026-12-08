async function loadMonitorV3() {
  const format = (value, digits = 0) => value == null ? '—' : Number(value).toLocaleString('zh-TW', {
    maximumFractionDigits: digits,
  });
  const percent = value => value == null ? '—' : format(value, 2) + '%';
  const status = el('v3-coverage');
  try {
    const data = await get('v3');
    const fullDate = data.date ? stamp(data.date) : '尚無完整持股';
    const [matched, total] = data.coverage[data.date] || [0, 0];
    status.textContent = `完整持股 ${fullDate}。同日成交與法人資料覆蓋 ${matched}/${total} 檔。`;
    el('v3-attempt').textContent = '最近抓取時間（台灣） ' + data.attempt.slice(0, 19).replace('T', ' ');
    table('v3-sources', ['來源', '實際資料日', '最近更新結果'], Object.values(data.status).map(row => [
      row.label, stamp(row.date), row.ok ? '已取得' : row.error,
    ]));
    table('v3-holdings', ['代號', '股票', '持有股數', '股數異動', '持股權重*', '單位變化估計股數',
      '其餘異動股數', '外資合計淨股數', '投信淨股數', '自營商淨股數', '三大法人淨股數', '成交金額（元）',
      '成交股數', '量比（前 20 日）'],
    data.stocks.map(row => [
      row.code, row.name, format(row.shares), format(row.shares_delta), percent(row.weight),
      format(row.flow_shares), format(row.rebalance_shares), format(row.foreign), format(row.trust),
      format(row.dealer), format(row.total), format(row.amount), format(row.volume),
      row.volume_ratio == null ? `—（${row.volume_samples ?? 0}/20）`
        : format(row.volume_ratio, 2) + (row.volume_ratio >= 2 ? ' 倍｜放量' : ' 倍'),
    ]));
    table('v3-fund', ['資料日', '受益權單位', '淨單位異動', '基金規模（億元）', '實際申購', '實際贖回'],
      data.funds.slice(-20).reverse().map(row => [
        stamp(row.date), format(row.units), format(row.unit_delta), format(row.nav == null ? null : row.nav/1e8, 2),
        format(row.creation_units), format(row.redemption_units),
      ]));
    el('v3-futures-date').textContent = '臺股期貨三大法人資料日 ' + stamp(data.futures_date);
    table('v3-futures', ['法人', '多方未平倉（口）', '空方未平倉（口）', '淨未平倉（口）'],
      data.futures_institutions.map(row => [
        row.Item, row['OpenInterest(Long)'], row['OpenInterest(Short)'], row['OpenInterest(Net)'],
      ]));
    table('v3-daily', ['日期', '大盤收盤', 'SC（口）', 'SP（口）', '期貨（口）', 'SC 異動（口）', '淨單位異動', '官方結算價',
      '成分股法人代理', '選擇權到期', '換倉跡象'],
    data.days.slice(-20).reverse().map(row => [
      stamp(row.date), format(row.index, 2), format(row.sc), format(row.sp), format(row.futures),
      format(row.sc_delta), format(row.unit_delta), format(row.settlement_price, 2), percent(row.proxy == null ? null : row.proxy*100),
      row.settlement ? '有已知到期' : '—', row.roll ? '跨到期增減' : '—',
    ]));
    const {event, control, t} = data.settlement_proxy;
    table('v3-events', ['組別', '樣本數', '平均代理絕對值', '中位數'], [
      ['已知到期日', event.n, percent(event.mean == null ? null : event.mean*100),
        percent(event.median == null ? null : event.median*100)],
      ['非已知到期日', control.n, percent(control.mean == null ? null : control.mean*100),
        percent(control.median == null ? null : control.median*100)],
    ]);
    el('v3-event-result').textContent = t == null
      ? '兩組各需至少 5 筆完整樣本與可估計變異，才能計算 Welch t 統計量。'
      : 'Welch t 統計量 ' + format(t, 3) + '。相鄰樣本可能相依，僅作描述比較。';
    const test = data.concentration_test;
    el('v3-concentration').textContent = test
      ? `集中買賣日／完整樣本：已知到期組 ${test.event_hits}/${test.event_n}，非到期組 ${test.control_hits}/${test.control_n}。` +
        (test.p == null ? ' 樣本或變異不足，無法計算雙尾費雪精確檢定。'
          : ` 雙尾費雪精確檢定 p 值 ${format(test.p, 5)}，相鄰日期可能相依，僅供探索。`)
      : '尚無集中度檢定資料。';
    table('v3-correlations', ['同日比較', '樣本數', '皮爾森相關係數'],
      Object.entries(data.correlations).map(([label, row]) => [label, row.n, format(row.r, 3)]));
    const renderBacktests = () => {
      const horizon = Number(el('v3-horizon').value);
      table('v3-backtests', ['訊號組別', '樣本數', '平均報酬', '報酬中位數', '上漲比例'],
        data.backtests.filter(row => row.horizon === horizon).map(row => [
          row.group, row.n, percent(row.mean), percent(row.median), percent(row.positive),
        ]));
    };
    el('v3-horizon').onchange = renderBacktests;
    renderBacktests();
    el('v3-downloads').hidden = false;
  } catch (error) {
    status.textContent = '無法讀取 V3 資料：' + error.message;
  }
}
