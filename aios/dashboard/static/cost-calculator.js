// Cost calculator — shared by /dashboard/admin/cost-calculator and the
// public home page. Expects the c-*/r-* element ids both pages render.
// Backend (cost_estimator) is the single source of truth for all math.
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var form = $('calc-form');
  if (!form) return;
  var endpoint = form.dataset.endpoint || '/dashboard/admin/cost-estimate';
  var modelsEndpoint = form.dataset.modelsEndpoint || '';
  var timer = null;

  async function fillModels() {
    if (!modelsEndpoint) return;
    var base = $('c-base'), think = $('c-thinking');
    if (!base || !think || base.options.length) return;
    try {
      var r = await fetch(modelsEndpoint);
      var d = await r.json();
      (d.models || []).forEach(function (m) {
        var id = typeof m === 'string' ? m : m.id;
        var label = id + (id.endsWith(':free') ? ' ($0 hoje — free tier)' : '');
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

  function params() {
    return new URLSearchParams({
      clients: val('c-clients', 20), msgs_per_client: val('c-msgs', 500),
      followup_pct: pct('c-followup'), marketing_pct: pct('c-marketing'),
      calls_per_turn: val('c-calls', 2),
      input_tokens: val('c-input', 4000), output_tokens: val('c-output', 300),
      base_model: val('c-base', 'openai/gpt-6-luna'),
      thinking_model: val('c-thinking', 'openai/gpt-6-sol'),
      thinking_share: pct('c-share'),
      wa_provider: val('c-provider', 'meta'),
      overhead_pct: pct('c-overhead'),
      employees: val('c-employees', 0),
      monthly_wage_brl: val('c-wage', 1621),
      wage_multiplier: val('c-multiplier', 1.0)
    });
  }

  function fmt(n) { return Number(n).toLocaleString('pt-BR'); }

  async function recalc() {
    var err = $('r-error'); if (err) err.textContent = '';
    try {
      var r = await fetch(endpoint + '?' + params().toString());
      var d = await r.json();
      if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
      if ($('r-total')) $('r-total').textContent = '$' + fmt(d.total_usd);
      if ($('r-total-brl')) $('r-total-brl').textContent = 'R$ ' + fmt(d.total_brl);
      if ($('r-per-client')) $('r-per-client').textContent = '$' + fmt(d.total_usd_per_client) + ' (R$ ' + fmt(d.total_brl_per_client) + ')';
      if ($('r-tokens')) $('r-tokens').textContent = fmt(d.tokens_per_client);
      if ($('r-llm')) $('r-llm').textContent = '$' + fmt(d.llm_usd);
      if ($('r-wa')) $('r-wa').textContent = '$' + fmt(d.wa.cost_usd) + ' (R$ ' + fmt(d.wa.cost_brl) + ')';
      if ($('r-wa-detail')) $('r-wa-detail').textContent = 'Envios: ' + fmt(d.wa.sends) +
        ' · service ' + fmt(d.wa.service_msgs) + ' · utility ' + fmt(d.wa.utility_msgs) +
        ' · marketing ' + fmt(d.wa.marketing_msgs) + ' · provider ' + d.wa.provider;
      if ($('r-plan')) $('r-plan').textContent = d.fitting_plan
        ? ('Plano AIOS que cobre o uso/cliente: ' + d.fitting_plan)
        : 'Nenhum plano cobre o uso/cliente — BYOK do cliente ou plano sob medida.';
      if ($('r-turns')) $('r-turns').textContent = 'Turnos/mês: ' + fmt(d.total_turns) +
        ' (inbound ' + fmt(d.turns) + ' + follow-ups ' + fmt(d.followup_turns) + ')';
      if ($('r-team') && $('r-team-pct') && $('r-team-equiv')) {
        if (d.team) {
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
  fillModels().then(recalc);
})();
