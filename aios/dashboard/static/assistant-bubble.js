(function () {
    var btn = document.getElementById('assistant-bubble-btn');
    var panel = document.getElementById('assistant-panel');
    var msgsEl = document.getElementById('assistant-msgs');
    var form = document.getElementById('assistant-form');
    var input = document.getElementById('assistant-input');
    var sendBtn = document.getElementById('assistant-send');
    var closeBtn = document.getElementById('assistant-close');
    if (!btn || !panel || !msgsEl || !form || !input || !sendBtn) return;

    var seen = new Set();
    var cursor = '';
    var timer = null;
    var polling = false;
    var statusLoaded = false;
    var hasAgent = true;
    var sending = false;

    function scrollBottom() { msgsEl.scrollTop = msgsEl.scrollHeight; }

    function renderMsg(m) {
        if (!m || !m.id || seen.has(m.id)) return null;
        seen.add(m.id);
        var d = document.createElement('div');
        d.className = 'assistant-msg ' + (m.role === 'user' ? 'user' : 'assistant');
        d.textContent = m.content || '';
        msgsEl.appendChild(d);
        if (m.created_at && m.created_at > cursor) cursor = m.created_at;
        scrollBottom();
        return d;
    }

    function addNote(text) {
        var d = document.createElement('div');
        d.className = 'assistant-msg assistant';
        d.textContent = text;
        msgsEl.appendChild(d);
        scrollBottom();
    }

    function poll() {
        if (!panel.classList.contains('open') || polling || !hasAgent) return;
        polling = true;
        var url = '/dashboard/assistant/messages?limit=50' +
            (cursor ? '&after_ts=' + encodeURIComponent(cursor) : '');
        fetch(url, { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (j) {
                if (j && j.messages) j.messages.forEach(renderMsg);
            })
            .catch(function () {})
            .then(function () { polling = false; });
    }

    function startPolling() {
        stopPolling();
        poll();
        timer = setInterval(poll, 2500);
    }

    function stopPolling() {
        if (timer) { clearInterval(timer); timer = null; }
    }

    function openPanel() {
        panel.classList.add('open');
        btn.setAttribute('aria-expanded', 'true');
        if (!statusLoaded) {
            statusLoaded = true;
            fetch('/dashboard/assistant/status', { headers: { 'Accept': 'application/json' } })
                .then(function (r) { return r.json(); })
                .then(function (s) {
                    if (!s.has_agent) {
                        hasAgent = false;
                        addNote('Crie o agente Assistente pessoal (template personal_assistant) para conversar aqui.');
                        input.disabled = true;
                        sendBtn.disabled = true;
                        return;
                    }
                    startPolling();
                })
                .catch(function () { startPolling(); });
        } else if (hasAgent) {
            startPolling();
        }
        input.focus();
    }

    function closePanel() {
        panel.classList.remove('open');
        btn.setAttribute('aria-expanded', 'false');
        stopPolling();
    }

    function send(text) {
        if (sending || !hasAgent) return;
        sending = true;
        var tmpId = 'tmp-' + Date.now();
        var el = renderMsg({ id: tmpId, role: 'user', content: text, created_at: null });
        fetch('/dashboard/assistant/message', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
            body: JSON.stringify({ content: text })
        })
            .then(function (r) {
                if (!r.ok) throw new Error('send failed: ' + r.status);
                return r.json();
            })
            .then(function () {
                if (el) el.remove();
                seen.delete(tmpId);
                poll();
            })
            .catch(function () {
                if (el) el.remove();
                seen.delete(tmpId);
                input.value = text;
            })
            .then(function () { sending = false; input.focus(); });
    }

    btn.addEventListener('click', function () {
        if (panel.classList.contains('open')) closePanel(); else openPanel();
    });
    if (closeBtn) closeBtn.addEventListener('click', closePanel);
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && panel.classList.contains('open')) closePanel();
    });
    form.addEventListener('submit', function (e) {
        e.preventDefault();
        var text = input.value.trim();
        if (!text) return;
        input.value = '';
        send(text);
    });
    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            form.dispatchEvent(new Event('submit', { cancelable: true }));
        }
    });
})();
