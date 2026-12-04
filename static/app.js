/* ShelfWise Classroom & Community Library Tracker Frontend */

const state = {
  user: null,
  deweyClasses: [],
  books: [],
  patrons: [],
  loans: [],
  holds: [],
  dashboard: null,
  activeTab: "catalog",
  catalogView: "grid",
  loanScope: "active",
  scannerStream: null,
  scannerActive: false,
};

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function toast(message, kind = "info") {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

async function api(method, path, body = null) {
  const opts = {
    method,
    headers: {},
    credentials: "same-origin",
  };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  let data = {};
  const text = await resp.text();
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { error: text };
  }
  if (!resp.ok) {
    const err = new Error(data.error || `Request failed (${resp.status})`);
    err.status = resp.status;
    throw err;
  }
  return data;
}

function defaultDueDate(days = null) {
  const n = Number(days || state.user?.default_loan_days || 14);
  const dt = new Date();
  dt.setDate(dt.getDate() + n);
  return dt.toISOString().slice(0, 10);
}

function formatDateShort(iso) {
  if (!iso) return "";
  return String(iso).slice(0, 10);
}

/* ==================== Auth & Boot ==================== */

async function bootstrap() {
  const meta = await api("GET", "/api/meta");
  state.deweyClasses = meta.dewey_classes || [];
  populateDeweySelects();

  const me = await api("GET", "/api/auth/me");
  if (me.user) {
    state.user = me.user;
    showApp();
    await refreshAll();
  } else {
    showAuth();
  }
}

function showAuth() {
  document.getElementById("auth-view").classList.remove("hidden");
  document.getElementById("app-view").classList.add("hidden");
}

function showApp() {
  document.getElementById("auth-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");
  document.getElementById("library-name-heading").textContent = state.user.library_name;
  document.getElementById("librarian-badge").textContent = `Librarian: ${state.user.display_name}`;
  document.getElementById("desk-due-date").value = defaultDueDate();
}

function populateDeweySelects() {
  const filterSel = document.getElementById("filter-dewey");
  const bookSel = document.getElementById("book-dewey");

  filterSel.innerHTML = `<option value="">All Dewey / Sections</option>`;
  bookSel.innerHTML = `<option value="">Select Dewey / Section...</option>`;

  for (const item of state.deweyClasses) {
    const opt1 = document.createElement("option");
    opt1.value = item.code;
    opt1.textContent = item.label;
    filterSel.appendChild(opt1);

    const opt2 = document.createElement("option");
    opt2.value = item.code;
    opt2.textContent = item.label;
    bookSel.appendChild(opt2);
  }
}

async function refreshAll() {
  const search = document.getElementById("catalog-search").value.trim();
  const status = document.getElementById("filter-status").value;
  const dewey = document.getElementById("filter-dewey").value;
  const shelf = document.getElementById("filter-shelf").value;
  const patronSearch = document.getElementById("patron-search").value.trim();

  const params = new URLSearchParams();
  if (search) params.set("search", search);
  if (status && status !== "all") params.set("status", status);
  if (dewey) params.set("dewey", dewey);
  if (shelf) params.set("shelf", shelf);

  const [dashRes, booksRes, patronsRes, loansRes, holdsRes] = await Promise.all([
    api("GET", "/api/dashboard"),
    api("GET", `/api/books?${params.toString()}`),
    api("GET", `/api/patrons?search=${encodeURIComponent(patronSearch)}`),
    api("GET", `/api/loans?scope=${encodeURIComponent(state.loanScope)}`),
    api("GET", "/api/holds?status=active"),
  ]);

  state.dashboard = dashRes;
  state.books = booksRes.books;
  state.patrons = patronsRes.patrons;
  state.loans = loansRes.loans;
  state.holds = holdsRes.holds;

  renderDashboard();
  renderCatalog();
  renderShelfFilterOptions();
  renderCirculationSelects();
  renderLoans();
  renderPatrons();
  renderHolds();
  renderShelvesAndActivity();
}

/* ==================== Dashboard ==================== */

function renderDashboard() {
  const d = state.dashboard;
  if (!d) return;
  document.getElementById("stat-titles").textContent = d.total_titles;
  document.getElementById("stat-copies").textContent = `${d.total_copies} copies total`;
  document.getElementById("stat-available").textContent = d.available_copies;
  document.getElementById("stat-checked-out").textContent = d.checked_out_count;
  document.getElementById("stat-overdue").textContent = d.overdue_count;
  document.getElementById("stat-holds").textContent = d.active_holds_count;
  document.getElementById("stat-patrons").textContent = `${d.patrons_count} borrowers`;

  const badge = document.getElementById("tab-holds-badge");
  if (d.active_holds_count > 0) {
    badge.textContent = d.active_holds_count;
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

/* ==================== Catalog ==================== */

function statusPillHtml(book) {
  if (book.has_overdue) {
    return `<span class="pill pill-overdue">Overdue</span>`;
  }
  if (book.available_copies > 0 && book.active_holds.some((h) => h.status === "ready")) {
    return `<span class="pill pill-hold">Hold Ready</span>`;
  }
  if (book.available_copies > 0) {
    return `<span class="pill pill-available">Available (${book.available_copies}/${book.total_copies})</span>`;
  }
  return `<span class="pill pill-checked-out">All Checked Out</span>`;
}

function renderCatalog() {
  const grid = document.getElementById("catalog-grid");
  const tableWrap = document.getElementById("catalog-table-wrap");
  const tbody = document.getElementById("catalog-table-body");
  const onboarding = document.getElementById("empty-onboarding");

  const hasAnyBooksInLibrary = (state.dashboard?.total_titles || 0) > 0;
  onboarding.classList.toggle("hidden", hasAnyBooksInLibrary);

  if (state.books.length === 0) {
    grid.innerHTML = hasAnyBooksInLibrary
      ? `<div class="panel-card"><p class="muted">No books match your current search or filter.</p></div>`
      : "";
    tbody.innerHTML = "";
    tableWrap.classList.toggle("hidden", state.catalogView !== "table" || !hasAnyBooksInLibrary);
    grid.classList.toggle("hidden", state.catalogView !== "grid");
    return;
  }

  grid.classList.toggle("hidden", state.catalogView !== "grid");
  tableWrap.classList.toggle("hidden", state.catalogView !== "table");

  grid.innerHTML = state.books
    .map((book) => {
      const coverHtml = book.cover_url
        ? `<img class="book-cover" src="${esc(book.cover_url)}" alt="Cover of ${esc(book.title)}" onerror="this.style.display='none'" />`
        : `<div class="book-cover-fallback">
             <span class="mono">${esc(book.dewey_code || "BOOK")}</span>
             <strong>${esc(book.title.slice(0, 34))}</strong>
           </div>`;

      const activeLoansHtml = book.active_loans.length
        ? `<div class="book-loan-summary">
            ${book.active_loans
              .map(
                (l) => `
              <div>
                <strong>${esc(l.patron_name)}</strong>
                <span class="${l.is_overdue ? "text-crimson" : "muted"}">
                  ${l.is_overdue ? `· ${l.overdue_days}d overdue (due ${esc(l.due_date)})` : `· due ${esc(l.due_date)}`}
                </span>
              </div>`
              )
              .join("")}
          </div>`
        : "";

      const holdNote = book.active_holds_count
        ? `<span class="pill pill-hold">${book.active_holds_count} on waitlist</span>`
        : "";

      const quickCheckinBtn =
        book.active_loans.length === 1
          ? `<button type="button" class="btn btn-secondary btn-sm" data-action="checkin" data-loan-id="${book.active_loans[0].id}">Check In</button>`
          : book.active_loans.length > 1
            ? `<button type="button" class="btn btn-secondary btn-sm" data-action="book-detail" data-book-id="${book.id}">Check In (${book.active_loans.length})</button>`
            : "";

      return `
        <article class="book-card">
          <div class="book-top">
            ${coverHtml}
            <div class="book-meta">
              <button type="button" class="book-title-btn" data-action="book-detail" data-book-id="${book.id}">${esc(book.title)}</button>
              <div class="muted small">${esc(book.author || "Unknown Author")}</div>
              <div class="book-tags">
                ${statusPillHtml(book)}
                ${book.dewey_code ? `<span class="pill pill-neutral mono">${esc(book.dewey_code)}</span>` : ""}
                ${book.shelf_location ? `<span class="pill pill-neutral">${esc(book.shelf_location)}</span>` : ""}
                ${holdNote}
              </div>
            </div>
          </div>
          ${activeLoansHtml}
          <div class="book-actions">
            ${
              book.available_copies > 0
                ? `<button type="button" class="btn btn-primary btn-sm" data-action="checkout" data-book-id="${book.id}">Check Out</button>`
                : `<button type="button" class="btn btn-secondary btn-sm" data-action="place-hold" data-book-id="${book.id}">Place Hold</button>`
            }
            ${quickCheckinBtn}
            <button type="button" class="btn btn-ghost btn-sm" data-action="book-detail" data-book-id="${book.id}">Details</button>
          </div>
        </article>
      `;
    })
    .join("");

  tbody.innerHTML = state.books
    .map((book) => {
      const borrowers = book.active_loans
        .map((l) => `${esc(l.patron_name)} (${l.is_overdue ? `${l.overdue_days}d overdue` : `due ${esc(l.due_date)}`})`)
        .join("<br>");
      return `
        <tr>
          <td>
            <button type="button" class="book-title-btn" data-action="book-detail" data-book-id="${book.id}">${esc(book.title)}</button>
            <div class="muted small">${esc(book.author || "Unknown")} ${book.isbn ? `· <span class="mono">${esc(book.isbn)}</span>` : ""}</div>
          </td>
          <td>
            ${book.dewey_code ? `<span class="pill pill-neutral mono">${esc(book.dewey_code)}</span>` : ""}
            <div class="muted small">${esc(book.shelf_location || book.genre)}</div>
          </td>
          <td>${book.available_copies} / ${book.total_copies}</td>
          <td>
            ${statusPillHtml(book)}
            ${borrowers ? `<div class="small" style="margin-top:4px">${borrowers}</div>` : ""}
          </td>
          <td>
            <div class="book-actions">
              ${
                book.available_copies > 0
                  ? `<button type="button" class="btn btn-primary btn-sm" data-action="checkout" data-book-id="${book.id}">Check Out</button>`
                  : `<button type="button" class="btn btn-secondary btn-sm" data-action="place-hold" data-book-id="${book.id}">Hold</button>`
              }
              ${
                book.active_loans.length === 1
                  ? `<button type="button" class="btn btn-secondary btn-sm" data-action="checkin" data-loan-id="${book.active_loans[0].id}">Check In</button>`
                  : ""
              }
              <button type="button" class="btn btn-ghost btn-sm" data-action="edit-book" data-book-id="${book.id}">Edit</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function renderShelfFilterOptions() {
  const sel = document.getElementById("filter-shelf");
  const current = sel.value;
  const shelves = [...new Set(state.books.map((b) => b.shelf_location).filter(Boolean))].sort();
  // Keep any selected filter even if filtered down
  if (current && !shelves.includes(current)) {
    shelves.push(current);
    shelves.sort();
  }
  sel.innerHTML = `<option value="">All Shelves / Bins</option>`;
  for (const s of shelves) {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    sel.appendChild(opt);
  }
  sel.value = current;
}

/* ==================== Circulation, Patrons, Holds ==================== */

function renderCirculationSelects() {
  const datalist = document.getElementById("patron-datalist");
  datalist.innerHTML = state.patrons
    .map((p) => `<option value="${esc(p.name)}">${esc(p.card_number)}${p.group_label ? ` (${esc(p.group_label)})` : ""}</option>`)
    .join("");

  const availableBooks = state.books.filter((b) => b.available_copies > 0);
  const deskSel = document.getElementById("desk-book-select");
  const coSel = document.getElementById("co-book-select");
  const holdSel = document.getElementById("hold-book-select");

  const availableHtml = availableBooks.length
    ? availableBooks
        .map(
          (b) =>
            `<option value="${b.id}">${esc(b.title)} — ${esc(b.author || "Unknown")} (${b.available_copies} avail.)</option>`
        )
        .join("")
    : `<option value="">No available copies right now</option>`;

  deskSel.innerHTML = availableHtml;
  coSel.innerHTML = availableHtml;
  holdSel.innerHTML = state.books
    .map((b) => `<option value="${b.id}">${esc(b.title)} (${b.available_copies}/${b.total_copies} avail.)</option>`)
    .join("");
}

function renderLoans() {
  const list = document.getElementById("loans-list");
  if (state.loans.length === 0) {
    list.innerHTML = `<p class="muted">No ${esc(state.loanScope)} loans found.</p>`;
    return;
  }

  list.innerHTML = state.loans
    .map((loan) => {
      const overdueBadge = loan.is_overdue
        ? `<span class="pill pill-overdue">${loan.overdue_days}d Overdue</span>`
        : loan.returned_at
          ? `<span class="pill pill-available">Returned ${formatDateShort(loan.returned_at)}</span>`
          : `<span class="pill pill-checked-out">Due ${esc(loan.due_date)}</span>`;

      const actions = loan.returned_at
        ? ""
        : `<div class="book-actions">
             <button type="button" class="btn btn-primary btn-sm" data-action="checkin" data-loan-id="${loan.id}">Check In</button>
             <button type="button" class="btn btn-secondary btn-sm" data-action="renew" data-loan-id="${loan.id}">Renew</button>
           </div>`;

      return `
        <div class="loan-row ${loan.is_overdue ? "overdue" : ""}">
          <div>
            <strong>${esc(loan.book_title)}</strong> <span class="muted small">(Copy #${loan.copy_number})</span>
            <div class="small">
              Borrower: <strong>${esc(loan.patron_name)}</strong>
              <span class="muted mono">${esc(loan.patron_card)}</span>
              ${loan.patron_group ? `<span class="muted">· ${esc(loan.patron_group)}</span>` : ""}
            </div>
            <div class="muted small">Checked out ${formatDateShort(loan.checked_out_at)} · Due ${esc(loan.due_date)}</div>
          </div>
          <div style="display:flex; flex-direction:column; align-items:flex-end; gap:6px;">
            ${overdueBadge}
            ${actions}
          </div>
        </div>
      `;
    })
    .join("");
}

function renderPatrons() {
  const grid = document.getElementById("patrons-grid");
  if (state.patrons.length === 0) {
    grid.innerHTML = `<div class="panel-card"><p class="muted">No borrowers yet. Add one here or type any name when checking out a book.</p></div>`;
    return;
  }

  grid.innerHTML = state.patrons
    .map((p) => {
      return `
        <article class="patron-card">
          <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
            <div>
              <button type="button" class="book-title-btn" data-action="patron-detail" data-patron-id="${p.id}">${esc(p.name)}</button>
              <div class="muted small">${esc(p.group_label || "General Borrower")}</div>
            </div>
            <span class="pill pill-neutral mono">${esc(p.card_number)}</span>
          </div>
          <div class="book-tags">
            <span class="pill ${p.active_loans_count > 0 ? "pill-checked-out" : "pill-available"}">
              ${p.active_loans_count} checked out
            </span>
            ${p.overdue_count > 0 ? `<span class="pill pill-overdue">${p.overdue_count} overdue</span>` : ""}
            <span class="pill pill-neutral">${p.total_loans_count} total loans</span>
          </div>
          ${
            p.active_loans.length
              ? `<div class="book-loan-summary">${p.active_loans
                  .map(
                    (l) =>
                      `<div>${esc(l.book_title)} <span class="${l.is_overdue ? "text-crimson" : "muted"}">(due ${esc(l.due_date)})</span></div>`
                  )
                  .join("")}</div>`
              : ""
          }
          <div class="book-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-action="patron-detail" data-patron-id="${p.id}">View Card &amp; History</button>
            <button type="button" class="btn btn-ghost btn-sm" data-action="edit-patron" data-patron-id="${p.id}">Edit</button>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderHolds() {
  const list = document.getElementById("holds-list");
  if (state.holds.length === 0) {
    list.innerHTML = `<p class="muted">No active holds or waitlists right now.</p>`;
    return;
  }

  list.innerHTML = state.holds
    .map((h) => {
      const canFulfill = h.available_copies > 0;
      const badge =
        h.status === "ready" || canFulfill
          ? `<span class="pill pill-available">Ready for Pickup</span>`
          : `<span class="pill pill-hold">Waitlist #${h.queue_position || 1}</span>`;

      return `
        <div class="hold-row">
          <div>
            <strong>${esc(h.book_title)}</strong>
            <div class="small">
              Waiting: <strong>${esc(h.patron_name)}</strong>
              <span class="muted mono">${esc(h.patron_card)}</span>
              ${h.patron_group ? `<span class="muted">· ${esc(h.patron_group)}</span>` : ""}
            </div>
            <div class="muted small">Requested ${formatDateShort(h.created_at)}</div>
          </div>
          <div class="book-actions" style="margin-top:0;">
            ${badge}
            ${
              canFulfill
                ? `<button type="button" class="btn btn-primary btn-sm" data-action="fulfill-hold" data-hold-id="${h.id}">Check Out to Patron</button>`
                : ""
            }
            <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-hold" data-hold-id="${h.id}">Cancel</button>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderShelvesAndActivity() {
  const breakdownEl = document.getElementById("shelf-breakdown");
  const activityEl = document.getElementById("activity-list");

  const groups = {};
  for (const b of state.books) {
    const key = b.dewey_category || b.dewey_code || b.genre || "Uncategorized";
    if (!groups[key]) groups[key] = { titles: 0, copies: 0, code: b.dewey_code || "" };
    groups[key].titles += 1;
    groups[key].copies += b.total_copies;
  }

  const entries = Object.entries(groups).sort((a, b) => b[1].titles - a[1].titles);
  breakdownEl.innerHTML = entries.length
    ? entries
        .map(
          ([label, info]) => `
        <div class="breakdown-item" data-jump-dewey="${esc(info.code)}">
          <div>
            <strong>${esc(label)}</strong>
            <div class="muted small">${info.titles} title(s) · ${info.copies} copy/copies</div>
          </div>
          <span class="pill pill-neutral">Browse</span>
        </div>`
        )
        .join("")
    : `<p class="muted">Add books to see Dewey &amp; shelf organization.</p>`;

  const activity = state.dashboard?.recent_activity || [];
  activityEl.innerHTML = activity.length
    ? activity
        .map(
          (a) => `
        <div class="activity-row">
          <div>
            <div>${esc(a.summary)}</div>
            <div class="muted small">${formatDateShort(a.created_at)}</div>
          </div>
          <span class="pill pill-neutral">${esc(a.action.replace("_", " "))}</span>
        </div>`
        )
        .join("")
    : `<p class="muted">No library activity recorded yet.</p>`;
}

/* ==================== Detail Drawers & Modals ==================== */

function openBookModal(book = null) {
  stopBarcodeScanner();
  const modal = document.getElementById("book-modal");
  const form = document.getElementById("book-form");
  form.reset();
  document.getElementById("isbn-feedback").classList.add("hidden");

  if (book) {
    document.getElementById("book-modal-title").textContent = "Edit Book";
    document.getElementById("book-id").value = book.id;
    document.getElementById("book-isbn").value = book.isbn || "";
    document.getElementById("book-title").value = book.title || "";
    document.getElementById("book-author").value = book.author || "";
    document.getElementById("book-dewey").value = book.dewey_code || "";
    document.getElementById("book-genre").value = book.genre || "General";
    document.getElementById("book-shelf").value = book.shelf_location || "";
    document.getElementById("book-copies").value = book.total_copies || 1;
    document.getElementById("book-year").value = book.publish_year || "";
    document.getElementById("book-pages").value = book.pages || "";
    document.getElementById("book-publisher").value = book.publisher || "";
    document.getElementById("book-cover").value = book.cover_url || "";
    document.getElementById("book-description").value = book.description || "";
  } else {
    document.getElementById("book-modal-title").textContent = "Add Book to Catalog";
    document.getElementById("book-id").value = "";
    document.getElementById("book-copies").value = 1;
    document.getElementById("book-genre").value = "General";
  }
  modal.showModal();
}

function openCheckoutModal(bookId = null) {
  renderCirculationSelects();
  const modal = document.getElementById("checkout-modal");
  document.getElementById("checkout-form").reset();
  document.getElementById("co-due-date").value = defaultDueDate();
  if (bookId) {
    document.getElementById("co-book-select").value = String(bookId);
  }
  modal.showModal();
  document.getElementById("co-patron-name").focus();
}

function openHoldModal(bookId = null) {
  renderCirculationSelects();
  const modal = document.getElementById("hold-modal");
  document.getElementById("hold-form").reset();
  if (bookId) {
    document.getElementById("hold-book-select").value = String(bookId);
  }
  modal.showModal();
  document.getElementById("hold-patron-name").focus();
}

function openPatronModal(patron = null) {
  const modal = document.getElementById("patron-modal");
  document.getElementById("patron-form").reset();
  if (patron) {
    document.getElementById("patron-modal-title").textContent = "Edit Borrower";
    document.getElementById("patron-id").value = patron.id;
    document.getElementById("patron-name").value = patron.name || "";
    document.getElementById("patron-card").value = patron.card_number || "";
    document.getElementById("patron-group").value = patron.group_label || "";
    document.getElementById("patron-contact").value = patron.contact || "";
    document.getElementById("patron-notes").value = patron.notes || "";
  } else {
    document.getElementById("patron-modal-title").textContent = "Add Borrower";
    document.getElementById("patron-id").value = "";
  }
  modal.showModal();
}

async function openBookDetail(bookId) {
  const { book } = await api("GET", `/api/books/${bookId}`);
  document.getElementById("detail-book-title").textContent = book.title;
  const body = document.getElementById("book-detail-body");

  const activeLoans = book.active_loans.length
    ? book.active_loans
        .map(
          (l) => `
      <div class="loan-row ${l.is_overdue ? "overdue" : ""}">
        <div>
          <strong>${esc(l.patron_name)}</strong> <span class="muted small">Copy #${l.copy_number}</span>
          <div class="muted small">Due ${esc(l.due_date)} ${l.is_overdue ? `· ${l.overdue_days}d overdue` : ""}</div>
        </div>
        <div class="book-actions" style="margin-top:0;">
          <button type="button" class="btn btn-primary btn-sm" data-action="checkin" data-loan-id="${l.id}" data-close="book-detail-modal">Check In</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="renew" data-loan-id="${l.id}" data-refresh-book="${book.id}">Renew</button>
        </div>
      </div>`
        )
        .join("")
    : `<p class="muted small">All copies are currently on the shelf.</p>`;

  const holdsHtml = book.active_holds.length
    ? book.active_holds
        .map(
          (h, idx) => `
      <div class="hold-row">
        <div>
          <strong>#${idx + 1} ${esc(h.patron_name)}</strong>
          <span class="pill ${h.status === "ready" ? "pill-available" : "pill-hold"}">${esc(h.status)}</span>
        </div>
        <div class="book-actions" style="margin-top:0;">
          ${
            book.available_copies > 0
              ? `<button type="button" class="btn btn-primary btn-sm" data-action="fulfill-hold" data-hold-id="${h.id}" data-close="book-detail-modal">Check Out</button>`
              : ""
          }
          <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-hold" data-hold-id="${h.id}" data-refresh-book="${book.id}">Remove</button>
        </div>
      </div>`
        )
        .join("")
    : `<p class="muted small">No active holds on this book.</p>`;

  const historyHtml = book.loan_history?.length
    ? book.loan_history
        .map(
          (h) => `
      <div class="small muted">
        ${esc(h.patron_name)} · Out ${formatDateShort(h.checked_out_at)} · ${
          h.returned_at ? `Returned ${formatDateShort(h.returned_at)}` : `Due ${esc(h.due_date)}`
        }
      </div>`
        )
        .join("")
    : `<p class="muted small">No borrowing history yet.</p>`;

  body.innerHTML = `
    <div class="stack-form">
      <div class="book-top">
        ${book.cover_url ? `<img class="book-cover" src="${esc(book.cover_url)}" alt="" />` : ""}
        <div class="book-meta">
          <div class="small"><strong>Author:</strong> ${esc(book.author || "Unknown")}</div>
          <div class="small"><strong>ISBN:</strong> <span class="mono">${esc(book.isbn || "—")}</span></div>
          <div class="small"><strong>Dewey / Shelf:</strong> ${esc(book.dewey_category || book.dewey_code || "—")} · ${esc(book.shelf_location || "No shelf set")}</div>
          <div class="small"><strong>Copies:</strong> ${book.available_copies} available of ${book.total_copies}</div>
          ${book.publisher || book.publish_year ? `<div class="small muted">${esc(book.publisher)} ${esc(book.publish_year)} ${book.pages ? `· ${book.pages} pages` : ""}</div>` : ""}
        </div>
      </div>
      ${book.description ? `<p class="small" style="margin:0;">${esc(book.description)}</p>` : ""}
      <div>
        <h3>Checked Out Copies</h3>
        <div class="loans-list" style="margin-top:8px;">${activeLoans}</div>
      </div>
      <div>
        <h3>Hold Waitlist</h3>
        <div class="holds-list" style="margin-top:8px;">${holdsHtml}</div>
      </div>
      <div>
        <h3>Recent Lending History</h3>
        <div style="margin-top:6px;">${historyHtml}</div>
      </div>
      <div class="modal-footer">
        <button type="button" class="btn btn-danger btn-sm" data-action="delete-book" data-book-id="${book.id}">Delete Title</button>
        <button type="button" class="btn btn-secondary" data-action="edit-book" data-book-id="${book.id}">Edit Details</button>
        ${
          book.available_copies > 0
            ? `<button type="button" class="btn btn-primary" data-action="checkout" data-book-id="${book.id}" data-close="book-detail-modal">Check Out Copy</button>`
            : `<button type="button" class="btn btn-primary" data-action="place-hold" data-book-id="${book.id}" data-close="book-detail-modal">Place Hold</button>`
        }
      </div>
    </div>
  `;
  document.getElementById("book-detail-modal").showModal();
}

async function openPatronDetail(patronId) {
  const { patron } = await api("GET", `/api/patrons/${patronId}`);
  document.getElementById("detail-patron-title").textContent = `${patron.name} (${patron.card_number})`;
  const body = document.getElementById("patron-detail-body");

  const activeHtml = patron.active_loans.length
    ? patron.active_loans
        .map(
          (l) => `
      <div class="loan-row ${l.is_overdue ? "overdue" : ""}">
        <div>
          <strong>${esc(l.book_title)}</strong>
          <div class="muted small">Due ${esc(l.due_date)} ${l.is_overdue ? `· ${l.overdue_days}d overdue` : ""}</div>
        </div>
        <div class="book-actions" style="margin-top:0;">
          <button type="button" class="btn btn-primary btn-sm" data-action="checkin" data-loan-id="${l.id}" data-refresh-patron="${patron.id}">Check In</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="renew" data-loan-id="${l.id}" data-refresh-patron="${patron.id}">Renew</button>
        </div>
      </div>`
        )
        .join("")
    : `<p class="muted small">No active loans right now.</p>`;

  const historyHtml = patron.loan_history?.length
    ? patron.loan_history
        .map(
          (h) => `
      <div class="small muted">
        <strong>${esc(h.book_title)}</strong> · Out ${formatDateShort(h.checked_out_at)} · ${
          h.returned_at ? `Returned ${formatDateShort(h.returned_at)}` : `Due ${esc(h.due_date)}`
        }
      </div>`
        )
        .join("")
    : `<p class="muted small">No borrowing history yet.</p>`;

  body.innerHTML = `
    <div class="stack-form">
      <div class="small">
        <strong>Group / Class:</strong> ${esc(patron.group_label || "—")} &nbsp;|&nbsp;
        <strong>Contact:</strong> ${esc(patron.contact || "—")}
      </div>
      ${patron.notes ? `<p class="small muted" style="margin:0;">${esc(patron.notes)}</p>` : ""}
      <div>
        <h3>Currently Borrowed (${patron.active_loans_count})</h3>
        <div class="loans-list" style="margin-top:8px;">${activeHtml}</div>
      </div>
      <div>
        <h3>Lending History (${patron.total_loans_count})</h3>
        <div style="margin-top:6px;">${historyHtml}</div>
      </div>
      <div class="modal-footer">
        <button type="button" class="btn btn-danger btn-sm" data-action="delete-patron" data-patron-id="${patron.id}">Remove Borrower</button>
        <button type="button" class="btn btn-secondary" data-action="edit-patron" data-patron-id="${patron.id}">Edit</button>
      </div>
    </div>
  `;
  document.getElementById("patron-detail-modal").showModal();
}

/* ==================== ISBN Lookup & Camera Scanner ==================== */

async function performIsbnLookup() {
  const input = document.getElementById("book-isbn").value.trim();
  const feedback = document.getElementById("isbn-feedback");
  if (!input) {
    feedback.className = "inline-alert error";
    feedback.textContent = "Enter an ISBN first.";
    feedback.classList.remove("hidden");
    return;
  }

  feedback.className = "inline-alert info";
  feedback.textContent = "Looking up ISBN on Open Library...";
  feedback.classList.remove("hidden");

  try {
    const res = await api("GET", `/api/isbn/${encodeURIComponent(input)}`);
    if (!res.found) {
      feedback.className = "inline-alert error";
      feedback.textContent = res.error || "Book not found for that ISBN.";
      return;
    }
    document.getElementById("book-isbn").value = res.isbn || input;
    if (res.title) document.getElementById("book-title").value = res.title;
    if (res.author) document.getElementById("book-author").value = res.author;
    if (res.publisher) document.getElementById("book-publisher").value = res.publisher;
    if (res.publish_year) document.getElementById("book-year").value = res.publish_year;
    if (res.pages) document.getElementById("book-pages").value = res.pages;
    if (res.genre) document.getElementById("book-genre").value = res.genre;
    if (res.cover_url) document.getElementById("book-cover").value = res.cover_url;
    if (res.description) document.getElementById("book-description").value = res.description;
    if (res.dewey_code) {
      const sel = document.getElementById("book-dewey");
      const hundreds = `${res.dewey_code[0]}00`;
      if ([...sel.options].some((o) => o.value === hundreds)) {
        sel.value = hundreds;
      }
    }
    feedback.className = "inline-alert success";
    feedback.textContent = `Found "${res.title}" — details filled in!`;
  } catch (err) {
    feedback.className = "inline-alert error";
    feedback.textContent = err.message;
  }
}

async function startBarcodeScanner() {
  const feedback = document.getElementById("isbn-feedback");
  if (!("BarcodeDetector" in window)) {
    feedback.className = "inline-alert info";
    feedback.textContent = "Camera barcode detection is not built into this browser. Tip: USB barcode scanners work directly in the ISBN box!";
    feedback.classList.remove("hidden");
    return;
  }
  try {
    const detector = new window.BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a"] });
    const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    state.scannerStream = stream;
    state.scannerActive = true;
    const video = document.getElementById("scanner-video");
    video.srcObject = stream;
    await video.play();
    document.getElementById("scanner-box").classList.remove("hidden");

    const scanLoop = async () => {
      if (!state.scannerActive) return;
      try {
        const codes = await detector.detect(video);
        if (codes.length > 0 && codes[0].rawValue) {
          document.getElementById("book-isbn").value = codes[0].rawValue;
          stopBarcodeScanner();
          await performIsbnLookup();
          return;
        }
      } catch {
        // Ignore single-frame detection errors
      }
      requestAnimationFrame(scanLoop);
    };
    requestAnimationFrame(scanLoop);
  } catch (err) {
    feedback.className = "inline-alert error";
    feedback.textContent = `Could not start camera: ${err.message}`;
    feedback.classList.remove("hidden");
  }
}

function stopBarcodeScanner() {
  state.scannerActive = false;
  if (state.scannerStream) {
    for (const track of state.scannerStream.getTracks()) {
      track.stop();
    }
    state.scannerStream = null;
  }
  document.getElementById("scanner-box").classList.add("hidden");
}

/* ==================== Navigation & Event Wiring ==================== */

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `tab-${tabName}`);
  });
}

function setupEventListeners() {
  // Auth tabs
  document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.authTab;
      document.querySelectorAll("[data-auth-tab]").forEach((b) => b.classList.toggle("active", b === btn));
      document.getElementById("login-form").classList.toggle("hidden", mode !== "login");
      document.getElementById("register-form").classList.toggle("hidden", mode !== "register");
      document.getElementById("auth-error").classList.add("hidden");
    });
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("auth-error");
    errEl.classList.add("hidden");
    const fd = new FormData(e.target);
    try {
      const res = await api("POST", "/api/auth/login", Object.fromEntries(fd.entries()));
      state.user = res.user;
      showApp();
      await refreshAll();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("auth-error");
    errEl.classList.add("hidden");
    const fd = new FormData(e.target);
    try {
      const res = await api("POST", "/api/auth/register", Object.fromEntries(fd.entries()));
      state.user = res.user;
      showApp();
      await refreshAll();
      toast("Library account created! Everything you add will be saved automatically.", "success");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("btn-logout").addEventListener("click", async () => {
    await api("POST", "/api/auth/logout", {});
    state.user = null;
    showAuth();
  });

  // Topbar & Onboarding buttons
  document.getElementById("btn-add-book").addEventListener("click", () => openBookModal());
  document.getElementById("btn-empty-add-book").addEventListener("click", () => openBookModal());
  document.getElementById("btn-quick-checkout").addEventListener("click", () => openCheckoutModal());
  document.getElementById("btn-add-patron").addEventListener("click", () => openPatronModal());
  document.getElementById("btn-new-hold").addEventListener("click", () => openHoldModal());

  document.getElementById("btn-settings").addEventListener("click", () => {
    document.getElementById("settings-library-name").value = state.user.library_name;
    document.getElementById("settings-display-name").value = state.user.display_name;
    document.getElementById("settings-loan-days").value = state.user.default_loan_days;
    document.getElementById("settings-modal").showModal();
  });

  document.getElementById("btn-seed-sample").addEventListener("click", async () => {
    try {
      await api("POST", "/api/demo/seed", {});
      await refreshAll();
      toast("Loaded 10 sample classroom books, borrowers, and demo loans!", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Close dialogs
  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      stopBarcodeScanner();
      document.getElementById(btn.dataset.closeDialog).close();
    });
  });

  // Navigation & Stats shortcuts
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll("[data-stat-filter]").forEach((card) => {
    card.addEventListener("click", async () => {
      switchTab("catalog");
      document.getElementById("filter-status").value = card.dataset.statFilter;
      await refreshAll();
    });
  });

  document.querySelectorAll("[data-stat-tab]").forEach((card) => {
    card.addEventListener("click", () => switchTab(card.dataset.statTab));
  });

  // Search & filters
  let searchTimer = null;
  document.getElementById("catalog-search").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => refreshAll(), 180);
  });
  document.getElementById("patron-search").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => refreshAll(), 180);
  });
  ["filter-status", "filter-dewey", "filter-shelf"].forEach((id) => {
    document.getElementById(id).addEventListener("change", () => refreshAll());
  });

  document.querySelectorAll(".view-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.catalogView = btn.dataset.view;
      document.querySelectorAll(".view-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderCatalog();
    });
  });

  document.querySelectorAll("[data-loan-scope]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.loanScope = btn.dataset.loanScope;
      document.querySelectorAll("[data-loan-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      await refreshAll();
    });
  });

  // ISBN lookup & scanner
  document.getElementById("btn-lookup-isbn").addEventListener("click", performIsbnLookup);
  document.getElementById("btn-scan-isbn").addEventListener("click", startBarcodeScanner);
  document.getElementById("btn-stop-scan").addEventListener("click", stopBarcodeScanner);

  // Quick duration chips in checkout modal
  document.querySelectorAll("[data-days]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("co-due-date").value = defaultDueDate(Number(btn.dataset.days));
    });
  });

  // Forms
  document.getElementById("book-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = Object.fromEntries(fd.entries());
    const id = payload.id;
    delete payload.id;
    try {
      if (id) {
        await api("PUT", `/api/books/${id}`, payload);
        toast("Book updated.", "success");
      } else {
        await api("POST", "/api/books", payload);
        toast("Book added to catalog!", "success");
      }
      stopBarcodeScanner();
      document.getElementById("book-modal").close();
      await refreshAll();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  const handleCheckoutSubmit = async (e, closeModalId = null) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = Object.fromEntries(fd.entries());
    try {
      const res = await api("POST", "/api/loans/checkout", payload);
      toast(`Checked out "${res.loan.book_title}" to ${res.loan.patron_name}.`, "success");
      e.target.reset();
      document.getElementById("desk-due-date").value = defaultDueDate();
      if (closeModalId) document.getElementById(closeModalId).close();
      await refreshAll();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  document.getElementById("checkout-form").addEventListener("submit", (e) => handleCheckoutSubmit(e, "checkout-modal"));
  document.getElementById("desk-checkout-form").addEventListener("submit", (e) => handleCheckoutSubmit(e, null));

  document.getElementById("hold-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api("POST", "/api/holds", Object.fromEntries(fd.entries()));
      toast(`Hold placed for ${res.hold.patron_name} on "${res.hold.book_title}".`, "success");
      document.getElementById("hold-modal").close();
      await refreshAll();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  document.getElementById("patron-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = Object.fromEntries(fd.entries());
    const id = payload.id;
    delete payload.id;
    try {
      if (id) {
        await api("PUT", `/api/patrons/${id}`, payload);
        toast("Borrower updated.", "success");
      } else {
        await api("POST", "/api/patrons", payload);
        toast("Borrower card created!", "success");
      }
      document.getElementById("patron-modal").close();
      await refreshAll();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api("PUT", "/api/auth/settings", Object.fromEntries(fd.entries()));
      state.user = res.user;
      showApp();
      document.getElementById("settings-modal").close();
      toast("Library settings saved.", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Delegated click handlers for dynamic cards/rows/modals
  document.body.addEventListener("click", async (e) => {
    const jumpEl = e.target.closest("[data-jump-dewey]");
    if (jumpEl) {
      switchTab("catalog");
      document.getElementById("filter-dewey").value = jumpEl.dataset.jumpDewey || "";
      await refreshAll();
      return;
    }

    const btn = e.target.closest("[data-action]");
    if (!btn) return;

    const action = btn.dataset.action;
    if (btn.dataset.close) {
      document.getElementById(btn.dataset.close).close();
    }

    try {
      if (action === "checkout") {
        openCheckoutModal(btn.dataset.bookId);
      } else if (action === "place-hold") {
        openHoldModal(btn.dataset.bookId);
      } else if (action === "book-detail") {
        await openBookDetail(btn.dataset.bookId);
      } else if (action === "edit-book") {
        document.getElementById("book-detail-modal").close();
        const book = state.books.find((b) => b.id === Number(btn.dataset.bookId)) || (await api("GET", `/api/books/${btn.dataset.bookId}`)).book;
        openBookModal(book);
      } else if (action === "delete-book") {
        await api("DELETE", `/api/books/${btn.dataset.bookId}`);
        document.getElementById("book-detail-modal").close();
        toast("Book removed from catalog.", "success");
        await refreshAll();
      } else if (action === "checkin") {
        const res = await api("POST", `/api/loans/${btn.dataset.loanId}/checkin`, {});
        if (res.next_hold) {
          toast(`Returned! Next on waitlist: ${res.next_hold.patron_name} (Hold is now Ready).`, "success");
        } else {
          toast(`Checked in "${res.loan.book_title}".`, "success");
        }
        await refreshAll();
        if (btn.dataset.refreshPatron) await openPatronDetail(btn.dataset.refreshPatron);
      } else if (action === "renew") {
        const res = await api("POST", `/api/loans/${btn.dataset.loanId}/renew`, {});
        toast(`Renewed "${res.loan.book_title}" — new due date ${res.loan.due_date}.`, "success");
        await refreshAll();
        if (btn.dataset.refreshBook) await openBookDetail(btn.dataset.refreshBook);
        if (btn.dataset.refreshPatron) await openPatronDetail(btn.dataset.refreshPatron);
      } else if (action === "fulfill-hold") {
        const res = await api("POST", `/api/holds/${btn.dataset.holdId}/fulfill`, {});
        toast(`Checked out "${res.loan.book_title}" to ${res.loan.patron_name}.`, "success");
        await refreshAll();
      } else if (action === "cancel-hold") {
        await api("DELETE", `/api/holds/${btn.dataset.holdId}`);
        toast("Hold cancelled.", "info");
        await refreshAll();
        if (btn.dataset.refreshBook) await openBookDetail(btn.dataset.refreshBook);
      } else if (action === "patron-detail") {
        await openPatronDetail(btn.dataset.patronId);
      } else if (action === "edit-patron") {
        document.getElementById("patron-detail-modal").close();
        const patron = state.patrons.find((p) => p.id === Number(btn.dataset.patronId));
        openPatronModal(patron);
      } else if (action === "delete-patron") {
        await api("DELETE", `/api/patrons/${btn.dataset.patronId}`);
        document.getElementById("patron-detail-modal").close();
        toast("Borrower removed.", "success");
        await refreshAll();
      }
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  setupEventListeners();
  bootstrap().catch((err) => {
    console.error(err);
    toast(err.message || "Failed to initialize ShelfWise.", "error");
  });
});
