    // safety.js — Harde veiligheidsgrenzen: verboden bewegingen bij een blessure en
    // maximale gewichten. Bewegingen en grens zijn gespiegeld uit plan_safety.py —
    // houd beide synchroon.
    const METCON_CAP = 0.75; // max. deel van je 1RM in een metcon
    const AI_STALE_H = 24;   // ouder dan dit → AI-tekst als verouderd markeren

    const SAFETY_MOVES = [
      ['Handstand push-ups', /\bhspu'?s?\b|(handstand|pike).?push.?ups?/i, ['push', 'overhead']],
      ['Push-ups', /push.?ups?\b|opdruk\w*/i, ['push']],
      ['Wall walks / handstand', /wall.?walks?|handstand.?(walk|hold)\w*|inchworms?/i, ['push', 'overhead']],
      ['Burpees', /burpees?/i, ['push']],
      ["Devil's press", /devil.?s?.?press(es)?/i, ['push', 'overhead']],
      ['Push press', /push.?press(es)?/i, ['push', 'overhead']],
      ['Jerk', /\bjerks?\b/i, ['push', 'overhead']],
      ['Shoulder press', /(shoulder|overhead|strict|military|arnold).?press(es)?/i, ['push', 'overhead']],
      ['Bench press', /(bench|floor|chest).?press(es)?/i, ['push']],
      ['Dips', /\bdips?\b/i, ['push']],
      ['Muscle-ups', /muscle.?ups?|\b[br]?mu'?s?\b/i, ['push', 'pull']],
      ['Thrusters', /thrusters?/i, ['push', 'overhead', 'squat']],
      ['Wall balls', /wall.?balls?/i, ['push', 'overhead', 'squat']],
      ['Overhead squat', /overhead.?squats?|\bohs\b/i, ['overhead', 'squat']],
      ['Snatch', /snatch(es)?\b(?!.?grip)/i, ['overhead']],
      ['Overhead dragen/lunges', /overhead.?(walking.?)?(lunge|carr|hold|walk)\w*/i, ['overhead']],
      ['Squats', /squats?\b|pistols?\b/i, ['squat']],
      ['Lunges', /lunges?\b/i, ['lunge']],
      ['Box jumps', /box.?jumps?/i, ['jump']],
      ['Double unders', /double.?unders?/i, ['jump']],
      ['Pull-ups', /(pull|chin).?ups?\b|toes.?to.?bar|\b[tc]2b\b|chest.?to.?bar/i, ['pull']],
      ['Deadlift', /deadlifts?|\brdl\b/i, ['hinge']],
      ['Hardlopen', /\brun(ning)?\b|hardlopen/i, ['run']],
    ];
    const SAFETY_AVOID = [
      [/push|druk|duw|press/i, 'push'], [/overhead|boven/i, 'overhead'],
      [/squat|knieb/i, 'squat'], [/lunge|uitval/i, 'lunge'], [/pull|trek|hangen/i, 'pull'],
      [/deadlift|hinge|tillen/i, 'hinge'], [/\brun|hardlo|rennen/i, 'run'],
      [/jump|spring|sprong/i, 'jump'],
    ];

    // [naam, regex, blessuregebied] van bewegingen die nu niet mogen.
    function bannedMoves() {
      const out = [];
      for (const inj of getActiveInjuries()) {
        const tags = new Set(), named = new Set();
        for (const term of inj.avoid) {
          const hit = SAFETY_AVOID.filter(([rx]) => rx.test(term)).map(([, t]) => t);
          hit.forEach(t => tags.add(t));
          if (!hit.length) SAFETY_MOVES.filter(([, rx]) => rx.test(term)).forEach(([n]) => named.add(n));
        }
        if (!tags.size && !named.size && (_isWorsened(inj) || inj.severity !== 'licht')) {
          const text = `${inj.area} ${inj.description}`.toLowerCase();
          if (HW_INJURY_GROUPS.push.test(text)) ['push', 'overhead'].forEach(t => tags.add(t));
          if (HW_INJURY_GROUPS.squat.test(text)) ['squat', 'lunge', 'jump'].forEach(t => tags.add(t));
        }
        SAFETY_MOVES.forEach(([n, rx, mt]) => {
          if ((named.has(n) || mt.some(t => tags.has(t))) && !out.some(o => o[0] === n)) out.push([n, rx, inj.area]);
        });
      }
      return out;
    }

    // Lifts die letterlijk in de tekst staan: {naam, rm}. Langste naam eerst, zodat
    // "power clean" niet ook als "clean" telt.
    function liftsInText(text) {
      let buf = (text || '').toLowerCase();
      const found = [];
      Object.entries(barbellLifts)
        .map(([name, rms]) => [name, Math.max(0, ...Object.values(rms || {}).filter(v => typeof v === 'number'))])
        .filter(([name, rm]) => rm > 0 && !/[+(]/.test(name))
        .sort((a, b) => b[0].length - a[0].length)
        .forEach(([name, rm]) => {
          const rx = new RegExp('\\b' + name.toLowerCase().replace(/ & /g, '\\s*(?:&|and|en)\\s*').replace(/ /g, '[\\s-]+') + '(?:e?s)?\\b', 'g');
          if (rx.test(buf)) { found.push({ name, rm }); buf = buf.replace(rx, ' '); }
        });
      return found;
    }

    // Vast blok bovenaan een WOD-kaart; werkt ook zonder AI.
    function renderWodSafety(wods) {
      const text = wods.map(w => `${w.title} ${stripHtml(w.description || '')}`).join('\n');
      const rows = [];
      const hits = bannedMoves().filter(([, rx]) => rx.test(text));
      if (hits.length) {
        const areas = [...new Set(hits.map(h => h[2]))].join(', ');
        rows.push(`<div>🚫 <strong>Niet doen</strong> (${escapeHtml(areas)}): ${escapeHtml(hits.map(h => h[0]).join(', '))}. Vraag je coach om een pijnvrij alternatief.</div>`);
      }
      if (/metcon|amrap|for time|rounds/i.test(text)) {
        const lifts = liftsInText(text);
        if (lifts.length) rows.push(`<div>🏋️ <strong>Max. in de metcon</strong> (75% van je 1RM): ${lifts
          .map(l => `${escapeHtml(l.name)} ${Math.floor(l.rm * METCON_CAP / 2.5) * 2.5} kg`).join(' · ')}</div>`);
      }
      return rows.length ? `<div class="wod-safety">${rows.join('')}</div>` : '';
    }

    // Waarom een AI-tekst niet getoond mag worden ('' = mag wel).
    function aiBlockedReason() {
      if (!aiSafety?.version) return 'Dit advies is gemaakt vóór de veiligheidscheck en wordt daarom niet getoond.';
      if ((aiSafety.injuries_key ?? '') !== injuriesKey()) return 'Je blessures zijn gewijzigd sinds dit advies. Het wordt daarom niet meer getoond.';
      return '';
    }

    function aiIsStale(iso) {
      return !iso || Date.now() - new Date(iso).getTime() > AI_STALE_H * 3600000;
    }

    function renderStaleNote(iso) {
      if (!aiIsStale(iso)) return '';
      return `<div class="ai-stale">⏳ Verouderd${iso ? ` — gemaakt ${relTime(iso)}` : ''}. Je herstel en belasting kunnen veranderd zijn.</div>`;
    }
