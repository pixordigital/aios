// Cost calculator — shared by /dashboard/cost-calculator and the
// public home page. Expects the c-*/r-* element ids both pages render.
// Backend (cost_estimator) is the single source of truth for all math.
// Saved scenarios (dashboard only): form[data-scenarios] opts in.
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var form = $('calc-form');
  if (!form) return;
  var endpoint = form.dataset.endpoint || '/dashboard/cost-estimate';
  var modelsEndpoint = form.dataset.modelsEndpoint || '';
  var scenariosBase = form.dataset.scenarios || '';
  var timer = null;

  // Public home in Spanish (aios_lang=es): values in US$, wage compared to
  // the US minimum wage. Dashboard (endpoint not /api/...) stays PT/BRL.
  // 1257 mirrors cost_estimator.US_MINIMUM_WAGE_MONTHLY_USD (1256.67) rounded.
  var esUsd = false;
  try { esUsd = endpoint.indexOf('/api/') === 0 && localStorage.getItem('aios_lang') === 'es'; } catch (e) { /* no storage */ }
  if (esUsd) { var w = $('c-wage'); if (w) w.value = '1257'; }

  async function fillModels() {
    if (!modelsEndpoint) return;
    var base = $('c-base'), think = $('c-thinking');
    if (!base || !think || base.options.length) return;
    try {
      var r = await fetch(modelsEndpoint);
      var d = await r.json();
      (d.models || []).forEach(function (m) {
        var id = typeof m === 'string' ? m : m.id;
        var label = id + (id.endsWith(':free') ? (esUsd ? ' ($0 hoy — free tier)' : ' ($0 hoje — free tier)') : '');
        var ob = new Option(label, id);
        var ot = new Option(label, id);
        if (id === 'openai/gpt-6-luna') ob.selected = true;
        if (id === 'openai/gpt-6-sol') ot.selected = true;
        base.add(ob); think.add(ot);
      });
    } catch (e) { /* dashboard page already renders options server-side */ }
  }

  function val(id, fallback) {
    var el = $(id);
    return el ? el.value : fallback;
  }
  function pct(id) { return (parseFloat(val(id, '0')) || 0) / 100; }

  // param key -> [element id, multiplier from UI value to param value]
  var FIELDS = {
    clients: ['c-clients', 1], msgs_per_client: ['c-msgs', 1],
    followup_pct: ['c-followup', 0.01], marketing_pct: ['c-marketing', 0.01],
    calls_per_turn: ['c-calls', 1], input_tokens: ['c-input', 1],
    output_tokens: ['c-output', 1], base_model: ['c-base', 1],
    thinking_model: ['c-thinking', 1], thinking_share: ['c-share', 0.01],
    wa_provider: ['c-provider', 1], overhead_pct: ['c-overhead', 0.01],
    employees: ['c-employees', 1], monthly_wage_brl: ['c-wage', 1],
    wage_multiplier: ['c-multiplier', 1]
  };

  function paramsObject() {
    var o = {};
    Object.keys(FIELDS).forEach(function (k) {
      var f = FIELDS[k], el = $(f[0]);
      if (!el) return;
      o[esUsd && k === 'monthly_wage_brl' ? 'monthly_wage_usd' : k] = f[1] === 1 ? el.value : (parseFloat(el.value) || 0) * f[1];
    });
    return o;
  }

  function params() { return new URLSearchParams(paramsObject()); }

  function applyParams(p) {
    Object.keys(FIELDS).forEach(function (k) {
      if (!(k in p)) return;
      var f = FIELDS[k], el = $(f[0]);
      if (!el) return;
      var v = parseFloat(p[k]);
      el.value = f[1] === 1 ? p[k] : (isNaN(v) ? el.value : v / f[1]);
    });
  }

  function fmt(n) { return Number(n).toLocaleString(esUsd ? 'es-US' : 'pt-BR'); }

  async function recalc() {
    var err = $('r-error'); if (err) err.textContent = '';
    try {
      var r = await fetch(endpoint + '?' + params().toString());
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      if ($('r-total')) $('r-total').textContent = esUsd ? 'US$ ' + fmt(d.total_usd) : '$' + fmt(d.total_usd);
      if ($('r-total-brl')) {
        if (esUsd) { var row = $('r-total-brl').parentElement; if (row) row.style.display = 'none'; }
        else $('r-total-brl').textContent = 'R$ ' + fmt(d.total_brl);
      }
      if ($('r-per-client')) $('r-per-client').textContent = '$' + fmt(d.total_usd_per_client) + (esUsd ? '' : ' (R$ ' + fmt(d.total_brl_per_client) + ')');
      if ($('r-tokens')) $('r-tokens').textContent = fmt(d.tokens_per_client);
      if ($('r-llm')) $('r-llm').textContent = '$' + fmt(d.llm_usd);
      if ($('r-wa')) $('r-wa').textContent = '$' + fmt(d.wa.cost_usd) + (esUsd ? '' : ' (R$ ' + fmt(d.wa.cost_brl) + ')');
      if ($('r-wa-detail')) $('r-wa-detail').textContent = (esUsd ? 'Envíos: ' : 'Envios: ') + fmt(d.wa.sends) +
        ' · service ' + fmt(d.wa.service_msgs) + ' · utility ' + fmt(d.wa.utility_msgs) +
        ' · marketing ' + fmt(d.wa.marketing_msgs) + ' · provider ' + d.wa.provider;
      if ($('r-plan')) $('r-plan').textContent = d.fitting_plan
        ? ((esUsd ? 'Plan AIOS que cubre el uso/cliente: ' : 'Plano AIOS que cobre o uso/cliente: ') + d.fitting_plan)
        : (esUsd ? 'Ningún plan cubre el uso/cliente — BYOK del cliente o plan a medida.'
                 : 'Nenhum plano cobre o uso/cliente — BYOK do cliente ou plano sob medida.');
      if ($('r-turns')) $('r-turns').textContent = (esUsd ? 'Turnos/mes: ' : 'Turnos/mês: ') + fmt(d.total_turns) +
        ' (inbound ' + fmt(d.turns) + (esUsd ? ' + seguimientos ' : ' + follow-ups ') + fmt(d.followup_turns) + ')';
      if ($('r-team') && $('r-team-pct') && $('r-team-equiv')) {
        if (d.team && esUsd && d.team.monthly_cost_usd != null) {
          $('r-team').textContent = 'US$ ' + fmt(d.team.monthly_cost_usd) + '/mes (' + d.team.employees +
            ' × US$ ' + fmt(d.team.monthly_wage_usd) + (d.team.wage_multiplier !== 1 ? ' × ' + d.team.wage_multiplier : '') + ')';
          $('r-team-pct').textContent = d.team.pct_of_team_usd == null ? '—' : d.team.pct_of_team_usd + '% del costo del equipo';
          $('r-team-equiv').textContent = d.team.equivalent_employees_usd == null ? '—'
            : '≈ ' + d.team.equivalent_employees_usd + ' empleado(s) equivale(n) al costo del agente — diferencia anual vs equipo: US$ ' + fmt(d.team.annual_diff_usd);
        } else if (d.team) {
          $('r-team').textContent = 'R$ ' + fmt(d.team.monthly_cost_brl) + '/mês (' + d.team.employees +
            ' × R$ ' + fmt(d.team.monthly_wage_brl) + (d.team.wage_multiplier !== 1 ? ' × ' + d.team.wage_multiplier : '') + ')';
          $('r-team-pct').textContent = d.team.pct_of_team + '% do custo da equipe';
          $('r-team-equiv').textContent = '≈ ' + d.team.equivalent_employees + ' funcionário(s) equivale(m) ao custo do agente — diferença anual vs equipe: R$ ' + fmt(d.team.annual_diff_brl);
        } else {
          $('r-team').textContent = '—'; $('r-team-pct').textContent = '—'; $('r-team-equiv').textContent = '—';
        }
      }
    } catch (e) { if (err) err.textContent = 'Erro: ' + e.message; }
  }

  function schedule() { clearTimeout(timer); timer = setTimeout(recalc, 250); }
  form.querySelectorAll('input, select').forEach(function (el) {
    el.addEventListener('input', schedule); el.addEventListener('change', schedule);
  });
  document.querySelectorAll('[data-preset]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      if (btn.dataset.preset === 'heavy') {
        var m = $('c-msgs'); if (m) m.value = 2000;
        var c = $('c-calls'); if (c) c.value = 3;
        var i = $('c-input'); if (i) i.value = 6000;
      } else {
        var m2 = $('c-msgs'); if (m2) m2.value = 500;
        var c2 = $('c-calls'); if (c2) c2.value = 2;
        var i2 = $('c-input'); if (i2) i2.value = 4000;
      }
      schedule();
    });
  });

  // Saved scenarios (dashboard only — home page has no data-scenarios).
  var savedScenarios = [];
  function renderScenarioList(selectName) {
    var list = $('scenario-list');
    if (!list) return;
    list.innerHTML = '<option value="">—</option>';
    savedScenarios.forEach(function (s) {
      var o = new Option(s.name, s.name);
      if (s.name === selectName) o.selected = true;
      list.add(o);
    });
  }
  function scenarioStatus(msg) { var el = $('scenario-status'); if (el) el.textContent = msg; }
  async function loadScenarios() {
    var list = $('scenario-list');
    if (!scenariosBase || !list) return;
    try {
      var r = await fetch(scenariosBase);
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      savedScenarios = d.scenarios || [];
      renderScenarioList('');
    } catch (e) { scenarioStatus('Erro ao carregar cenários'); }
  }
  async function saveScenario() {
    var nameEl = $('c-scenario-name');
    var name = nameEl ? nameEl.value.trim() : '';
    if (!name) { scenarioStatus('Dê um nome ao cenário'); return; }
    try {
      var r = await fetch(scenariosBase, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name, params: paramsObject() })
      });
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      savedScenarios = d.scenarios || [];
      renderScenarioList(name);
      scenarioStatus('Salvo');
    } catch (e) { scenarioStatus('Erro: ' + e.message); }
  }
  async function deleteScenario() {
    var list = $('scenario-list');
    var name = list ? list.value : '';
    if (!name) { scenarioStatus('Selecione um cenário'); return; }
    try {
      var r = await fetch(scenariosBase + '/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name })
      });
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      savedScenarios = d.scenarios || [];
      renderScenarioList('');
      scenarioStatus('Excluído');
    } catch (e) { scenarioStatus('Erro: ' + e.message); }
  }
  if (scenariosBase && $('scenario-save')) {
    $('scenario-save').addEventListener('click', saveScenario);
    $('scenario-delete').addEventListener('click', deleteScenario);
    $('scenario-list').addEventListener('change', function () {
      var s = savedScenarios.find(function (x) { return x.name === this.value; });
      if (s) { applyParams(s.params); var n = $('c-scenario-name'); if (n) n.value = s.name; schedule(); }
    });
    loadScenarios();
  }

  fillModels().then(recalc);
})();
