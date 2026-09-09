(() => {
  "use strict";

  const {
    childDraftState,
    sameSchoolSuggestion,
    saveWelcomePreferences,
    normalizeWelcomeDraft,
    nextAfterExampleEmail,
    safePreviewReturn
  } = window.DailyNestLogic;
  const STORAGE_KEY = "dailynest-onboarding-design-v1";
  const routes = ["home", "family", "connect", "building", "slow", "reconnect", "quiet", "failed", "preview", "plan", "checkout", "welcome", "email", "instagram"];
  const routeLabels = {
    home: "Homepage",
    family: "Family details",
    connect: "Gmail connection",
    building: "Building preview",
    slow: "Slow preview",
    reconnect: "Reconnect",
    quiet: "No matching mail",
    failed: "Connection failed",
    preview: "Sample briefing",
    plan: "Plan choice",
    checkout: "Checkout boundary",
    welcome: "Welcome and settings",
    email: "Email return",
    instagram: "Instagram entry"
  };
  const detectedTimezone = (() => {
    try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York"; }
    catch (_) { return "America/New_York"; }
  })();
  const initialState = {
    children: [],
    draft: { name: "", school: "", grade: "", notInSchool: false },
    editing: null,
    plan: "annual",
    previewReturnRoute: "preview",
    welcomeDraft: { deliveryTime: "7:00 AM", timezone: detectedTimezone, partnerEmail: "", phone: "", textOptIn: false },
    savedPreferences: null,
    complete: false,
    instagramEmail: "",
    instagramSubmitted: false
  };

  const esc = (value) => String(value ?? "").replace(/[&<>'"]/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;"
  })[char]);
  const loadState = () => {
    try {
      const parsed = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || "null");
      if (!parsed || typeof parsed !== "object") return structuredClone(initialState);
      const legacyWelcome = parsed.welcomeDraft || {
        deliveryTime: parsed.deliveryTime,
        timezone: parsed.timezone,
        partnerEmail: parsed.partnerEmail,
        phone: parsed.phone,
        textOptIn: parsed.textOptIn
      };
      if (!legacyWelcome.timezone) legacyWelcome.timezone = detectedTimezone;
      const saved = parsed.savedPreferences ? saveWelcomePreferences(parsed.savedPreferences) : null;
      return {
        ...initialState,
        ...parsed,
        children: Array.isArray(parsed.children) ? parsed.children : [],
        draft: { ...initialState.draft, ...(parsed.draft || {}) },
        previewReturnRoute: safePreviewReturn(parsed.previewReturnRoute),
        welcomeDraft: normalizeWelcomeDraft(legacyWelcome),
        savedPreferences: saved?.ok ? saved.value : null,
        instagramSubmitted: parsed.instagramSubmitted === true
      };
    } catch (_) {
      return structuredClone(initialState);
    }
  };
  let state = loadState();
  let lastFocus = null;
  let toastTimer;
  const save = () => sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  const go = route => { location.hash = route; };
  const route = () => {
    const value = location.hash.replace(/^#\/?/, "").split("?")[0] || "home";
    return routes.includes(value) ? value : "home";
  };
  const toast = message => {
    const node = document.getElementById("toast");
    node.textContent = message;
    node.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove("show"), 2600);
  };

  function reviewBar(current) {
    document.getElementById("reviewBar").innerHTML = `
      <div class="review-note"><span class="review-dot"></span><span>Design preview · sample data · no accounts or payments</span></div>
      <div class="review-tools">
        <label for="reviewRoute" class="sr-only">Inspect a prototype screen</label>
        <select id="reviewRoute" aria-label="Inspect a prototype screen">
          ${routes.map(key => `<option value="${key}" ${key === current ? "selected" : ""}>${routeLabels[key]}</option>`).join("")}
        </select>
        <button type="button" id="useSample">Use sample family</button>
        <button type="button" id="resetDemo">Reset</button>
      </div>`;
    document.getElementById("reviewRoute").addEventListener("change", event => go(event.target.value));
    document.getElementById("useSample").addEventListener("click", () => {
      state.children = [
        { name: "Sage", school: "Maple Grove Elementary", grade: "3rd grade", notInSchool: false },
        { name: "Theo", school: "Maple Grove Elementary", grade: "Kindergarten", notInSchool: false }
      ];
      state.draft = { ...initialState.draft };
      state.editing = null;
      save();
      toast("Sample family added for this browser session.");
      if (route() === "family" || route() === "connect") render();
      else go("family");
    });
    document.getElementById("resetDemo").addEventListener("click", () => {
      sessionStorage.removeItem(STORAGE_KEY);
      state = structuredClone(initialState);
      closeModal();
      go("home");
      render();
      toast("Prototype reset.");
    });
  }

  function header(current) {
    const flowRoutes = ["family", "connect", "building", "slow", "reconnect", "quiet", "failed", "preview", "plan", "checkout", "welcome", "email", "instagram"];
    const isFlow = flowRoutes.includes(current);
    document.getElementById("siteHeader").classList.toggle("flow-header", isFlow);
    let step = 0;
    if (current === "family") step = 1;
    if (["instagram", "connect", "reconnect", "failed"].includes(current)) step = 2;
    if (["building", "slow", "quiet", "preview", "email"].includes(current)) step = 3;
    if (["plan", "checkout", "welcome"].includes(current)) step = 4;
    const flowLabels = current === "welcome" ? [[1,"Family"],[2,"Connect"],[3,"Preview"],[4,"Setup"]] : [[1,"Family"],[2,"Connect"],[3,"Preview"],[4,"Plan"]];
    document.getElementById("siteHeader").innerHTML = `
      <a class="brand-link" href="#home" aria-label="DailyNest home"><img src="/static/brand/logo-horizontal.svg" alt="DailyNest"></a>
      ${isFlow ? `
        <div class="flow-steps" aria-label="Signup progress">
          ${flowLabels.map(([n,label], i) => `${i ? '<span class="flow-line"></span>' : ''}<span class="flow-step ${step === n ? "active" : ""}"><i>${n}</i><span>${label}</span></span>`).join("")}
        </div>` : `
        <nav class="main-nav" aria-label="Main navigation">
          <a href="#how-it-works">How it works</a><a href="#pricing">Pricing</a><a href="#faq">Questions</a>
          <a class="nav-cta" href="#family">See my briefing</a>
        </nav>`}
    `;
  }

  function gmailMark() {
    return `<svg class="gmail-mark" viewBox="0 0 28 22" aria-hidden="true"><path fill="#4285f4" d="M2 5.2v14.3c0 1 .8 1.8 1.8 1.8h3.1V9.9L2 6.2z"/><path fill="#34a853" d="M21.1 9.9v11.4h3.1c1 0 1.8-.8 1.8-1.8V6.2z"/><path fill="#fbbc04" d="M21.1 9.9 14 15.2 6.9 9.9V5.3L14 10.6l7.1-5.3z"/><path fill="#ea4335" d="M2 6.2V4.8c0-2.2 2.5-3.4 4.2-2.1L14 8.5l7.8-5.8C23.5 1.4 26 2.6 26 4.8v1.4l-4.9 3.7L14 15.2 6.9 9.9z"/></svg>`;
  }

  function sampleInbox() {
    const rows = [
      ["Health Office", "School health forms due", "Please complete Ethan’s annual forms", "9:42 AM", "relevant"],
      ["The Daily Brief", "Today’s top stories", "Your weekday news roundup", "8:18 AM", "ordinary"],
      ["Westside Ballet", "Fall ballet class starts tomorrow", "Lily’s class begins at 3:15 pm", "Yesterday", "relevant"],
      ["Maple Grove Pre-K", "Pre-K Phase Begins", "Thursday pickup is at 11:30 am", "Yesterday", "relevant"],
      ["River City Soccer", "Practice time changed", "Ethan’s Saturday practice moved to 11:00 am", "Aug 28", "relevant"],
      ["Neighborhood Market", "Your weekend savings", "Fresh picks and local specials", "Aug 28", "ordinary"]
    ];
    return `<div class="gmail-window" aria-label="Fictional Gmail sample inbox">
      <div class="gmail-topbar"><span class="gmail-menu" aria-hidden="true">☰</span><span class="gmail-brand">${gmailMark()}<b>Gmail</b></span><div class="gmail-search"><span aria-hidden="true">⌕</span><span>Search mail</span><b aria-hidden="true">⌄</b></div><div class="gmail-tools" aria-hidden="true"><span>?</span><span>⚙</span><span>⋮</span><i>S</i></div></div>
      <div class="gmail-body"><aside class="gmail-sidebar"><span class="gmail-compose"><b>＋</b> Compose</span><span class="selected">▰ <b>Inbox</b><i>7</i></span><span>☆ Starred</span><span>◷ Snoozed</span><span>▷ Sent</span><span>▱ Drafts</span></aside><div class="gmail-main"><div class="gmail-mailbar"><span>☐</span><span>↻</span><span>⋮</span><span class="gmail-count">1-50 of 2,184</span></div><div class="gmail-tabs"><span class="active"><i>▣</i> Primary</span><span><i>⌁</i> Promotions</span><span><i>♙</i> Social</span></div><div class="gmail-sample-label">Sample inbox · fictional messages</div><div class="gmail-rows">${rows.map(([sender, subject, previewText, time, kind]) => `<div class="gmail-row ${kind}"><span class="gmail-check">☐</span><span class="gmail-star">☆</span><strong>${sender}</strong><span class="gmail-message"><b>${subject}</b><span> - ${previewText}</span></span><time>${time}</time></div>`).join("")}</div></div></div>
    </div>`;
  }

  // Mirrors templates/sample_digest.html, verified against the public sample on September 8, 2026.
  function publicSampleDigest(size = "large") {
    const actions = `<div class="sample-actions"><span>+ Calendar</span><span class="sample-secondary"><i>Hide</i><i>See email</i></span></div>`;
    return `<article class="public-sample-digest ${size === "phone" ? "phone-digest" : "large-digest"}">
      <div class="sample-brand"><img src="/static/brand/logo-horizontal.svg" alt="DailyNest"></div>
      <h3>This week ahead, Sarah.</h3><div class="sample-divider"><i></i><i></i><i></i></div>
      <p class="sample-eyebrow">Today</p><div class="sample-item"><div class="sample-item-top"><p class="sample-title">School health forms due</p><span class="sample-kid ethan">Ethan</span></div>${actions}</div>
      <p class="sample-eyebrow">Tomorrow</p><div class="sample-item"><div class="sample-item-top"><p class="sample-title">Fall ballet class starts <span class="sample-time">· 3:15 pm</span></p><span class="sample-kid lily">Lily</span></div>${actions}</div>
      <p class="sample-eyebrow">Next week</p><div class="sample-item"><div class="sample-item-top"><span class="sample-date">Thu, Sep 3</span><span class="sample-kid lily">Lily</span></div><p class="sample-title">Pre-K Phase Begins</p><p class="sample-meta">Pick up at 11:30 am</p>${actions}</div>
      <div class="sample-item"><div class="sample-item-top"><span class="sample-date">Sat, Sep 5</span><span class="sample-kid ethan">Ethan</span></div><p class="sample-title">Soccer practice <span class="sample-time">· 11:00 am</span></p><p class="sample-meta">Time changed, was 9:00 am</p>${actions}</div>
      <div class="sample-signoff">You're on top of it. Enjoy your day.</div>
    </article>`;
  }

  function home() {
    return `
      <section class="hero">
        <div class="container hero-grid">
          <div class="hero-copy">
            <p class="eyebrow">Your school inbox, sorted</p>
            <h1 class="display"><span class="coral">School emails,</span><br><em>read for you.</em></h1>
            <p class="lede">One practical daily briefing for school, activities, and the evening reminders that are easiest to miss.</p>
            <div class="button-row">
              <a class="btn btn-primary" href="#family">See my first briefing <span class="arrow">→</span></a>
              <a class="btn btn-secondary" href="#how-it-works">See how it works</a>
            </div>
            <p class="micro-note">See your first briefing before you choose a plan.</p>
          </div>
          <div class="story-stage" aria-label="Fictional Gmail inbox beside the public DailyNest sample briefing">
            <div class="hero-gmail" aria-hidden="true">${sampleInbox()}</div>
            <div class="iphone" aria-hidden="true"><i class="iphone-button action"></i><i class="iphone-button volume-up"></i><i class="iphone-button volume-down"></i><div class="iphone-screen"><div class="iphone-status"><span>9:41</span><span class="dynamic-island"></span><span class="status-icons"><svg viewBox="0 0 57 12"><g fill="currentColor"><rect x="0" y="8" width="3" height="4" rx="1"/><rect x="5" y="6" width="3" height="6" rx="1"/><rect x="10" y="3" width="3" height="9" rx="1"/><rect x="15" width="3" height="12" rx="1"/></g><path d="M25 4.2a10 10 0 0 1 13 0M28 7.2a5.8 5.8 0 0 1 7 0M31.5 10.2h.1" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><rect x="43" y="2" width="11" height="8" rx="2" fill="none" stroke="currentColor"/><rect x="44.5" y="3.5" width="7.5" height="5" rx="1" fill="currentColor"/><path d="M55.2 4.5v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg></span></div><div class="iphone-content">${publicSampleDigest("phone")}</div><span class="home-indicator"></span></div></div>
            <p class="story-caption">Fictional sample inbox · Public sample briefing</p>
          </div>
        </div>
      </section>
      <section class="benefit-strip"><div class="container benefit-grid">
        <div class="benefit"><span class="benefit-num">01</span><p><strong>Read once</strong>One calm briefing each day.</p></div>
        <div class="benefit"><span class="benefit-num">02</span><p><strong>Know what matters</strong>Dates, asks, and changes rise first.</p></div>
        <div class="benefit"><span class="benefit-num">03</span><p><strong>Keep the source</strong>Open the original email anytime.</p></div>
      </div></section>
      <section id="how-it-works" class="demo-section"><div class="container">
        <div class="split-heading"><div><p class="eyebrow">From inbox to briefing</p><h2 class="section-title">The useful part,<br><em>already pulled out.</em></h2></div><p class="lede">DailyNest looks across the school and activity emails you choose to connect, then gives you one readable plan. This is sample content.</p></div>
        <div class="product-proof"><div class="proof-inbox" aria-hidden="true">${sampleInbox()}</div><div class="proof-email"><div class="proof-email-bar"><span><i></i><i></i><i></i></span><strong>DailyNest · This week ahead</strong><span>Sample</span></div>${publicSampleDigest("large")}</div></div>
        <div class="proof-caption"><span>Fictional messages show how relevant updates can appear among ordinary email.</span><a href="https://dailynest.io/sample-digest" target="_blank" rel="noopener">Read the full sample <span aria-hidden="true">↗</span></a></div>
      </div></section>
      <section class="cases"><div class="container"><p class="eyebrow">What makes the cut</p><h2 class="section-title">The notes that shape<br><em>your family's week.</em></h2><div class="case-list">
        <div class="case-row"><span class="case-no">01</span><h3>A date moved</h3><p>Early dismissal, a rescheduled practice, or library day on Wednesday this time.</p></div>
        <div class="case-row"><span class="case-no">02</span><h3>A parent needs to act</h3><p>Sign the form, pack the snack, send the blue shirt, or reply by Friday.</p></div>
        <div class="case-row"><span class="case-no">03</span><h3>A detail belongs to one child</h3><p>School and grade help keep each note with the right child. DailyNest does not guess.</p></div>
      </div></div></section>
      <section class="trust"><div class="container trust-grid"><div class="trust-note"><p class="eyebrow">Built for trust</p><h2 class="section-title">Your inbox stays<br><em>your inbox.</em></h2><p class="lede">You choose whether to connect Gmail. DailyNest asks for read-only access to the emails used for your briefing.</p></div><div class="trust-list">
        <div class="trust-item"><span class="trust-icon">R</span><div><h3>Read-only access</h3><p>DailyNest cannot send, delete, or edit your email.</p></div></div>
        <div class="trust-item"><span class="trust-icon">S</span><div><h3>Sources stay attached</h3><p>Each item can link back to the original message, so you can check the full context.</p></div></div>
        <div class="trust-item"><span class="trust-icon">C</span><div><h3>You can disconnect</h3><p>Remove access from your Google account settings whenever you choose.</p></div></div>
      </div></div></section>
      <section id="pricing" class="pricing-section"><div class="container"><div class="split-heading"><div><p class="eyebrow">Back-to-school offer</p><h2 class="section-title">Try the calm first.<br><em>Decide after.</em></h2></div><p class="lede">See your first briefing, then start with 30 days free. Choose annual or monthly only when you're ready.</p></div><div class="pricing-card"><div class="price-copy"><span class="offer">Offer through September 15</span><div class="price">$119 <small>per year</small></div><p>About $9.92 per month, billed annually after the trial.</p><ul class="plain-list"><li>30 days free</li><li>One daily family briefing</li><li>Original sources included</li></ul><a class="btn btn-coral" href="#family">See my first briefing <span class="arrow">→</span></a></div><div class="price-side"><p class="eyebrow">Prefer monthly?</p><div class="price">$14 <small>per month</small></div><p>Same 30-day trial. Card required at checkout. Cancel before the trial ends and you will not be charged.</p></div></div></div></section>
      <section id="faq" class="faq"><div class="container faq-grid"><div><p class="eyebrow">Good questions</p><h2 class="section-title">Before you<br><em>connect.</em></h2></div><div>
        <details><summary>Will DailyNest send email from my account?</summary><p>No. The requested Gmail permission is read-only. DailyNest cannot send, delete, or edit your mail.</p></details>
        <details><summary>Why ask for school and grade?</summary><p>Those details help keep similar names, school newsletters, and sibling schedules in the right context. DailyNest should not infer a child's identity from an inbox.</p></details>
        <details><summary>What if there is nothing relevant?</summary><p>DailyNest should say that plainly. It should never invent a complete briefing or pretend a scan has finished early.</p></details>
        <details><summary>Do I need a card to see my first briefing?</summary><p>No. You see your complete first briefing before plan choice and checkout.</p></details>
      </div></div></section>
      <footer class="site-footer"><div class="container footer-inner"><img src="/static/brand/logo-horizontal.svg" alt="DailyNest"><span>Private design prototype · sample content only</span></div></footer>`;
  }

  function family() {
    const children = state.children.map((child, index) => `
      <article class="child-card"><div class="child-card-head"><div><h3>${esc(child.name)}</h3><p>${esc(child.notInSchool ? "Not in school · family context" : `${child.school} · ${child.grade}`)}</p></div><div class="child-actions"><button type="button" class="text-action" data-edit-child="${index}">Edit</button><button type="button" class="text-action remove" data-remove-child="${index}">Remove</button></div></div></article>`).join("");
    const schoolSuggestion = sameSchoolSuggestion(state.children);
    const sameSchool = schoolSuggestion && !state.draft.school && !state.draft.notInSchool
      ? `<div class="same-school"><span>Same school as ${esc(schoolSuggestion.name)}?</span><button type="button" id="sameSchool" data-school="${esc(schoolSuggestion.school)}">Use ${esc(schoolSuggestion.school)}</button></div>` : "";
    return `
      <section class="flow-page v2-flow"><div class="container flow-layout"><div>
        <div class="flow-intro"><p class="eyebrow">Start with your family</p><h1>Who should we<br><em>listen for?</em></h1><p>School and grade help DailyNest keep similar names and sibling updates straight. Add each child whose updates belong in your briefing.</p></div>
        <div class="form-card">
          ${state.children.length ? `<div class="form-section"><span class="field-label">Your family</span><div class="child-list">${children}</div></div>` : ""}
          <form id="childForm" novalidate>
            <div class="form-section"><span class="field-label">${state.editing !== null ? "Edit child" : state.children.length ? "Add a sibling" : "First child"}</span>
              <div class="field" id="nameField"><label for="childName">First name</label><input id="childName" name="childName" autocomplete="off" value="${esc(state.draft.name)}" required><p class="field-error">Add a first name.</p></div>
              <label class="check-row"><input id="notInSchool" type="checkbox" ${state.draft.notInSchool ? "checked" : ""}><span>Not in school right now <small style="display:block;color:var(--mute)">We will use family and activity context instead.</small></span></label>
              <div id="schoolFields" ${state.draft.notInSchool ? "hidden" : ""}>
                <div class="field" id="schoolField"><label for="school">School</label><input id="school" name="school" autocomplete="organization" value="${esc(state.draft.school)}" required><p class="field-error">Add the school, or choose “Not in school.”</p></div>
                ${sameSchool}
                <div class="field" id="gradeField"><label for="grade">Grade</label><select id="grade" name="grade" required><option value="">Choose a grade</option>${["Preschool","Pre-K","Kindergarten","1st grade","2nd grade","3rd grade","4th grade","5th grade","6th grade","7th grade","8th grade","9th grade","10th grade","11th grade","12th grade"].map(grade => `<option ${state.draft.grade === grade ? "selected" : ""}>${grade}</option>`).join("")}</select><p class="field-error">Choose a grade.</p></div>
              </div>
              <div class="form-actions"><button class="btn btn-secondary btn-small" type="submit">${state.editing !== null ? "Save changes" : "Save child"}</button>${state.editing !== null ? '<button class="btn btn-link" id="cancelEdit" type="button">Cancel edit</button>' : ""}</div>
            </div>
          </form>
          <div class="form-actions"><button class="btn btn-primary" id="familyContinue" type="button">Continue to Gmail <span class="arrow">→</span></button><a class="btn btn-link" href="#home">Back to homepage</a></div>
        </div>
      </div><aside class="flow-aside"><div class="aside-card"><h3>Why this matters</h3><p>“Third-grade field trip” and “Sage's field trip” can be the same thing. A little context helps connect them without guessing.</p></div><div class="aside-card"><h3>Private design review</h3><p>Drafts stay in this browser tab's session storage. They are not sent anywhere.</p></div></aside></div></section>`;
  }

  function familySummary() {
    if (!state.children.length) return `<p class="state-callout neutral">No children added yet. <a href="#family">Add family details</a> to see them here.</p>`;
    return `<div class="family-summary">${state.children.map(child => `<div class="summary-kid"><span class="initial">${esc(child.name.charAt(0).toUpperCase())}</span><span><strong>${esc(child.name)}</strong><small>${esc(child.notInSchool ? "Family and activity context" : `${child.school} · ${child.grade}`)}</small></span></div>`).join("")}</div>`;
  }

  function connect(mode = "connect") {
    const reconnect = mode === "reconnect";
    return `<section class="flow-page v2-flow"><div class="container flow-layout"><div><div class="flow-intro"><p class="eyebrow">${reconnect ? "Connection needs attention" : "Next, your inbox"}</p><h1>${reconnect ? "Reconnect without<br><em>starting over.</em>" : "See the useful parts,<br><em>keep control.</em>"}</h1><p>${reconnect ? "Your family details are still here. Reconnect Gmail to keep building your briefing." : "Connect the Gmail account that receives updates about your kids, from school, activities, camp, and more. DailyNest uses read-only access to build your first briefing."}</p></div><div class="content-card">
      <h2 style="margin:0;font:600 1.6rem var(--serif);color:var(--ink)">${reconnect ? "Your saved family" : "What DailyNest would request"}</h2>${familySummary()}
      <div class="permission-list"><div class="permission"><span class="tick">✓</span><div><strong>Read email you choose to connect</strong><p>Used to find school, activity, and family logistics for the briefing.</p></div></div><div class="permission"><span class="tick">✓</span><div><strong>Read-only means read-only</strong><p>DailyNest cannot send, delete, or edit your email.</p></div></div><div class="permission"><span class="tick">✓</span><div><strong>Disconnect when you choose</strong><p>Access can be removed from your Google account settings.</p></div></div></div>
      <div class="security-note">Google will show the exact read-only permission before you choose whether to connect.</div>
      <div class="form-actions"><button type="button" class="btn btn-primary" data-action="connect-gmail">${reconnect ? "Reconnect Gmail" : "Connect Gmail"} <span class="arrow">→</span></button><a class="btn btn-link" href="#family">Edit family</a></div>
    </div></div><aside class="flow-aside"><div class="aside-card"><h3>What stays saved</h3><p>Your entered family, plan choice, and delivery preference remain in this browser session as you move through the prototype.</p></div><div class="aside-card"><h3>What is simulated</h3><p>Google approval, inbox access, source matching, and preview generation are all design-only steps here.</p></div></aside></div></section>`;
  }

  function building(mode = "building") {
    const content = {
      building: ["Preparing your preview", "DailyNest would securely read the connected school and activity mail, then organize what belongs in a useful briefing."],
      slow: ["Still sorting through it", "Some inboxes take longer. You can keep going while the preview prepares, without losing your family details."],
      quiet: ["No matching mail found", "There is no personal preview to show from this result. You can check the connection, view a clearly labeled sample, or continue to a plan."],
      failed: ["The connection did not finish", "No inbox was connected in this demonstration. Your family details are still saved, so you can try the boundary again."]
    }[mode];
    const isError = mode === "failed";
    const isQuiet = mode === "quiet";
    const actions = isError
      ? '<button class="btn btn-primary" data-action="retry-connect">Try connection again</button><a class="btn btn-link" href="#family">Edit family</a>'
      : isQuiet
        ? '<button class="btn btn-secondary" data-action="sample-preview">View sample briefing</button><button class="btn btn-primary" data-plan-from="quiet">Continue to plan</button><a class="btn btn-link" href="#reconnect">Check connection</a>'
        : `<button class="btn btn-secondary" data-action="sample-preview">${mode === "building" ? "Review shortcut: show sample briefing" : "View sample briefing"}</button><button class="btn btn-primary" data-plan-from="${mode}">Continue to plan</button>`;
    return `<section class="flow-page"><div class="narrow"><div class="content-card building-stage"><p class="eyebrow">${isError ? "Connection interrupted" : mode === "quiet" ? "Quiet inbox state" : "A look before payment"}</p><div class="paper-machine" aria-hidden="true"><div class="machine-inbox"></div><div class="machine-path"></div><div class="machine-bird">N</div><div class="machine-brief"></div></div><div class="status-copy"><h2>${content[0]}</h2><p>${content[1]}</p></div>
      <div class="state-callout ${isError ? "" : mode === "slow" ? "blue" : "neutral"}">${isError ? "No account changes were made." : isQuiet ? "This empty state does not create a personal preview. Sample content remains fictional." : "Review-only controls below simulate the next step. No preview was generated here."}</div>
      <div class="form-actions" style="justify-content:center">${actions}</div>
    </div></div></section>`;
  }

  function preview() {
    return `<section class="preview-page"><div class="container"><div class="preview-label"><span><strong>Example briefing.</strong> Sample family below. This is not a result from the names you entered.</span><a href="#family">Edit my family</a></div><article class="briefing-sheet"><header class="briefing-mast"><img src="/static/brand/logo-horizontal.svg" alt="DailyNest"><span class="briefing-date">Tuesday, September 8<br>Sample family</span></header><div class="briefing-hello"><p class="eyebrow">Your family briefing</p><h1>Good morning,<br><em>Maya.</em></h1><p>One thing for tonight, plus the changes coming up this week.</p></div>
      <section class="brief-section"><div class="brief-section-head"><h2>One thing today</h2></div><article class="brief-card"><i class="brief-card-bar"></i><div><h3>Return Sage's library books for September 9</h3><p>Library day moved to Wednesday. Put both books in Sage's backpack tonight.</p><div class="brief-meta"><span class="kid-pill">Sage</span><span>Maple Grove · Room 12</span><button class="source-link" data-source="newsletter">View original</button></div></div></article></section>
      <section class="brief-section"><div class="brief-section-head"><h2>Coming up</h2></div><article class="brief-card blue"><i class="brief-card-bar"></i><div><h3>September 11 dismissal is at 12:15 PM</h3><p>Pickup begins at the normal car line. Buses run on the school's adjusted schedule.</p><div class="brief-meta"><span class="kid-pill blue">Household</span><span>September 11 · 12:15 PM</span><button class="source-link" data-source="dismissal">View original</button></div></div></article><article class="brief-card"><i class="brief-card-bar"></i><div><h3>Theo's soccer team arrives at 8:40 AM on September 12</h3><p>Players should wear the blue jersey and bring a labeled water bottle.</p><div class="brief-meta"><span class="kid-pill">Theo</span><span>September 12 · Riverside Field</span><button class="source-link" data-source="soccer">View original</button></div></div></article></section>
      <section class="brief-section"><div class="brief-section-head"><h2>Good to know</h2></div><article class="brief-card neutral"><i class="brief-card-bar"></i><div><h3>Picture retakes are September 17</h3><p>No action needed if you are happy with the first set.</p><div class="brief-meta"><span class="kid-pill blue">Household</span><span>September 17</span><button class="source-link" data-source="pictures">View original</button></div></div></article></section>
    </article><div class="preview-cta"><p><strong>Want this every day?</strong>Choose your plan, then start your free trial.</p><a class="btn btn-coral" href="#plan" data-plan-from="preview">Keep my daily briefing coming <span class="arrow">→</span></a></div></div></section>`;
  }

  function plan() {
    const annual = state.plan === "annual";
    const returnRoute = safePreviewReturn(state.previewReturnRoute);
    const returnLabel = returnRoute === "preview" ? "Return to briefing" : "Return to preview status";
    return `<section class="flow-page v2-flow"><div class="container flow-layout"><div><div class="flow-intro"><p class="eyebrow">Keep it coming</p><h1>Your briefing,<br><em>on your schedule.</em></h1><p>Choose how you would pay after the 30-day free trial.</p></div><div class="content-card"><div class="plan-toggle" role="radiogroup" aria-label="Billing cadence"><label class="plan-option"><input type="radio" name="plan" value="annual" ${annual ? "checked" : ""}><span class="plan-box"><strong>Annual</strong><span class="plan-price">$119 <small>per year</small></span><span style="display:block;color:var(--dim);font-size:.8rem">About $9.92 per month</span><span class="save-tag">Back-to-school offer · through Sep 15</span></span></label><label class="plan-option"><input type="radio" name="plan" value="monthly" ${!annual ? "checked" : ""}><span class="plan-box"><strong>Monthly</strong><span class="plan-price">$14 <small>per month</small></span><span style="display:block;color:var(--dim);font-size:.8rem">Billed monthly after trial</span></span></label></div>
      <div class="terms-box" id="trialTerms"><strong>30 days free. Card required.</strong> ${annual ? "$119 per year" : "$14 per month"} after trial unless cancelled.</div>
      <div class="form-actions"><button class="btn btn-primary" data-action="to-checkout">Continue to secure checkout <span class="arrow">→</span></button><a class="btn btn-link" href="#${returnRoute}">${returnLabel}</a></div></div></div><aside class="flow-aside"><div class="aside-card"><h3>What happens next</h3><p>Continue to secure Stripe checkout. DailyNest does not store your card details.</p></div><div class="aside-card"><h3>Offer detail</h3><p>The annual offer runs through September 15. Cancel during the trial and you will not be charged.</p></div></aside></div></section>`;
  }

  function checkout() {
    const price = state.plan === "annual" ? "$119 per year" : "$14 per month";
    const returnRoute = safePreviewReturn(state.previewReturnRoute);
    return `<section class="flow-page"><div class="narrow"><div class="content-card welcome-card"><div class="success-seal" style="border-color:var(--blue);color:var(--blue)">S</div><p class="eyebrow">Secure checkout boundary</p><h1 style="margin:.2rem 0;font:400 3rem/1 var(--serif);color:var(--ink)">Stripe checkout<br><em>would open here.</em></h1><p class="lede" style="margin:1rem auto">No card details are collected in this design. Production would show 30 days free, then ${price} unless cancelled.</p><div class="state-callout neutral">This is a navigation demonstration. It is not a Stripe screen, payment form, trial, or purchase.</div><div class="form-actions" style="justify-content:center"><button class="btn btn-primary" data-action="checkout-success">Show successful checkout <span class="arrow">→</span></button><a class="btn btn-secondary" href="#${returnRoute}">Return to preview status</a><a class="btn btn-link" href="#plan">Change plan</a></div></div></div></section>`;
  }

  function welcome() {
    const completed = state.complete;
    const draft = normalizeWelcomeDraft(state.welcomeDraft);
    const saved = state.savedPreferences || saveWelcomePreferences(initialState.welcomeDraft).value;
    const deliveryOptions = Array.from({ length: 48 }, (_, index) => {
      const hour24 = Math.floor(index / 2);
      const minutes = index % 2 ? "30" : "00";
      const suffix = hour24 < 12 ? "AM" : "PM";
      const hour12 = hour24 % 12 || 12;
      const label = `${hour12}:${minutes} ${suffix}`;
      return `<option ${draft.deliveryTime === label ? "selected" : ""}>${label}</option>`;
    }).join("");
    const supportedZones = [
      ["America/New_York", "Eastern Time (ET)"], ["America/Chicago", "Central Time (CT)"],
      ["America/Denver", "Mountain Time (MT)"], ["America/Phoenix", "Arizona (MST)"],
      ["America/Los_Angeles", "Pacific Time (PT)"], ["America/Anchorage", "Alaska Time (AKT)"],
      ["Pacific/Honolulu", "Hawaii Time (HT)"]
    ];
    if (!supportedZones.some(([value]) => value === detectedTimezone)) supportedZones.unshift([detectedTimezone, `${detectedTimezone} (device)`]);
    if (!supportedZones.some(([value]) => value === draft.timezone)) supportedZones.unshift([draft.timezone, `${draft.timezone} (saved)`]);
    const timezoneOptions = supportedZones.map(([value, label]) => `<option value="${esc(value)}" ${draft.timezone === value ? "selected" : ""}>${esc(label)}</option>`).join("");
    const partnerSummary = saved.partnerEmail ? `Selected: ${esc(saved.partnerEmail)}` : "Not selected";
    const textSummary = saved.textOptIn ? `Selected for ${esc(saved.phone)}` : "Not selected";
    return `<section class="flow-page v2-flow"><div class="narrow"><div class="flow-intro" style="text-align:center"><div class="success-seal">✓</div><p class="eyebrow">${completed ? "You're all set" : "Welcome to DailyNest"}</p><h1>${completed ? "Your preferences<br><em>are saved.</em>" : "Make DailyNest<br><em>work for you.</em>"}</h1><p>${completed ? "You can change them anytime." : "Choose when your briefing arrives. Partner invites and text reminders are optional."}</p></div><div class="content-card welcome-card">
      ${completed ? `<div class="completion preference-summary"><h3>Saved setup</h3><p><strong>Delivery:</strong> ${esc(saved.deliveryTime)} · ${esc(saved.timezone)}</p><p><strong>Partner:</strong> ${partnerSummary}</p><p><strong>Text reminders:</strong> ${textSummary}</p><small>Design preview only. No schedule, invitation, or text was created.</small></div><div class="form-actions" style="justify-content:center"><button class="btn btn-primary" type="button" data-action="edit-preferences">Edit preferences</button><a class="btn btn-link" href="#home">Return to homepage</a></div>` : `<form id="welcomeForm"><div class="schedule-grid"><div class="field"><label for="deliveryTime">Delivery time</label><select id="deliveryTime">${deliveryOptions}</select></div><div class="field"><label for="timezone">Time zone</label><select id="timezone">${timezoneOptions}</select></div></div>
        <div class="optional-section"><h3>Invite a partner <span class="no-send">No send</span></h3><p>Share the daily briefing with another parent or caregiver.</p><div class="field"><label for="partnerEmail">Partner email</label><input id="partnerEmail" type="email" value="${esc(draft.partnerEmail)}" placeholder="partner@example.com"></div></div>
        <div class="optional-section"><h3>Text reminders <span class="no-send">No send</span></h3><p>Get a short text when something needs your attention.</p><div class="field" id="phoneField"><label for="phone">US mobile number</label><input id="phone" type="tel" value="${esc(draft.phone)}" placeholder="(555) 555-5555"><p class="field-error">Enter a valid US mobile number to turn on texts.</p></div><label class="check-row"><input type="checkbox" id="textOptIn" ${draft.textOptIn ? "checked" : ""}><span>Send me text reminders.</span></label></div>
        <div class="form-actions" style="justify-content:center"><button class="btn btn-primary" type="submit">Save my preferences</button><button class="btn btn-link" type="button" data-action="skip-settings">Skip for now</button></div></form>`}
    </div></div></section>`;
  }

  function emailReturn() {
    return `<section class="flow-page"><div class="narrow"><div class="return-card content-card welcome-card"><div class="email-envelope">DailyNest</div><p class="eyebrow">Secure-link concept</p><h1 style="margin:.2rem 0;font:400 3rem/1 var(--serif);color:var(--ink)">Your preview is<br><em>ready to return to.</em></h1><p class="lede" style="margin:1rem auto">A real email link would restore an authenticated preview. This demonstration stores only local browser state and sends no email.</p>${familySummary()}<div class="form-actions" style="justify-content:center"><a class="btn btn-primary" href="#preview">Open example briefing <span class="arrow">→</span></a><a class="btn btn-secondary" href="#plan">Continue to plan</a></div></div></div></section>`;
  }

  function instagram() {
    if (state.instagramSubmitted) {
      return `<section class="flow-page v2-flow instagram-page"><div class="instagram-shell"><div class="content-card instagram-card"><p class="eyebrow">Design simulation</p><h1>Example email link</h1><p class="instagram-lede">No email was actually sent. This review-only control shows where the secure link would continue.</p><button class="btn btn-primary instagram-submit" type="button" data-action="open-example-email">Open example email link <span class="arrow">→</span></button><button class="btn btn-link" type="button" data-action="edit-instagram-email">Use a different email</button></div><p class="instagram-demo-note"><strong>Private design review:</strong> the email handoff is simulated and resumes at ${nextAfterExampleEmail(state.children) === "connect" ? "Gmail connection" : "family details"}.</p></div></section>`;
    }
    return `<section class="flow-page v2-flow instagram-page"><div class="instagram-shell"><div class="content-card instagram-card"><p class="eyebrow">One quick step</p><h1>Connect Gmail</h1><p class="instagram-lede">Google needs you to open this outside Instagram. We’ll email you a link so you can pick up where you left off.</p><form id="instagramForm"><div class="field" id="instagramEmailField"><label for="instagramEmail">Email address</label><input id="instagramEmail" type="email" value="${esc(state.instagramEmail)}" placeholder="you@example.com" required><p class="field-error">Add a valid email address.</p></div><button class="btn btn-primary instagram-submit" type="submit">Email me a link <span class="arrow">→</span></button></form></div><p class="instagram-demo-note"><strong>Private design review:</strong> the email handoff is simulated. No email is actually sent.</p></div></section>`;
  }

  const sourceContent = {
    dismissal: ["Maple Grove Elementary", "Early dismissal September 11", "Families, September 11 is an early dismissal day. Pickup begins at 12:15 PM in the usual car line. Buses will run on the adjusted schedule.", "September 7, 2026"],
    newsletter: ["Room 12 · Ms. Ortiz", "The Friday folder", "Library day is September 9 instead of Thursday. Please return both library books in your child's backpack by Wednesday morning.", "September 4, 2026"],
    soccer: ["Coach Rivera", "September 12 game details", "Please arrive at Riverside Field by 8:40 AM on September 12. Players should wear the blue jersey and bring a labeled water bottle.", "September 6, 2026"],
    pictures: ["Maple Grove Elementary", "Picture retake details", "Picture retakes will be held September 17. No action is needed if you are happy with your child's original photographs.", "September 3, 2026"]
  };

  function modal(content, labelledBy = "modalTitle") {
    lastFocus = document.activeElement;
    const root = document.getElementById("modalRoot");
    root.innerHTML = `<div class="modal-backdrop" role="presentation"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="${labelledBy}">${content}</div></div>`;
    root.querySelector(".modal-close")?.addEventListener("click", closeModal);
    root.querySelector(".modal-backdrop").addEventListener("click", event => { if (event.target.classList.contains("modal-backdrop")) closeModal(); });
    root.querySelector("button, a, input")?.focus();
  }
  function closeModal() {
    document.getElementById("modalRoot").innerHTML = "";
    lastFocus?.focus?.();
  }
  function sourceModal(key) {
    const [sender, subject, body, sentDate] = sourceContent[key] || sourceContent.dismissal;
    modal(`<div class="modal-head"><div><p class="eyebrow">Sample source email</p><h2 id="modalTitle">${esc(subject)}</h2></div><button class="modal-close" aria-label="Close dialog">×</button></div><div class="modal-boundary">Fictional demonstration content. This is not from a connected inbox.</div><article class="source-email"><small>From: ${esc(sender)} · Fictional sent date: ${esc(sentDate)}</small><h3>${esc(subject)}</h3><p>${esc(body)}</p></article><button class="btn btn-secondary btn-small modal-close">Close original</button>`);
    document.querySelectorAll(".modal-close").forEach(node => node.addEventListener("click", closeModal));
  }
  function demoModal() {
    modal(`<div class="modal-head"><div><p class="eyebrow">Interactive product story</p><h2 id="modalTitle">Three emails. One useful morning.</h2></div><button class="modal-close" aria-label="Close dialog">×</button></div><div class="modal-boundary">Animated design demonstration with fictional content. No inbox is connected.</div><div class="paper-machine" aria-hidden="true"><div class="machine-inbox"></div><div class="machine-path"></div><div class="machine-bird">N</div><div class="machine-brief"></div></div><p>DailyNest reads the school and activity mail you connect, sorts details by child and date, and keeps the original source close by.</p><div class="button-row"><a class="btn btn-primary" href="#family" data-close>See my first briefing <span class="arrow">→</span></a><button class="btn btn-secondary modal-close">Keep looking</button></div>`);
    document.querySelectorAll(".modal-close").forEach(node => node.addEventListener("click", closeModal));
    document.querySelector("[data-close]")?.addEventListener("click", closeModal);
  }
  function gmailModal() {
    modal(`<div class="modal-head"><div><p class="eyebrow">Simulated boundary</p><h2 id="modalTitle">Google permission would happen next.</h2></div><button class="modal-close" aria-label="Close dialog">×</button></div><div class="modal-boundary">This is not Google UI. No sign-in, consent, account, or inbox connection happens in this prototype.</div><p>In production, Google would show its real consent page and the exact read-only permission requested. After approval, the parent would return to DailyNest.</p><div class="button-row"><button class="btn btn-primary" data-action="approve-demo">Simulate approval and return</button><button class="btn btn-secondary modal-close">Cancel</button></div>`);
    document.querySelectorAll(".modal-close").forEach(node => node.addEventListener("click", closeModal));
    document.querySelector("[data-action='approve-demo']")?.addEventListener("click", () => { closeModal(); go("building"); });
  }

  function bindGlobal() {
    const skipLink = document.querySelector(".skip-link");
    if (skipLink) skipLink.onclick = event => {
      event.preventDefault();
      document.getElementById("main").focus();
    };
    document.querySelectorAll("a[href='#how-it-works'], a[href='#pricing'], a[href='#faq']").forEach(node => node.addEventListener("click", event => {
      event.preventDefault();
      document.querySelector(node.getAttribute("href"))?.scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    document.querySelectorAll("[data-source]").forEach(node => node.addEventListener("click", () => sourceModal(node.dataset.source)));
    document.querySelector("[data-action='demo']")?.addEventListener("click", demoModal);
    document.querySelectorAll("[data-action='connect-gmail']").forEach(node => node.addEventListener("click", gmailModal));
    document.querySelector("[data-action='sample-preview']")?.addEventListener("click", () => go("preview"));
    document.querySelectorAll("[data-plan-from]").forEach(node => node.addEventListener("click", event => {
      event.preventDefault();
      state.previewReturnRoute = safePreviewReturn(node.dataset.planFrom);
      save();
      go("plan");
    }));
    document.querySelector("[data-action='retry-connect']")?.addEventListener("click", () => go("reconnect"));
    document.querySelector("[data-action='to-checkout']")?.addEventListener("click", () => go("checkout"));
    document.querySelector("[data-action='checkout-success']")?.addEventListener("click", () => go("welcome"));
  }

  function bindFamily() {
    const form = document.getElementById("childForm");
    const nameInput = document.getElementById("childName");
    const schoolInput = document.getElementById("school");
    const gradeInput = document.getElementById("grade");
    const notInSchool = document.getElementById("notInSchool");
    const rememberDraft = () => {
      state.draft = { name: nameInput.value, school: schoolInput?.value || "", grade: gradeInput?.value || "", notInSchool: notInSchool.checked };
      save();
    };
    const draftChanged = () => {
      if (state.editing === null) return childDraftState(state.draft) !== "empty";
      const original = state.children[state.editing];
      if (!original) return childDraftState(state.draft) !== "empty";
      return ["name", "school", "grade"].some(key => String(state.draft[key] || "").trim() !== String(original[key] || "").trim()) || state.draft.notInSchool !== original.notInSchool;
    };
    const showValidation = draft => {
      ["nameField", "schoolField", "gradeField"].forEach(id => document.getElementById(id)?.classList.remove("invalid"));
      if (!draft.name.trim()) document.getElementById("nameField")?.classList.add("invalid");
      if (!draft.notInSchool && !draft.school.trim()) document.getElementById("schoolField")?.classList.add("invalid");
      if (!draft.notInSchool && !draft.grade) document.getElementById("gradeField")?.classList.add("invalid");
      document.querySelector(".invalid input, .invalid select")?.focus();
    };
    const commitChild = () => {
      rememberDraft();
      if (childDraftState(state.draft) !== "valid") { showValidation(state.draft); return false; }
      const child = {
        name: state.draft.name.trim(),
        school: state.draft.notInSchool ? "" : state.draft.school.trim(),
        grade: state.draft.notInSchool ? "" : state.draft.grade,
        notInSchool: state.draft.notInSchool
      };
      if (state.editing !== null) state.children[state.editing] = child;
      else state.children.push(child);
      state.draft = { ...initialState.draft };
      state.editing = null;
      save();
      return true;
    };
    const editChild = index => {
      state.editing = index;
      state.draft = { ...state.children[index] };
      save();
      render();
      requestAnimationFrame(() => document.getElementById("childName")?.focus());
    };
    const removeChild = index => {
      state.children.splice(index, 1);
      state.editing = null;
      state.draft = { ...initialState.draft };
      save();
      render();
      toast("Child removed from this browser session.");
    };
    const resolvePendingDraft = action => {
      modal(`<div class="modal-head"><div><p class="eyebrow">Unsaved family details</p><h2 id="modalTitle">Save these changes first?</h2></div><button class="modal-close" aria-label="Close dialog">×</button></div><p>You have a child draft in progress. Save it before moving on, or discard those changes.</p><div class="button-row"><button class="btn btn-primary" data-pending="save">Save current child</button><button class="btn btn-secondary" data-pending="discard">Discard changes</button><button class="btn btn-link modal-close">Keep editing</button></div>`);
      document.querySelectorAll(".modal-close").forEach(node => node.addEventListener("click", closeModal));
      document.querySelector("[data-pending='save']")?.addEventListener("click", () => {
        closeModal();
        if (commitChild()) action();
      });
      document.querySelector("[data-pending='discard']")?.addEventListener("click", () => {
        closeModal();
        state.editing = null;
        state.draft = { ...initialState.draft };
        save();
        action();
      });
    };
    [nameInput, schoolInput, gradeInput].filter(Boolean).forEach(node => node.addEventListener("input", rememberDraft));
    notInSchool.addEventListener("change", () => { rememberDraft(); render(); requestAnimationFrame(() => document.getElementById("notInSchool")?.focus()); });
    document.getElementById("sameSchool")?.addEventListener("click", event => { schoolInput.value = event.currentTarget.dataset.school; rememberDraft(); schoolInput.focus(); });
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (commitChild()) { render(); toast("Family draft saved in this browser session."); }
    });
    document.querySelectorAll("[data-edit-child]").forEach(node => node.addEventListener("click", () => {
      const index = Number(node.dataset.editChild);
      rememberDraft();
      if (state.editing === index) { nameInput.focus(); return; }
      if (draftChanged()) resolvePendingDraft(() => editChild(index));
      else editChild(index);
    }));
    document.querySelectorAll("[data-remove-child]").forEach(node => node.addEventListener("click", () => {
      const index = Number(node.dataset.removeChild);
      rememberDraft();
      if (draftChanged()) resolvePendingDraft(() => removeChild(index));
      else removeChild(index);
    }));
    document.getElementById("cancelEdit")?.addEventListener("click", () => { state.editing = null; state.draft = { ...initialState.draft }; save(); render(); });
    document.getElementById("familyContinue").addEventListener("click", () => {
      rememberDraft();
      const status = childDraftState(state.draft);
      if (state.editing !== null || status !== "empty") {
        if (commitChild()) go("connect");
        return;
      }
      if (state.children.length) go("connect");
      else { showValidation(state.draft); toast("Add at least one child to continue."); }
    });
  }

  function bindPlan() {
    document.querySelectorAll("input[name='plan']").forEach(node => node.addEventListener("change", event => {
      state.plan = event.target.value; save(); render(); requestAnimationFrame(() => document.querySelector(`input[value='${state.plan}']`)?.focus());
    }));
  }
  function bindWelcome() {
    const form = document.getElementById("welcomeForm");
    const syncDraft = () => {
      if (!form) return;
      state.welcomeDraft = normalizeWelcomeDraft({
        deliveryTime: document.getElementById("deliveryTime").value,
        timezone: document.getElementById("timezone").value,
        partnerEmail: document.getElementById("partnerEmail").value,
        phone: document.getElementById("phone").value,
        textOptIn: document.getElementById("textOptIn").checked
      });
      save();
    };
    form?.querySelectorAll("input, select").forEach(node => {
      node.addEventListener("input", syncDraft);
      node.addEventListener("change", syncDraft);
    });
    form?.addEventListener("submit", event => {
      event.preventDefault();
      syncDraft();
      document.getElementById("phoneField")?.classList.remove("invalid");
      const result = saveWelcomePreferences(state.welcomeDraft);
      if (!result.ok) {
        document.getElementById("phoneField")?.classList.add("invalid");
        document.getElementById("phone")?.focus();
        return;
      }
      state.savedPreferences = result.value;
      state.welcomeDraft = normalizeWelcomeDraft(result.value);
      state.complete = true;
      save();
      render();
      toast("Preferences saved in this browser session. Nothing was sent.");
    });
    document.querySelector("[data-action='skip-settings']")?.addEventListener("click", () => {
      const saved = state.savedPreferences || saveWelcomePreferences(initialState.welcomeDraft).value;
      state.savedPreferences = saved;
      state.welcomeDraft = normalizeWelcomeDraft(saved);
      state.complete = true;
      save();
      render();
    });
    document.querySelector("[data-action='edit-preferences']")?.addEventListener("click", () => {
      state.complete = false;
      state.welcomeDraft = normalizeWelcomeDraft(state.savedPreferences || initialState.welcomeDraft);
      save();
      render();
      requestAnimationFrame(() => document.getElementById("deliveryTime")?.focus());
    });
  }
  function bindInstagram() {
    const form = document.getElementById("instagramForm");
    const input = document.getElementById("instagramEmail");
    input?.addEventListener("input", () => { state.instagramEmail = input.value; save(); });
    form?.addEventListener("submit", event => {
      event.preventDefault();
      if (!input.validity.valid) { document.getElementById("instagramEmailField").classList.add("invalid"); input.focus(); return; }
      state.instagramEmail = input.value.trim();
      state.instagramSubmitted = true;
      save();
      render();
      toast("No email was actually sent. The example link is ready to inspect.");
    });
    document.querySelector("[data-action='open-example-email']")?.addEventListener("click", () => go(nextAfterExampleEmail(state.children)));
    document.querySelector("[data-action='edit-instagram-email']")?.addEventListener("click", () => {
      state.instagramSubmitted = false;
      save();
      render();
      requestAnimationFrame(() => document.getElementById("instagramEmail")?.focus());
    });
  }

  function render(focusMain = false) {
    const current = route();
    const modalRoot = document.getElementById("modalRoot");
    if (modalRoot.firstChild) {
      modalRoot.innerHTML = "";
      lastFocus = null;
    }
    reviewBar(current);
    header(current);
    const views = {
      home,
      family,
      connect: () => connect("connect"),
      reconnect: () => connect("reconnect"),
      building: () => building("building"),
      slow: () => building("slow"),
      quiet: () => building("quiet"),
      failed: () => building("failed"),
      preview,
      plan,
      checkout,
      welcome,
      email: emailReturn,
      instagram
    };
    document.getElementById("main").innerHTML = views[current]();
    bindGlobal();
    if (current === "family") bindFamily();
    if (current === "plan") bindPlan();
    if (current === "welcome") bindWelcome();
    if (current === "instagram") bindInstagram();
    document.title = `${routeLabels[current]} · DailyNest design`;
    window.scrollTo({ top: 0, behavior: "instant" });
    if (focusMain) requestAnimationFrame(() => document.getElementById("main").focus({ preventScroll: true }));
  }

  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && document.querySelector(".modal-backdrop")) closeModal();
    if (event.key === "Tab") {
      const modalNode = document.querySelector(".modal");
      if (!modalNode) return;
      const focusable = [...modalNode.querySelectorAll("a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])")];
      if (!focusable.length) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  });
  window.addEventListener("hashchange", () => render(true));
  render(true);
})();
