const form    = document.getElementById('search-form');
const input   = document.getElementById('search-input');
const readout = document.getElementById('readout');
let sections  = [];

form.addEventListener('submit', e => {
  e.preventDefault();
  const q = input.value.trim();
  if (q) { sections = []; runSearch(q); }
});

async function runSearch(query) {
  readout.innerHTML = `<div class="no-results" style="border-style:solid">Searching…</div>`;
  try {
    const res  = await fetch('/api/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query }),
    });
    const data = await res.json();
    sections = [];
    pushSection(data, null);
  } catch {
    readout.innerHTML = `<div class="no-results">Connection error.</div>`;
  }
}

async function drillDown(params, label) {
  try {
    const res  = await fetch('/api/drilldown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
    const data = await res.json();
    pushSection(data, label);
  } catch {
    readout.innerHTML = `<div class="no-results">Connection error.</div>`;
  }
}

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

/* ── Drill divider ── */
function divider(label) {
  return `<div class="drill-divider">
    <span class="drill-tag">
      <svg width="11" height="11" viewBox="0 0 11 11" fill="none">
        <path d="M5.5 2v7M2.5 6l3 3 3-3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      ${esc(label)}
    </span>
  </div>`;
}

/* ── Main HTML builder ── */
function buildHtml(data, label) {
  const { mode, columns, rows } = data;
  let html = label ? divider(label) : '';

  if (!rows || rows.length === 0) {
    return html + `<div class="no-results">No parts found.</div>`;
  }

  /* Vehicle chips */
  if (columns.length === 1 && columns[0] === 'VEHICLE') {
    html += `<p class="level-label">Select model</p><div class="chip-grid">`;
    rows.forEach(r => {
      html += `<div class="chip drillable" data-type="vehicle" data-vehicle="${esc(r.VEHICLE)}">
        <span class="chip-dot"></span>${esc(r.VEHICLE)}</div>`;
    });
    html += `</div>`;

  /* Product chips */
  } else if (columns.length === 1 && columns[0] === 'PRODUCT') {
    html += `<p class="level-label">Select product</p><div class="chip-grid">`;
    rows.forEach(r => {
      html += `<div class="chip drillable" data-type="product" data-product="${esc(r.PRODUCT)}">
        <span class="chip-dot"></span>${esc(r.PRODUCT)}</div>`;
    });
    html += `</div>`;

  /* ── Grouped (Scenario 5 — product search) ──
     Show vehicle chips with OEM badge. Clicking drills to parts.
     Must be checked BEFORE OEM disambiguation since both have OEM+VEHICLE columns. */
  } else if (mode === 'grouped') {
    html += `<p class="level-label">Models with this product</p><div class="chip-grid">`;
    rows.forEach(r => {
      html += `<div class="chip drillable" data-type="product-vehicle"
        data-oem="${esc(r.OEM)}" data-vehicle="${esc(r.VEHICLE)}" data-product="${esc(r.PRODUCT)}">
        <span class="chip-dot"></span>
        <span class="chip-vehicle">${esc(r.VEHICLE)}</span>
        <span class="chip-oem-badge">${esc(r.OEM)}</span>
      </div>`;
    });
    html += `</div>`;

  /* OEM disambiguation */
  } else if (columns.includes('OEM') && columns.includes('VEHICLE') && !columns.includes('PART NO')) {
    html += `<p class="level-label">Multiple brands — select one</p><div class="oem-cards">`;
    rows.forEach(r => {
      html += `<div class="oem-card drillable" data-type="oem-vehicle" data-oem="${esc(r.OEM)}" data-vehicle="${esc(r.VEHICLE)}">
        <div class="oem-card-name">${esc(r.OEM)}</div>
        <div class="oem-card-sub">→ ${esc(r.VEHICLE)}</div>
      </div>`;
    });
    html += `</div>`;

  /* Single part detail */
  } else if (columns.includes('PART NO') && rows.length === 1) {
    const r = rows[0];
    html += `<div class="detail-card">
      <div class="detail-top">
        <div class="detail-pn">${esc(r['PART NO'])}</div>
        <div class="detail-desc">${esc(r['PART DESCRIPTION'])}</div>
      </div>
      <div class="detail-fields">
        <div class="detail-field">
          <div class="detail-field-label">Brand</div>
          <div class="detail-field-value">${esc(r.OEM)}</div>
        </div>
        <div class="detail-field">
          <div class="detail-field-label">Vehicle</div>
          <div class="detail-field-value">${esc(r.VEHICLE)}</div>
        </div>
        <div class="detail-field">
          <div class="detail-field-label">Product</div>
          <div class="detail-field-value">${esc(r.PRODUCT)}</div>
        </div>
      </div>
    </div>`;

  /* Parts table */
  } else if (columns.includes('PART NO')) {
    html += `<p class="level-label">${rows.length} part${rows.length !== 1 ? 's' : ''} found</p>
      <div class="table-wrap"><table class="parts">
        <thead><tr>${columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
        <tbody>`;
    rows.forEach(r => {
      html += `<tr class="drillable part-row"
        data-type="part-row"
        data-oem="${esc(r.OEM)}" data-vehicle="${esc(r.VEHICLE)}"
        data-product="${esc(r.PRODUCT)}" data-partno="${esc(r['PART NO'])}">
        ${columns.map(c => `<td class="${c === 'PART NO' ? 'pn' : ''}">${esc(r[c])}</td>`).join('')}
      </tr>`;
    });
    html += `</tbody></table></div>`;

  /* Fallback */
  } else {
    html += `<div class="table-wrap"><table class="parts">
      <thead><tr>${columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${rows.map(r =>
        `<tr>${columns.map(c => `<td>${esc(r[c])}</td>`).join('')}</tr>`
      ).join('')}</tbody>
    </table></div>`;
  }

  return html;
}

function pushSection(data, label) {
  sections.push({ html: buildHtml(data, label), data });
  render();
}

function render() {
  readout.innerHTML = sections.map((s, i) => {
    const past = i < sections.length - 1;
    return `<div class="search-section${past ? ' past' : ''}" data-section="${i}">${s.html}</div>`;
  }).join('');
  attachHandlers();
  const last = readout.querySelector('.search-section:last-child .drill-divider, .search-section:last-child .level-label');
  if (last) last.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function attachHandlers() {
  const allSections = Array.from(readout.querySelectorAll('.search-section'));
  const lastSection = allSections[allSections.length - 1];

  allSections.forEach(sec => {
    if (sec !== lastSection) return;
    sec.querySelectorAll('.drillable').forEach(el => {
      const fresh = el.cloneNode(true);
      el.replaceWith(fresh);
      fresh.addEventListener('click', () => {
        sec.querySelectorAll('.drillable.active').forEach(t => t.classList.remove('active'));
        fresh.classList.add('active');

        const ds = fresh.dataset;
        const parentData = sections[sections.length - 1]?.data;
        const segs = (parentData?.breadcrumb || '')
          .split('>').map(s => s.trim()).filter(s => s && s !== '?');

        let params = {};
        if      (ds.type === 'vehicle')          params = { oem: segs[0], vehicle: ds.vehicle };
        else if (ds.type === 'product')          params = { oem: segs[0], vehicle: segs[1], product: ds.product };
        else if (ds.type === 'oem-vehicle')      params = { oem: ds.oem, vehicle: ds.vehicle };
        else if (ds.type === 'full')             params = { oem: ds.oem, vehicle: ds.vehicle, product: ds.product };
        else if (ds.type === 'product-vehicle')  params = { oem: ds.oem, vehicle: ds.vehicle, product: ds.product };
        else if (ds.type === 'part-row')         params = { oem: ds.oem, vehicle: ds.vehicle, product: ds.product };

        const label = ds.vehicle || fresh.textContent.trim().replace(/^\s*·?\s*/, '') || ds.product || '';

        // Part row click → fetch detail directly by part number
        if (ds.type === 'part-row' && ds.partno) {
          runSearch(ds.partno);
        } else {
          drillDown(params, label);
        }
      });
    });
  });
}
