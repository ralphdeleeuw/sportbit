    // fysio.js — Fysio OREC (dinsdag): vrije tijden tonen, boeken en afmelden.
    // De tijden komen uit sportbit_state.json → fysio (sync_fysio in autosignup.py).
    // Een keuze gaat als aanvraag naar fysio_requests.json; de workflow voert hem uit in Huppa.
    let fysioData = null;     // {updated_at, slots: [{date, time, end, available, status}], errors}
    let fysioRequests = {};   // {"YYYY-MM-DD_HH:MM": {action, requested_at}}
    let _fysioOpen = false;

    function parseFysio(files) {
      try { fysioData = JSON.parse(files['sportbit_state.json']?.content || '{}').fysio || null; }
      catch (_) { fysioData = null; }
      try { fysioRequests = JSON.parse(files['fysio_requests.json']?.content || '{}') || {}; }
      catch (_) { fysioRequests = {}; }
    }

    // Wat er met een tijd aan de hand is: free, booked, waitlist, full, booking of cancelling.
    function _fysioStatus(slot) {
      const req = fysioRequests[`${slot.date}_${slot.time}`];
      if (req?.action === 'cancel' && slot.status === 'booked') return 'cancelling';
      if (req?.action === 'book' && slot.status !== 'booked') return 'booking';
      return slot.status;
    }

    function renderFysioCard() {
      const slots = (fysioData?.slots || []).filter(s => isUpcoming(s.date, s.time));
      const free = slots.filter(s => _fysioStatus(s) === 'free').length;
      const next = slots.find(s => _fysioStatus(s) === 'booked');
      const summary = next ? `Volgende: ${formatDate(next.date)} ${next.time}`
        : slots.length ? `${free} vrije tijd${free === 1 ? '' : 'en'}` : 'Tijden ophalen';

      const byDate = {};
      slots.forEach(s => (byDate[s.date] ||= []).push(s));
      const days = Object.entries(byDate).map(([date, list]) => {
        const chips = list.map(_renderFysioChip).join('');
        const errors = list.map(s => [s.time, (fysioData.errors || {})[`${date}_${s.time}`]])
          .filter(([, e]) => e).map(([t, e]) => `<div class="fysio-error">${t}: ${escapeHtml(e)}</div>`).join('');
        return `<div class="fysio-day">
          <div class="fysio-date">${formatDate(date)} <span>${relativeDay(date)}</span></div>
          <div class="fysio-chips">${chips || '<span class="fysio-none">Vol</span>'}</div>${errors}
        </div>`;
      }).join('');

      return `<details class="fysio-card" ${_fysioOpen ? 'open' : ''} ontoggle="_fysioOpen=this.open">
        <summary><span class="fysio-title">Fysio OREC</span><span class="fysio-summary">${summary}</span></summary>
        ${days || '<div class="fysio-none">Nog geen tijden opgehaald.</div>'}
        <div class="fysio-foot">
          <span>Kost geen credit${fysioData?.updated_at ? ` · bijgewerkt ${relTime(fysioData.updated_at)}` : ''}</span>
          <button class="niet-gedaan-btn" onclick="_runFysio()">Tijden verversen</button>
        </div>
      </details>`;
    }

    function _renderFysioChip(slot) {
      const status = _fysioStatus(slot);
      if (status === 'full') return '';
      const labels = {
        free: ['', 'Vrij'], booked: ['✓ ', 'Geboekt, tik om af te melden'], waitlist: ['', 'Wachtlijst'],
        booking: ['⏳ ', 'Aangevraagd, tik om in te trekken'], cancelling: ['⏳ ', 'Wordt afgemeld'],
      };
      const [icon, title] = labels[status] || labels.free;
      const locked = status === 'cancelling' || status === 'waitlist';
      return `<button class="fysio-chip ${status}" title="${title}" aria-label="${slot.time}, ${title}"
        ${locked ? 'disabled' : `onclick="tapFysio('${escapeHtml(slot.date)}','${escapeHtml(slot.time)}')"`}>${icon}${escapeHtml(slot.time)}${status === 'waitlist' ? ' wachtlijst' : ''}</button>`;
    }

    async function tapFysio(date, time) {
      const slot = (fysioData?.slots || []).find(s => s.date === date && s.time === time);
      if (!slot) return;
      const when = `${formatDate(date)} om ${time}`;
      const status = _fysioStatus(slot);
      const key = `${date}_${time}`;
      const now = new Date().toISOString();
      try {
        if (status === 'free') {
          if (!await askConfirm(`Fysio boeken op ${when}?`, 'Boeken')) return;
          await _patchFysioRequests(r => { r[key] = { action: 'book', requested_at: now }; });
        } else if (status === 'booked') {
          if (!await askConfirm(`Fysio op ${when} afmelden?`, 'Afmelden', { danger: true })) return;
          await _patchFysioRequests(r => { r[key] = { action: 'cancel', requested_at: now }; });
        } else if (status === 'booking') {
          if (!await askConfirm(`Aanvraag voor ${when} intrekken?`, 'Intrekken', { danger: true })) return;
          // Loopt er net een run, dan kan de boeking al gemaakt zijn; "cancel" dekt beide gevallen.
          await _patchFysioRequests(r => { r[key] = { action: 'cancel', requested_at: now }; });
        } else return;
      } catch (e) { showToast(e.message, { type: 'error' }); return; }
      if (_lastGist) renderFromGist(_lastGist);
      await _runFysio();
      _reportFysio(key, status, when);
    }

    // Na de run: zeg wat er echt gebeurd is (loadData heeft de uitkomst al opgehaald).
    function _reportFysio(key, was, when) {
      const slot = (fysioData?.slots || []).find(s => `${s.date}_${s.time}` === key);
      const error = (fysioData?.errors || {})[key];
      if (error) showToast(`Fysio ${when}: ${error}`, { type: 'error', duration: 8000 });
      else if (was === 'free' && slot?.status === 'booked') showToast(`Fysio geboekt: ${when}`, { type: 'ok' });
      else if (was === 'free' && fysioRequests[key]) showToast(`Huppa neemt ${when} nog niet aan. Elke nacht wordt het opnieuw geprobeerd.`, { duration: 9000 });
      else if (was === 'booked' && slot && slot.status !== 'booked') showToast(`Fysio afgemeld: ${when}`, { type: 'ok' });
    }

    function _runFysio() {
      return runWorkflow({ workflowFile: 'autosignup.yml', label: 'Fysio', inputs: { fysio_only: true } });
    }

    async function _patchFysioRequests(mutate) {
      const token = _ghToken();
      if (!token || !currentGistId) throw new Error('GitHub token vereist — stel in via Acties');
      const headers = { Authorization: `token ${token}`, 'Content-Type': 'application/json' };
      const url = `https://api.github.com/gists/${currentGistId}`;
      const r = await fetch(url, { headers, cache: 'no-store' });
      if (!r.ok) throw new Error(`Gist laden mislukt: ${r.status}`);
      const file = (await r.json()).files['fysio_requests.json'];
      const requests = JSON.parse(file?.content || '{}');
      mutate(requests);
      const content = JSON.stringify(requests, null, 2);
      const p = await fetch(url, {
        method: 'PATCH', headers, body: JSON.stringify({ files: { 'fysio_requests.json': { content } } }),
      });
      if (!p.ok) throw new Error(`Opslaan mislukt: ${p.status}`);
      fysioRequests = requests;
      if (_lastGist) _lastGist.files['fysio_requests.json'] = { filename: 'fysio_requests.json', content };
    }
