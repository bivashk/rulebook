const $ = id => document.getElementById(id);
let collections = [], generation = 0;
const el = (tag, text, cls) => { const n = document.createElement(tag); if (text) n.textContent = text; if (cls) n.className = cls; return n; };
const date = new Date();
$('as-of').value = `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;

async function api(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : 'Check the program, batch, date and question, then try again.';
    throw new Error(detail);
  }
  return data;
}
function collectionChanged() {
  previousQuestion = null;
  generation++;
  const c = collections.find(c => c.id === $('corpus').value);
  $('collection-note').textContent = `${c.source_count} ${c.source_count === 1 ? 'document' : 'documents'} · ${c.reviewed_rule_count} rules with reviewed exact dates`;
  $('collection-banner').textContent = (c.is_demo ? 'DEMONSTRATION · All documents and policies in this collection are synthetic. ' : 'COLLECTION COVERAGE · ') + c.coverage_note;
  $('collection-banner').hidden = false;
  $('examples').hidden = !c.is_demo;
  $('result').hidden = true;
  $('empty-state').hidden = false;
  $('submit').disabled = false;
  updateMode();
  document.querySelector('.results-panel').setAttribute('aria-busy', 'false');
}
function sourceCard(rule, isDemo) {
  const card = el('article', null, 'card');
  card.append(el('h3', rule.title || rule.source_title));
  card.append(el('blockquote', rule.quote));
  card.append(el('p', `${rule.source_title} · PDF page ${rule.page} · ${rule.text_source}`, 'meta'));
  if (rule.program) {
    const batch = rule.cohort_from === 1900 && rule.cohort_to_exclusive === 2201 ? 'all admission batches' : rule.cohort_to_exclusive === 2201 ? `batches ${rule.cohort_from} onwards` : `batches ${rule.cohort_from}–${rule.cohort_to_exclusive-1}`;
    card.append(el('p', rule.reviewed_by ? `${rule.program === 'ALL' ? 'All programs' : rule.program} · ${batch}` : 'Program and batch applicability awaiting review', 'meta'));
    card.append(el('p', rule.precision === 'exact' ? `Effective ${rule.effective_from} to ${rule.effective_to_exclusive ? rule.effective_to_exclusive + ' (exclusive)' : 'no recorded end date'}` : 'Exact effective date not established', 'meta'));
    card.append(el('p', rule.effective_evidence, 'meta'));
    if (rule.reviewed_by) card.append(el('p', `Metadata reviewed by ${rule.reviewed_by} · ${rule.reviewed_on}`, 'meta'));
  }
  const links = el('div', null, 'links');
  const local = el('a', isDemo ? 'Read demonstration page ↗' : 'Read source page ↗');
  local.href = rule.local_url; local.target = '_blank'; local.rel = 'noopener noreferrer'; links.append(local);
  if (!isDemo) { const original = el('a','Official PDF ↗'); original.href = rule.source_url; original.target = '_blank'; original.rel = 'noopener noreferrer'; links.append(original); }
  card.append(links); return card;
}
function render(result) {
  const node = $('result'); node.replaceChildren(); node.hidden = false; $('empty-state').hidden = true;
  const labels = {answered: 'Supporting rule found', insufficient_evidence: 'Insufficient evidence', needs_review: 'Applicability needs review', conflict: 'Conflicting rules'};
  node.append(el('span', labels[result.status], 'status' + (result.status === 'answered' ? '' : ' warning')));
  node.append(el('h2', result.context.question, 'result-title'));
  node.append(el('p', `${result.context.program} · admitted ${result.context.admission_year} · as of ${result.context.as_of}`, 'context'));
  node.append(el('p', result.message));
  if (result.retrieval) {
    const methods = {hybrid:'Hybrid search: meaning + keywords', semantic:'Semantic search', lexical:'Keyword search'};
    node.append(el('p', methods[result.retrieval.used] + (result.retrieval.fallback_reason ? ' · ' + result.retrieval.fallback_reason : ''), 'meta'));
  }
  for (const rule of result.answers) node.append(sourceCard(rule, result.corpus.is_demo));
  if (result.related_evidence.length) {
    node.append(el('h3', 'Evidence to inspect — applicability unverified', 'section-label'));
    for (const rule of result.related_evidence) node.append(sourceCard(rule, result.corpus.is_demo));
  }
  if (result.superseded.length) {
    const details = el('details'); details.append(el('summary', 'Why the older rule was excluded'));
    details.append(el('p', 'A reviewed amendment replaces the following rule for your selected context.', 'meta'));
    for (const rule of result.superseded) details.append(sourceCard(rule, result.corpus.is_demo));
    node.append(details);
  }
  const rule = result.answers[0] || result.related_evidence.find(r => r.rule_key);
  if (rule) {
    const details = el('details'); details.append(el('summary', 'View recorded rule history'));
    let loaded = false;
    details.addEventListener('toggle', async () => {
      if (!details.open || loaded) return; loaded = true;
      try {
        const rows = await api(`/api/history?corpus=${encodeURIComponent(result.corpus.id)}&rule_key=${encodeURIComponent(rule.rule_key)}`);
        details.append(el('p', 'Includes all recorded scopes and dates; each version may apply to different students.', 'meta'));
        for (const row of rows) details.append(sourceCard(row, result.corpus.is_demo));
      } catch (e) { loaded = false; details.append(el('p', e.message, 'error')); }
    }); node.append(details);
  }
  const feedback = el('div', null, 'feedback'); feedback.append(el('span', 'Was this useful?'));
  for (const [category, label] of [['helpful','Yes'],['wrong_source','Wrong source'],['missing_rule','Missing rule'],['unclear','Unclear']]) {
    const button = el('button', label); button.type = 'button';
    button.addEventListener('click', async () => {
      const buttons = feedback.querySelectorAll('button'); buttons.forEach(b => b.disabled = true);
      try { await api('/api/feedback', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:result.request_id,category})}); feedback.replaceChildren(el('span','Feedback recorded. Thank you.')); }
      catch (e) { buttons.forEach(b => b.disabled = false); feedback.append(el('span',e.message)); }
    }); feedback.append(button);
  }
  feedback.append(el('p', `Lookup took ${result.duration_ms} ms. Feedback stores a category and result ID; question text is not stored.`, 'meta'));
  node.append(feedback);
}
let previousQuestion = null;
const labels = {lookup:'Find supporting rule',agent:'Ask agent',changes:'Show my changes',jobs:'Match placements'};
const listValues = id => $(id).value.split(',').map(x => x.trim().toLowerCase()).filter(Boolean);
function updateMode() {
  const mode = $('mode').value;
  $('feed-fields').hidden = !['changes','agent'].includes(mode);
  $('job-fields').hidden = !['agent','jobs'].includes(mode);
  $('question-field').hidden = mode === 'changes';
  $('question').required = mode !== 'changes';
  document.querySelector('label[for="question"]').textContent = mode === 'jobs' ? 'What work interests you?' : 'What would you like to know?';
  $('submit').firstChild.textContent = labels[mode] + ' ';
  $('mode-note').textContent = {
    lookup:'Dates and batch ranges are checked before a rule is selected.',
    agent:'The configured model receives your question, profile, and previous search topic.',
    changes:'Ranks reviewed amendments by your preferred topics and effective date.',
    jobs:'Program and application dates determine eligibility. Interests and skills determine ranking.'
  }[mode];
  $('collection-banner').hidden = mode === 'jobs';
  $('examples').hidden = mode === 'jobs' || !collections.find(c => c.id === $('corpus').value)?.is_demo;
}
$('mode').addEventListener('change', () => {
  generation++; $('submit').disabled = !collections.length; $('result').hidden = true;
  $('empty-state').hidden = false;
  document.querySelector('.results-panel').setAttribute('aria-busy','false');
  updateMode();
});
function resultPanel(title) {
  const node = $('result'); node.replaceChildren(el('h2', title));
  node.hidden = false; $('empty-state').hidden = true; return node;
}
function renderFeed(feed) {
  const node = resultPanel('Changes for your batch');
  if (!feed.total) node.append(el('p','No reviewed amendments match these dates and this batch.'));
  for (const item of feed.items) {
    node.append(el('p', item.reason + (item.topic_match ? ' Matches your interest in ' + item.topic + '.' : '')));
    node.append(sourceCard(item.current, feed.corpus.is_demo));
    const details = el('details'); details.append(el('summary','Compare with previous wording'));
    for (const old of item.previous) details.append(sourceCard(old, feed.corpus.is_demo));
    node.append(details);
  }
}
function renderJobs(data) {
  const node = resultPanel($('catalog').value === 'demo' ? 'Matching placements · synthetic demo' : 'Matching placements');
  if (!data.jobs.length) node.append(el('p','No open placements match your program and date.'));
  for (const job of data.jobs) {
    const card = el('article',null,'card');
    card.append(el('h3',job.title),el('p',job.description),
      el('p','Matching skills: ' + (job.matched_skills.join(', ') || 'none listed') + (job.closes ? ' · Closes ' + job.closes : ' · Check the employer listing for deadlines'),'meta'));
    if (job.url) { const link = el('a','View placement'); link.href = job.url; card.append(link); }
    node.append(card);
  }
}
$('search-form').addEventListener('submit', async event => {
  event.preventDefault(); const current = ++generation, mode = $('mode').value;
  const panel = document.querySelector('.results-panel');
  $('submit').disabled = true; panel.setAttribute('aria-busy','true');
  try {
    let payload = {question:$('question').value,corpus:$('corpus').value,program:$('program').value,
      admission_year:Number($('batch').value),as_of:$('as-of').value,retrieval:$('retrieval').value};
    let endpoint = '/api/ask';
    if (mode === 'agent' || mode === 'changes') {
      endpoint = '/api/' + mode; payload.topics = listValues('topics'); payload.since = $('since').value || null;
      if (mode === 'agent') {
        payload.previous_question = previousQuestion; payload.skills = listValues('skills');
        payload.catalog = $('catalog').value || null;
      }
      else delete payload.question;
    }
    if (mode === 'jobs') {
      endpoint = '/api/placements';
      if (!$('catalog').value) throw new Error('No placement catalog loaded.');
      payload = {catalog:$('catalog').value,program:payload.program,as_of:payload.as_of,skills:listValues('skills'),interests:payload.question};
    }
    const data = await api(endpoint, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if (current !== generation) return;
    if (mode === 'jobs') renderJobs(data);
    else if (mode === 'changes') renderFeed(data);
    else if (mode === 'lookup') { render(data); previousQuestion = payload.question; }
    else {
      previousQuestion = data.context.question;
      $('batch').value = data.context.admission_year; $('as-of').value = data.context.as_of;
      if (![...$('program').options].some(o => o.value === data.context.program)) {
        const option = el('option',data.context.program); option.value = data.context.program; $('program').append(option);
      }
      $('program').value = data.context.program;
      if (data.placements) renderJobs(data.placements);
      else if (data.clarification) resultPanel('Placement catalog needed').append(el('p',data.clarification));
      else if (data.feed) renderFeed(data.feed);
      else render(data.lookup);
      if (data.history) {
        $('result').append(el('h3','Recorded history across batches and dates'));
        for (const row of data.history) $('result').append(sourceCard(row,data.lookup.corpus.is_demo));
      }
    }
  } catch (e) { if (current === generation) resultPanel('Request failed').append(el('p',e.message,'error')); }
  finally { if (current === generation) { $('submit').disabled = false; panel.setAttribute('aria-busy','false'); } }
});
$('corpus').addEventListener('change', collectionChanged);
document.querySelectorAll('[data-example]').forEach(button => button.addEventListener('click', () => {
  $('mode').value = 'lookup'; updateMode();
  const key = button.dataset.example; $('program').value = 'BTECH'; $('batch').value = key === 'older' ? '2020' : '2022';
  $('as-of').value = key === 'historical' ? '2021-12-01' : '2024-10-01';
  if (key === 'historical') $('batch').value = '2020';
  $('question').value = key === 'missing' ? 'What is the hostel laundry refund?' : 'What is the attendance requirement?';
  $('search-form').requestSubmit();
}));
(async () => {
  try {
    collections = await api('/api/corpora'); $('corpus').replaceChildren();
    if (!collections.length) throw new Error('No documents are loaded. Run the demo or import a reviewed collection.');
    for (const c of collections) { const option = el('option', c.title + (c.is_demo ? ' (demo)' : '')); option.value = c.id; $('corpus').append(option); }
    $('corpus').disabled = false; collectionChanged();
  } catch (e) { $('collection-note').textContent = e.message; }
})();

api('/api/placement-catalogs').then(catalogs => {
  for (const catalog of catalogs) {
    const option = el('option', catalog === 'demo' ? 'Demonstration · synthetic openings' : catalog);
    option.value = catalog; $('catalog').append(option);
  }
}).catch(() => { $('catalog').replaceChildren(el('option','Catalog unavailable')); $('catalog').firstChild.value = ''; });
