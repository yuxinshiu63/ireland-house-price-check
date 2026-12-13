(function () {
  let lang = localStorage.getItem('ie_lang') || 'en';
  let areasBySlug = {};

  function eur(n) {
    return '€' + Math.round(n).toLocaleString('en-IE');
  }
  function pct(n) {
    return (n >= 0 ? '+' : '') + n.toFixed(1) + '%';
  }
  function t(en, zh) {
    return lang === 'zh' ? zh : en;
  }

  function applyLang() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    const btn = document.getElementById('langToggle');
    if (btn) btn.textContent = lang === 'zh' ? 'English' : '中文';
    document.querySelectorAll('[data-en][data-zh]').forEach(el => {
      const txt = el.getAttribute(lang === 'zh' ? 'data-zh' : 'data-en');
      if (txt !== null) el.textContent = txt;
    });
    document.querySelectorAll('[data-en-ph][data-zh-ph]').forEach(el => {
      el.placeholder = el.getAttribute(lang === 'zh' ? 'data-zh-ph' : 'data-en-ph') || '';
    });
    renderBuyerCalc();
    renderLandlordCalc();
  }

  // Official Revenue.ie 2026 Residential Stamp Duty: 1% <=1M, 2% 1M-1.5M, 6% >1.5M
  function calcStampDuty(price) {
    if (price <= 0) return 0;
    let d = Math.min(price, 1000000) * 0.01;
    if (price > 1000000) d += Math.min(price - 1000000, 500000) * 0.02;
    if (price > 1500000) d += (price - 1500000) * 0.06;
    return Math.round(d);
  }

  function monthlyMortgage(principal, annualRatePct, years) {
    if (principal <= 0) return 0;
    const r = (annualRatePct / 100) / 12;
    const n = years * 12;
    if (r === 0) return principal / n;
    return principal * (r * Math.pow(1 + r, n)) / (Math.pow(1 + r, n) - 1);
  }

  function estimatePercentile(price, a) {
    if (!a) return null;
    const pts = [[10, a.p10_26], [25, a.q25_26], [50, a.med26], [75, a.q75_26], [90, a.p90_26]];
    if (price <= pts[0][1]) return '<10%';
    if (price >= pts[4][1]) return '>90%';
    for (let i = 0; i < pts.length - 1; i++) {
      const [p0, v0] = pts[i], [p1, v1] = pts[i + 1];
      if (price >= v0 && price <= v1) {
        const frac = v1 > v0 ? (price - v0) / (v1 - v0) : 0.5;
        return Math.round(p0 + frac * (p1 - p0)) + '%';
      }
    }
    return '50%';
  }

  function renderBuyerCalc() {
    const out = document.getElementById('buyerOut');
    if (!out) return;
    const slug = document.getElementById('bArea').value;
    const a = areasBySlug[slug];
    const asking = parseFloat(document.getElementById('bAsking').value) || 0;
    const bidPct = parseFloat(document.getElementById('bBidPct').value) || 0;
    const pType = document.getElementById('bType').value;
    const status = document.getElementById('bStatus').value;
    const tax4y = parseFloat(document.getElementById('bTax4y').value) || 0;
    const rate = parseFloat(document.getElementById('bRate').value) || 3.6;
    const term = parseInt(document.getElementById('bTerm').value, 10) || 30;
    const fees = parseFloat(document.getElementById('bFees').value) || 5000;

    const offer = Math.round(asking * (1 + bidPct / 100));
    const stamp = calcStampDuty(offer);
    const minDepPct = status === 'investor' ? 0.30 : 0.10;
    const minDep = Math.round(offer * minDepPct);
    // Revenue.ie HTB: enhanced max €35,000 from 7 Oct 2026; FTB + New Build + value <= €500,000
    const htbEligible = (status === 'ftb' && pType === 'new' && offer <= 500000);
    const htb = htbEligible ? Math.min(Math.round(offer * 0.10), 35000, Math.max(0, tax4y)) : 0;
    const cashNeeded = Math.max(0, minDep - htb) + stamp + fees;
    const loan = Math.max(0, offer - minDep);
    const monthly = monthlyMortgage(loan, rate, term);
    const ltiMult = status === 'ftb' ? 4.0 : 3.5;
    const minIncome = loan / ltiMult;

    const pctRank = estimatePercentile(offer, a);
    const vsMed = a && a.med26 ? ((offer - a.med26) / a.med26 * 100) : 0;

    const htbNote = htbEligible
      ? t(`Eligible: up to ${eur(htb)} (post-7 Oct 2026 €35k cap)`, `符合条件：可抵扣 ${eur(htb)}（2026年10月7日起上限 €3.5万）`)
      : (status === 'ftb' && pType === 'new' && offer > 500000)
        ? t('Ineligible: price exceeds €500,000 HTB cap', '不符合：房价超过 €500,000 HTB 上限')
        : t('€0 (HTB applies to First-Time Buyer new builds ≤ €500k)', '€0（仅首次购房者买 ≤€50万 新房可享）');

    const areaLine = a
      ? t(
          `In <strong>${a.name}</strong> (2026 PPR: ${a.n26.toLocaleString()} sales, median <strong>${eur(a.med26)}</strong>, middle 50% ${eur(a.q25_26)}–${eur(a.q75_26)}, YoY ${pct(a.yoy)}), your bid of <strong>${eur(offer)}</strong> sits around the <strong>${pctRank}</strong> sold percentile (${pct(vsMed)} vs local median).`,
          `在 <strong>${a.name}</strong>（2026官方成交 ${a.n26.toLocaleString()} 套，中位价 <strong>${eur(a.med26)}</strong>，中间50%区间 ${eur(a.q25_26)}–${eur(a.q75_26)}，同比 ${pct(a.yoy)}），你出价 <strong>${eur(offer)}</strong> 大约位于当地真实成交的第 <strong>${pctRank}</strong> 分位（较中位价 ${pct(vsMed)}）。`
        )
      : '';

    const scenarios = [-3, 0, 2.6, 6.8].map(sp => {
      const pr = Math.round(asking * (1 + sp / 100));
      const sd = calcStampDuty(pr);
      const ln = Math.round(pr * (1 - minDepPct));
      const mo = monthlyMortgage(ln, rate, term);
      const lbl = sp === -3 ? t('Under-asking (-3%)', '压价试探 (-3%)')
        : sp === 0 ? t('At Asking (0%)', '按挂牌价 (0%)')
        : sp === 2.6 ? t('Daft Q3 2026 Avg (+2.6%)', '2026三季度均值 (+2.6%)')
        : t('2025 Bidding Peak (+6.8%)', '2025抢房高点 (+6.8%)');
      return `<tr><td>${lbl}</td><td class="num">${eur(pr)}</td><td class="num">${eur(sd)}</td><td class="num">${eur(mo)}/mo</td></tr>`;
    }).join('');

    out.innerHTML = `
      <div class="callout">${areaLine}</div>
      <div class="out-grid">
        <div class="out-box highlight">
          <div class="out-k">${t('Planned Offer Price', '计划出价')}</div>
          <div class="out-v">${eur(offer)}</div>
          <div class="out-s">${t('Asking', '挂牌')} ${eur(asking)} (${pct(bidPct)})</div>
        </div>
        <div class="out-box highlight">
          <div class="out-k">${t('Upfront Cash Needed', '实际需准备现金')}</div>
          <div class="out-v">${eur(cashNeeded)}</div>
          <div class="out-s">${t('Deposit − HTB + Stamp + Fees', '首付 − HTB退税 + 印花税 + 杂费')}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Stamp Duty (2026 Rates)', '印花税（2026税率）')}</div>
          <div class="out-v">${eur(stamp)}</div>
          <div class="out-s">1% ≤€1M · 2% €1M–1.5M · 6% >€1.5M</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Help to Buy (HTB)', '首次购房新房退税 (HTB)')}</div>
          <div class="out-v">${eur(htb)}</div>
          <div class="out-s">${htbNote}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Est. Monthly Mortgage', '预计月供')}</div>
          <div class="out-v">${eur(monthly)}</div>
          <div class="out-s">${t('Loan', '贷款')} ${eur(loan)} · ${rate}% · ${term}y</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Central Bank Income Floor', '央行收入门槛（LTI）')}</div>
          <div class="out-v">${status === 'investor' ? '—' : eur(minIncome)}</div>
          <div class="out-s">${status === 'investor' ? t('Investor assessed on rental stress test', '投资房按租金压力测试审批') : t(`At ${ltiMult}× gross household income`, `按家庭税前年收入 ${ltiMult} 倍估算`)}</div>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr>
            <th>${t('2026 Bidding Scenario', '2026 出价情景对照')}</th>
            <th class="num">${t('Purchase Price', '成交价')}</th>
            <th class="num">${t('Stamp Duty', '印花税')}</th>
            <th class="num">${t('Monthly Repayment', '月供')}</th>
          </tr></thead>
          <tbody>${scenarios}</tbody>
        </table>
      </div>`;
  }

  function simulateLandlord(params, annualPriceGrowthPct) {
    const { val, origCost, mortBal, mortRate, mortYrs, rent0, rentCap, costs, lpt, taxRate, agentPct, altRate } = params;
    const legalSell = 2500;

    // Path A: Sell Today
    const sellCostNow = val * (agentPct / 100) * 1.23 + legalSell;
    const gainNow = Math.max(0, val - origCost - sellCostNow);
    const cgtNow = Math.max(0, gainNow - 1270) * 0.33;
    const netNow = Math.max(0, val - sellCostNow - cgtNow - mortBal);
    const wealthSell6y = netNow * Math.pow(1 + altRate / 100, 6);

    // Path B: Keep & Rent for 6-Year TMD
    let bal = mortBal;
    const annualPmt = bal > 0 ? monthlyMortgage(bal, mortRate, mortYrs) * 12 : 0;
    const r = mortRate / 100;
    const incomeTaxPortion = taxRate >= 45 ? 0.40 : 0.20;
    let cumCash = 0;
    let yr1NetCash = 0;
    let yr1Tax = 0;
    for (let yr = 1; yr <= 6; yr++) {
      const grossRent = rent0 * 12 * Math.pow(1 + Math.min(rentCap, 2.0) / 100, yr - 1);
      const opCost = costs * Math.pow(1.02, yr - 1);
      const interest = bal > 0 ? bal * r : 0;
      const pmt = bal > 0 ? Math.min(annualPmt, bal + interest) : 0;
      const principalPaid = Math.max(0, pmt - interest);
      bal = Math.max(0, bal - principalPaid);

      const taxable = Math.max(0, grossRent - opCost - interest);
      // Revenue.ie RPRIR: €1,000 max in 2026 & 2027 (Years 1–2), capped at 20% of profit & Income Tax
      const rprir = (yr <= 2 && taxable > 0) ? Math.min(1000, taxable * 0.20, taxable * incomeTaxPortion) : 0;
      const taxDue = Math.max(0, taxable * (taxRate / 100) - rprir);
      const netCash = grossRent - opCost - lpt - pmt - taxDue;
      if (yr === 1) { yr1NetCash = netCash; yr1Tax = taxDue; }
      // Reinvest positive annual cashflow at altRate (or compound shortfall at altRate)
      cumCash = cumCash * (1 + altRate / 100) + netCash;
    }
    const val6 = val * Math.pow(1 + annualPriceGrowthPct / 100, 6);
    const sellCost6 = val6 * (agentPct / 100) * 1.23 + legalSell;
    const gain6 = Math.max(0, val6 - origCost - sellCost6);
    const cgt6 = Math.max(0, gain6 - 1270) * 0.33;
    const netSale6 = val6 - sellCost6 - cgt6 - bal;
    const wealthKeep6y = cumCash + netSale6;

    return { sellCostNow, cgtNow, netNow, wealthSell6y, yr1NetCash, yr1Tax, cumCash, val6, cgt6, bal, wealthKeep6y };
  }

  function renderLandlordCalc() {
    const out = document.getElementById('landlordOut');
    if (!out) return;
    const params = {
      val: parseFloat(document.getElementById('lValue').value) || 0,
      origCost: parseFloat(document.getElementById('lOrigCost').value) || 0,
      mortBal: parseFloat(document.getElementById('lMortBal').value) || 0,
      mortRate: parseFloat(document.getElementById('lMortRate').value) || 0,
      mortYrs: parseInt(document.getElementById('lMortYrs').value, 10) || 15,
      rent0: parseFloat(document.getElementById('lRent').value) || 0,
      rentCap: Math.min(2.0, Math.max(0, parseFloat(document.getElementById('lRentCap').value) || 0)),
      costs: parseFloat(document.getElementById('lCosts').value) || 0,
      lpt: parseFloat(document.getElementById('lLpt').value) || 0,
      taxRate: parseFloat(document.getElementById('lTaxRate').value) || 52,
      agentPct: parseFloat(document.getElementById('lAgentPct').value) || 1.5,
      altRate: parseFloat(document.getElementById('lAltRate').value) || 3.5,
    };

    const base2 = simulateLandlord(params, 2.0);
    // Find break-even annual house-price growth via binary search (-10% to +15%)
    let lo = -10.0, hi = 15.0;
    for (let i = 0; i < 30; i++) {
      const mid = (lo + hi) / 2;
      const sim = simulateLandlord(params, mid);
      if (sim.wealthKeep6y >= sim.wealthSell6y) hi = mid; else lo = mid;
    }
    const breakeven = (lo + hi) / 2;

    const rows = [-2, 0, 2, 4, 6].map(g => {
      const s = simulateLandlord(params, g);
      const diff = s.wealthKeep6y - s.wealthSell6y;
      const cls = diff >= 0 ? 'neg' : 'pos';
      const winner = diff >= 0 ? t('Keep wins', '留房更划算') : t('Sell wins', '卖出更划算');
      return `<tr>
        <td>${g >= 0 ? '+' + g : g}% / yr</td>
        <td class="num">${eur(s.val6)}</td>
        <td class="num">${eur(s.wealthKeep6y)}</td>
        <td class="num">${eur(s.wealthSell6y)}</td>
        <td class="num ${cls}">${diff >= 0 ? '+' : ''}${eur(diff)} (${winner})</td>
      </tr>`;
    }).join('');

    out.innerHTML = `
      <div class="callout">${t(
        `Break-even house-price growth: your property needs to appreciate by at least <strong>${breakeven.toFixed(2)}% per year</strong> over the 6-year tenancy just to match selling today and investing the net proceeds at ${params.altRate}% after tax. (Note: Dublin 2026 official PPR median growth is +0.81%.)`,
        `盈亏平衡房价涨幅：在未来 6 年租期内，你的房子每年至少要上涨 <strong>${breakeven.toFixed(2)}%</strong>，才能打平“现在卖掉并把税后净现金按 ${params.altRate}% 税后年化理财”的收益。（参考：都柏林 2026 官方真实成交中位价同比涨幅为 +0.81%。）`
      )}</div>
      <div class="out-grid">
        <div class="out-box highlight">
          <div class="out-k">${t('Net Cash if Sold Today', '现在卖出税后净到手')}</div>
          <div class="out-v">${eur(base2.netNow)}</div>
          <div class="out-s">CGT ${eur(base2.cgtNow)} · ${t('Selling costs', '卖房费用')} ${eur(base2.sellCostNow)}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('Year 1 After-Tax Rental Cashflow', '第 1 年税后净现金流')}</div>
          <div class="out-v">${base2.yr1NetCash >= 0 ? '+' : ''}${eur(base2.yr1NetCash)}</div>
          <div class="out-s">${t('Year 1 tax (after €1k RPRIR)', '第1年税额（已扣€1千RPRIR）')}: ${eur(base2.yr1Tax)}</div>
        </div>
        <div class="out-box">
          <div class="out-k">${t('6-Yr Break-Even Price Growth', '6 年持有盈亏平衡年涨幅')}</div>
          <div class="out-v">${breakeven.toFixed(2)}% / yr</div>
          <div class="out-s">${t('vs selling & earning', '对比卖出后年化')} ${params.altRate}%</div>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr>
            <th>${t('Annual House Price Growth', '假设年房价涨幅')}</th>
            <th class="num">${t('Year-6 Value', '6年后房价')}</th>
            <th class="num">${t('Keep 6 Yrs Net Wealth', '留房6年总净值')}</th>
            <th class="num">${t('Sell Now Net Wealth', '现卖理财6年净值')}</th>
            <th class="num">${t('Difference (Keep − Sell)', '差额（留 − 卖）')}</th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function initAreaTable() {
    const table = document.getElementById('areasTable');
    if (!table) return;
    const tbody = table.querySelector('tbody');
    const search = document.getElementById('areaSearch');
    const filterBtns = document.querySelectorAll('[data-filter]');
    let activeKind = 'all';

    function applyFilter() {
      const q = (search ? search.value : '').trim().toLowerCase();
      tbody.querySelectorAll('tr').forEach(tr => {
        const k = tr.getAttribute('data-kind');
        const nm = tr.getAttribute('data-name') || '';
        const okKind = activeKind === 'all' || k === activeKind;
        const okQ = !q || nm.includes(q);
        tr.style.display = (okKind && okQ) ? '' : 'none';
      });
    }

    if (search) search.addEventListener('input', applyFilter);
    filterBtns.forEach(b => b.addEventListener('click', () => {
      filterBtns.forEach(x => x.classList.remove('active'));
      b.classList.add('active');
      activeKind = b.getAttribute('data-filter');
      applyFilter();
    }));

    // Sortable columns
    table.querySelectorAll('th[data-sort]').forEach(th => {
      let dir = -1;
      th.addEventListener('click', () => {
        dir = -dir;
        const key = th.getAttribute('data-sort');
        const rows = Array.from(tbody.querySelectorAll('tr'));
        rows.sort((ra, rb) => {
          if (key === 'name') {
            return dir * ra.getAttribute('data-name').localeCompare(rb.getAttribute('data-name'));
          }
          return dir * (parseFloat(ra.getAttribute('data-' + key)) - parseFloat(rb.getAttribute('data-' + key)));
        });
        rows.forEach(r => tbody.appendChild(r));
      });
    });
  }

  function initRecentSearch() {
    const inp = document.getElementById('saleSearch');
    const tbl = document.getElementById('recentSalesTable');
    if (!inp || !tbl) return;
    inp.addEventListener('input', () => {
      const q = inp.value.trim().toLowerCase();
      tbl.querySelectorAll('tbody tr').forEach(tr => {
        tr.style.display = (!q || (tr.getAttribute('data-q') || '').includes(q)) ? '' : 'none';
      });
    });
  }

  function wireCalculators() {
    const bInputs = ['bArea', 'bAsking', 'bBidPct', 'bType', 'bStatus', 'bTax4y', 'bRate', 'bTerm', 'bFees'];
    bInputs.forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener('input', () => {
        if (id === 'bArea' && areasBySlug[el.value]) {
          document.getElementById('bAsking').value = Math.round(areasBySlug[el.value].med26 / 5000) * 5000;
        }
        renderBuyerCalc();
      });
      el.addEventListener('change', () => {
        if (id === 'bArea' && areasBySlug[el.value]) {
          document.getElementById('bAsking').value = Math.round(areasBySlug[el.value].med26 / 5000) * 5000;
        }
        renderBuyerCalc();
      });
    });

    const lInputs = ['lValue', 'lOrigCost', 'lMortBal', 'lMortRate', 'lMortYrs', 'lRent', 'lRentCap', 'lCosts', 'lLpt', 'lTaxRate', 'lAgentPct', 'lAltRate'];
    lInputs.forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener('input', renderLandlordCalc);
      el.addEventListener('change', renderLandlordCalc);
    });

    function fillLandlordArea(slug) {
      const a = areasBySlug[slug];
      if (!a) return;
      const vEl = document.getElementById('lValue');
      const rEl = document.getElementById('lRent');
      const cEl = document.getElementById('lOrigCost');
      if (vEl && a.med26) vEl.value = Math.round(a.med26 / 5000) * 5000;
      if (cEl && a.med26) cEl.value = Math.round((a.med26 * 0.7) / 5000) * 5000;
      if (rEl && a.rtb_rent) rEl.value = Math.round(a.rtb_rent / 25) * 25;
      renderLandlordCalc();
    }

    const lArea = document.getElementById('lArea');
    if (lArea) {
      lArea.addEventListener('change', () => fillLandlordArea(lArea.value));
    }

    // Respect ?area=<slug> URL param on buyer & landlord calculator pages
    const params = new URLSearchParams(window.location.search);
    const reqArea = params.get('area');
    const bArea = document.getElementById('bArea');
    if (reqArea && bArea && areasBySlug[reqArea]) {
      bArea.value = reqArea;
      document.getElementById('bAsking').value = Math.round(areasBySlug[reqArea].med26 / 5000) * 5000;
    }
    if (reqArea && lArea && areasBySlug[reqArea]) {
      lArea.value = reqArea;
      fillLandlordArea(reqArea);
    }
  }

  function boot() {
    const langBtn = document.getElementById('langToggle');
    if (langBtn) {
      langBtn.addEventListener('click', () => {
        lang = lang === 'en' ? 'zh' : 'en';
        localStorage.setItem('ie_lang', lang);
        applyLang();
      });
    }
    initAreaTable();
    initRecentSearch();

    if (window.IE_AREAS) {
      window.IE_AREAS.forEach(a => { areasBySlug[a.slug] = a; });
      wireCalculators();
      applyLang();
      return;
    }
    const dataPath = document.body.getAttribute('data-areas-json');
    if (dataPath) {
      fetch(dataPath).then(r => r.json()).then(list => {
        list.forEach(a => { areasBySlug[a.slug] = a; });
        wireCalculators();
        applyLang();
      }).catch(() => applyLang());
    } else {
      applyLang();
    }
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
