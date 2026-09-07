(() => {
  "use strict";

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
  const initialState = {
    children: [],
    draft: { name: "", school: "", grade: "", notInSchool: false },
    editing: null,
    plan: "annual",
    deliveryTime: "7:00 AM",
    partnerEmail: "",
    phone: "",
    complete: false,
    instagramEmail: ""
  };

  const esc = (value) => String(value ?? "").replace(/[&<>'"]/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;"
  })[char]);
  const loadState = () => {
    try {
      const parsed = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || "null");
      return parsed && typeof parsed === "object"
        ? { ...initialState, ...parsed, draft: { ...initialState.draft, ...(parsed.draft || {}) } }
        : structuredClone(initialState);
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
    let step = 0;
    if (["family", "instagram"].includes(current)) step = 1;
    if (["connect", "building", "slow", "reconnect", "quiet", "failed"].includes(current)) step = 2;
    if (["preview", "email"].includes(current)) step = 3;
    if (["plan", "checkout", "welcome"].includes(current)) step = 4;
    document.getElementById("siteHeader").innerHTML = `
      <a class="brand-link" href="#home" aria-label="DailyNest home"><img src="/static/brand/logo-horizontal.svg" alt="DailyNest"></a>
      ${isFlow ? `
        <div class="flow-steps" aria-label="Signup progress">
          ${[[1,"Family"],[2,"Connect"],[3,"Preview"],[4,"Plan"]].map(([n,label], i) => `${i ? '<span class="flow-line"></span>' : ''}<span class="flow-step ${step === n ? "active" : ""}"><i>${n}</i><span>${label}</span></span>`).join("")}
        </div>` : `
        <nav class="main-nav" aria-label="Main navigation">
          <a href="#how-it-works">How it works</a><a href="#pricing">Pricing</a><a href="#faq">Questions</a>
          <a class="nav-cta" href="#family">See my briefing</a>
        </nav>`}
    `;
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
              <button class="btn btn-secondary" type="button" data-action="demo">See how it works</button>
            </div>
            <p class="micro-note">See your first briefing before you choose a plan.</p>
          </div>
          <div class="story-stage" aria-label="Sample school emails becoming one DailyNest briefing">
            <div class="postmark">Sorted<br>for tonight</div>
            <div class="inbox-stack">
              <article class="email-slip"><div class="email-head"><span><i class="sender-dot"></i>Maple Grove</span><span>3:42 PM</span></div><h2 class="email-subject">Early dismissal this Friday</h2><div class="email-copy">Pickup begins at 12:15. Buses run on the adjusted schedule.</div></article>
              <article class="email-slip"><div class="email-head"><span><i class="sender-dot"></i>Coach Rivera</span><span>5:06 PM</span></div><h2 class="email-subject">Saturday game details</h2><div class="email-copy">Blue jersey, water bottle, and arrival by 8:40.</div></article>
              <article class="email-slip"><div class="email-head"><span><i class="sender-dot"></i>Room 12</span><span>6:18 PM</span></div><h2 class="email-subject">The Friday folder</h2><div class="email-copy">Library day moved to Wednesday. Please return books.</div></article>
            </div>
            <div class="sort-line"></div>
            <div class="digest-phone" aria-hidden="true"><div class="phone-screen"><div class="phone-status"><span>7:00</span><span>•••</span></div><div class="phone-letter"><div class="mini-logo">Daily<span>Nest</span></div><div class="letter-date">Tuesday · family briefing</div><h3>Good morning, Maya.</h3><div class="today-card"><strong>Friday is an early dismissal</strong><span>Pickup begins at 12:15 PM.</span></div><div class="letter-item"><i class="kid-mark"></i><div><b>Bring library books Wednesday</b><small>Sage · Room 12</small></div></div><div class="letter-item"><i class="kid-mark coral"></i><div><b>Saturday: arrive by 8:40</b><small>Theo · Blue jersey</small></div></div></div></div></div>
          </div>
        </div>
      </section>
      <section class="benefit-strip"><div class="container benefit-grid">
        <div class="benefit"><span class="benefit-num">01</span><p><strong>Read once</strong>One calm briefing each day.</p></div>
        <div class="benefit"><span class="benefit-num">02</span><p><strong>Know what matters</strong>Dates, asks, and changes rise first.</p></div>
        <div class="benefit"><span class="benefit-num">03</span><p><strong>Keep the source</strong>Open the original email anytime.</p></div>
      </div></section>
      <section id="how-it-works" class="demo-section"><div class="container">
        <div class="split-heading"><div><p class="eyebrow">From inbox to morning</p><h2 class="section-title">The useful part,<br><em>already pulled out.</em></h2></div><p class="lede">DailyNest looks across the school and activity emails you choose to connect, then gives you one readable plan. This is sample content.</p></div>
        <div class="demo-desk">
          <div class="demo-inbox"><div class="desk-label"><span>Connected inbox</span><span class="sample-pill">Sample</span></div>
            <button class="mail-row active" data-source="dismissal"><i class="sender-dot"></i><span><strong>Early dismissal this Friday</strong><span>Maple Grove Elementary</span></span><time>3:42</time></button>
            <button class="mail-row" data-source="newsletter"><i class="sender-dot"></i><span><strong>The Friday folder</strong><span>Room 12 · Ms. Ortiz</span></span><time>6:18</time></button>
            <button class="mail-row" data-source="soccer"><i class="sender-dot"></i><span><strong>Saturday game details</strong><span>Coach Rivera</span></span><time>5:06</time></button>
          </div>
          <div class="demo-brief"><div class="desk-label"><span>Tuesday briefing</span><span>Good morning, Maya</span></div><h3>Two things to know.</h3><p>Plus one reminder for later this week.</p>
            <article class="brief-row"><span class="day-chip">Friday</span><div><h4>Early dismissal at 12:15 PM</h4><p>Pickup begins at the usual car line. Buses follow the adjusted schedule.</p></div><button class="source-link" data-source="dismissal">Original</button></article>
            <article class="brief-row"><span class="day-chip">Wed</span><div><h4>Return Sage's library books</h4><p>Library day moved from Thursday to Wednesday this week.</p></div><button class="source-link" data-source="newsletter">Original</button></article>
            <article class="brief-row"><span class="day-chip">Sat</span><div><h4>Soccer arrival at 8:40 AM</h4><p>Bring the blue jersey and a labeled water bottle.</p></div><button class="source-link" data-source="soccer">Original</button></article>
          </div>
        </div>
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
    const sameSchool = state.children.length && !state.draft.school && !state.draft.notInSchool
      ? `<div class="same-school"><span>Same school as ${esc(state.children[0].name)}?</span><button type="button" id="sameSchool">Use ${esc(state.children[0].school)}</button></div>` : "";
    return `
      <section class="flow-page"><div class="container flow-layout"><div>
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
              <div class="form-actions"><button class="btn btn-secondary btn-small" type="submit">${state.editing !== null ? "Save changes" : "Add child"}</button>${state.editing !== null ? '<button class="btn btn-link" id="cancelEdit" type="button">Cancel edit</button>' : ""}</div>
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
    return `<section class="flow-page"><div class="container flow-layout"><div><div class="flow-intro"><p class="eyebrow">${reconnect ? "Connection needs attention" : "Next, your school inbox"}</p><h1>${reconnect ? "Reconnect without<br><em>starting over.</em>" : "See the useful parts,<br><em>keep control.</em>"}</h1><p>${reconnect ? "Your family details are still here. Reconnect Gmail to keep building your briefing." : "Connect the Gmail account that receives your school and activity emails. DailyNest uses read-only access to build your first briefing."}</p></div><div class="content-card">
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
      quiet: ["Nothing clear to show yet", "The sample scan found no matching school or activity email. That can be a real result. Check the connection or continue with the full sample briefing."],
      failed: ["The connection did not finish", "No inbox was connected in this demonstration. Your family details are still saved, so you can try the boundary again."]
    }[mode];
    const isError = mode === "failed";
    return `<section class="flow-page"><div class="narrow"><div class="content-card building-stage"><p class="eyebrow">${isError ? "Connection interrupted" : mode === "quiet" ? "Quiet inbox state" : "A look before payment"}</p><div class="paper-machine" aria-hidden="true"><div class="machine-inbox"></div><div class="machine-path"></div><div class="machine-bird">N</div><div class="machine-brief"></div></div><div class="status-copy"><h2>${content[0]}</h2><p>${content[1]}</p></div>
      <div class="state-callout ${isError ? "" : mode === "slow" ? "blue" : "neutral"}">${isError ? "No account changes were made." : mode === "quiet" ? "This is an honest empty state, not a generated result for the family you entered." : "No item counts or finish time are estimated in this prototype."}</div>
      <div class="form-actions" style="justify-content:center">${isError ? '<button class="btn btn-primary" data-action="retry-connect">Try connection again</button><a class="btn btn-link" href="#family">Edit family</a>' : `<button class="btn btn-primary" data-action="complete-preview">Show completed preview <span class="arrow">→</span></button><button class="btn btn-secondary" data-action="keep-going">Keep going while it prepares</button>${mode === "quiet" ? '<a class="btn btn-link" href="#reconnect">Check connection</a>' : ''}`}</div>
    </div></div></section>`;
  }

  function preview() {
    return `<section class="preview-page"><div class="container"><div class="preview-label"><span><strong>Example briefing.</strong> Sample family below. This is not a result from the names you entered.</span><a href="#family">Edit my family</a></div><article class="briefing-sheet"><header class="briefing-mast"><img src="/static/brand/logo-horizontal.svg" alt="DailyNest"><span class="briefing-date">Tuesday, September 8<br>Sample family</span></header><div class="briefing-hello"><p class="eyebrow">Your family briefing</p><h1>Good morning,<br><em>Maya.</em></h1><p>One thing for tonight, plus the changes coming up this week.</p></div>
      <section class="brief-section"><div class="brief-section-head"><h2>One thing today</h2></div><article class="brief-card"><i class="brief-card-bar"></i><div><h3>Return Sage's library books tomorrow</h3><p>Library day moved to Wednesday this week. Put both books in Sage's backpack tonight.</p><div class="brief-meta"><span class="kid-pill">Sage</span><span>Maple Grove · Room 12</span><button class="source-link" data-source="newsletter">View original</button></div></div></article></section>
      <section class="brief-section"><div class="brief-section-head"><h2>Coming up</h2></div><article class="brief-card blue"><i class="brief-card-bar"></i><div><h3>Friday dismissal is at 12:15 PM</h3><p>Pickup begins at the normal car line. Buses run on the school's adjusted schedule.</p><div class="brief-meta"><span class="kid-pill blue">Household</span><span>Friday · 12:15 PM</span><button class="source-link" data-source="dismissal">View original</button></div></div></article><article class="brief-card"><i class="brief-card-bar"></i><div><h3>Theo's soccer team arrives at 8:40 AM Saturday</h3><p>Players should wear the blue jersey and bring a labeled water bottle.</p><div class="brief-meta"><span class="kid-pill">Theo</span><span>Saturday · Riverside Field</span><button class="source-link" data-source="soccer">View original</button></div></div></article></section>
      <section class="brief-section"><div class="brief-section-head"><h2>Good to know</h2></div><article class="brief-card neutral"><i class="brief-card-bar"></i><div><h3>Picture retakes are next Thursday</h3><p>No action needed if you are happy with the first set.</p><div class="brief-meta"><span class="kid-pill blue">Household</span><span>Next Thursday</span><button class="source-link" data-source="pictures">View original</button></div></div></article></section>
    </article><div class="preview-cta"><p><strong>Want this each morning?</strong>Choose your plan, then start your free trial.</p><a class="btn btn-coral" href="#plan">Keep my daily briefing coming <span class="arrow">→</span></a></div></div></section>`;
  }

  function plan() {
    const annual = state.plan === "annual";
    return `<section class="flow-page"><div class="container flow-layout"><div><div class="flow-intro"><p class="eyebrow">Keep it coming</p><h1>Your briefing,<br><em>every morning.</em></h1><p>You saw the complete example first. Now choose how you would pay after the 30-day free trial.</p></div><div class="content-card"><div class="plan-toggle" role="radiogroup" aria-label="Billing cadence"><label class="plan-option"><input type="radio" name="plan" value="annual" ${annual ? "checked" : ""}><span class="plan-box"><strong>Annual</strong><span class="plan-price">$119 <small>per year</small></span><span style="display:block;color:var(--dim);font-size:.8rem">About $9.92 per month</span><span class="save-tag">Back-to-school offer · through Sep 15</span></span></label><label class="plan-option"><input type="radio" name="plan" value="monthly" ${!annual ? "checked" : ""}><span class="plan-box"><strong>Monthly</strong><span class="plan-price">$14 <small>per month</small></span><span style="display:block;color:var(--dim);font-size:.8rem">Billed monthly after trial</span></span></label></div>
      <div class="terms-box" id="trialTerms"><strong>30 days free. Card required.</strong> ${annual ? "$119 per year" : "$14 per month"} after trial unless cancelled.</div>
      <div class="form-actions"><button class="btn btn-primary" data-action="to-checkout">Continue to secure checkout <span class="arrow">→</span></button><a class="btn btn-link" href="#preview">Return to preview</a></div></div></div><aside class="flow-aside"><div class="aside-card"><h3>What happens next</h3><p>Continue to secure Stripe checkout. DailyNest does not store your card details.</p></div><div class="aside-card"><h3>Offer detail</h3><p>The annual offer runs through September 15. Cancel during the trial and you will not be charged.</p></div></aside></div></section>`;
  }

  function checkout() {
    const price = state.plan === "annual" ? "$119 per year" : "$14 per month";
    return `<section class="flow-page"><div class="narrow"><div class="content-card welcome-card"><div class="success-seal" style="border-color:var(--blue);color:var(--blue)">S</div><p class="eyebrow">Secure checkout boundary</p><h1 style="margin:.2rem 0;font:400 3rem/1 var(--serif);color:var(--ink)">Stripe checkout<br><em>would open here.</em></h1><p class="lede" style="margin:1rem auto">No card details are collected in this design. Production would show 30 days free, then ${price} unless cancelled.</p><div class="state-callout neutral">This is a navigation demonstration. It is not a Stripe screen, payment form, trial, or purchase.</div><div class="form-actions" style="justify-content:center"><button class="btn btn-primary" data-action="checkout-success">Show successful checkout <span class="arrow">→</span></button><a class="btn btn-secondary" href="#preview">Return to preview</a><a class="btn btn-link" href="#plan">Change plan</a></div></div></div></section>`;
  }

  function welcome() {
    const completed = state.complete;
    return `<section class="flow-page"><div class="narrow"><div class="flow-intro" style="text-align:center"><div class="success-seal">✓</div><p class="eyebrow">${completed ? "Setup saved in this demo" : "Trial confirmation example"}</p><h1>${completed ? "You're ready for<br><em>tomorrow morning.</em>" : "You're in.<br><em>Make it yours.</em>"}</h1><p>${completed ? "No real schedule, invitation, or text message was created." : "In production, payment confirmation would happen before these optional settings."}</p></div><div class="content-card welcome-card">
      ${completed ? `<div class="completion"><h3>Daily briefing set for ${esc(state.deliveryTime)} local time</h3><p>Partner invitation and text settings remain demonstrations only.</p></div><div class="form-actions" style="justify-content:center"><a class="btn btn-primary" href="#home">Return to homepage</a><a class="btn btn-link" href="#preview">View example briefing</a></div>` : `<form id="welcomeForm"><div class="schedule-grid"><div class="field"><label for="deliveryTime">Morning delivery</label><select id="deliveryTime"><option>6:00 AM</option><option>6:30 AM</option><option ${state.deliveryTime === "7:00 AM" ? "selected" : ""}>7:00 AM</option><option>7:30 AM</option><option>8:00 AM</option></select></div><div class="field"><label for="timezone">Time zone</label><input id="timezone" value="Local time" readonly></div></div>
        <div class="optional-section"><h3>Invite a partner <span class="no-send">No send</span></h3><p>Optional. Production would send only after a clear confirmation.</p><div class="field"><label for="partnerEmail">Partner email</label><input id="partnerEmail" type="email" value="${esc(state.partnerEmail)}" placeholder="partner@example.com"></div><label class="check-row"><input type="checkbox" id="partnerConfirm"><span>I understand this prototype will not send an invitation.</span></label></div>
        <div class="optional-section"><h3>Text reminders <span class="no-send">No send</span></h3><p>Optional. Live texting would require separate consent and clear message terms.</p><div class="field"><label for="phone">Mobile number</label><input id="phone" type="tel" value="${esc(state.phone)}" placeholder="(555) 555-5555"></div><label class="check-row"><input type="checkbox" id="textOptIn"><span>Show text reminders as selected in this design.</span></label></div>
        <div class="form-actions" style="justify-content:center"><button class="btn btn-primary" type="submit">Finish setup example</button><button class="btn btn-link" type="button" data-action="skip-settings">Skip optional settings</button></div></form>`}
    </div></div></section>`;
  }

  function emailReturn() {
    return `<section class="flow-page"><div class="narrow"><div class="return-card content-card welcome-card"><div class="email-envelope">DailyNest</div><p class="eyebrow">Secure-link concept</p><h1 style="margin:.2rem 0;font:400 3rem/1 var(--serif);color:var(--ink)">Your preview is<br><em>ready to return to.</em></h1><p class="lede" style="margin:1rem auto">A real email link would restore an authenticated preview. This demonstration stores only local browser state and sends no email.</p>${familySummary()}<div class="form-actions" style="justify-content:center"><a class="btn btn-primary" href="#preview">Open example briefing <span class="arrow">→</span></a><a class="btn btn-secondary" href="#plan">Continue to plan</a></div></div></div></section>`;
  }

  function instagram() {
    return `<section class="flow-page"><div class="container flow-layout"><div><div class="flow-intro"><p class="eyebrow">From Instagram</p><h1>Send the idea<br><em>to your inbox.</em></h1><p>Enter an email to demonstrate the handoff. Nothing is sent, and the next step keeps any family details already entered.</p></div><div class="form-card"><form id="instagramForm"><div class="field" id="instagramEmailField"><label for="instagramEmail">Email address</label><input id="instagramEmail" type="email" value="${esc(state.instagramEmail)}" placeholder="you@example.com" required><p class="field-error">Add a valid email address.</p></div><label class="check-row"><input type="checkbox" id="instagramConsent" required><span>I understand this is a no-send design demonstration.</span></label><div class="form-actions"><button class="btn btn-primary" type="submit">Show email-link handoff <span class="arrow">→</span></button><a class="btn btn-link" href="#family">Go straight to family details</a></div></form></div></div><aside class="flow-aside"><div class="aside-card"><h3>Concept only</h3><p>The live path would need clear consent, delivery evidence, expiry, and secure continuity. None of those systems run here.</p></div><div class="aside-card"><h3>Your draft stays put</h3><p>Children, plan cadence, and delivery time remain in session storage while you inspect this path.</p></div></aside></div></section>`;
  }

  const sourceContent = {
    dismissal: ["Maple Grove Elementary", "Early dismissal this Friday", "Families, this Friday is an early dismissal day. Pickup begins at 12:15 PM in the usual car line. Buses will run on the adjusted schedule."],
    newsletter: ["Room 12 · Ms. Ortiz", "The Friday folder", "Library day is Wednesday next week instead of Thursday. Please return both library books in your child's backpack by Wednesday morning."],
    soccer: ["Coach Rivera", "Saturday game details", "Please arrive at Riverside Field by 8:40 AM. Players should wear the blue jersey and bring a labeled water bottle."],
    pictures: ["Maple Grove Elementary", "Picture retake details", "Picture retakes will be held next Thursday. No action is needed if you are happy with your child's original photographs."]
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
    const [sender, subject, body] = sourceContent[key] || sourceContent.dismissal;
    modal(`<div class="modal-head"><div><p class="eyebrow">Sample source email</p><h2 id="modalTitle">${esc(subject)}</h2></div><button class="modal-close" aria-label="Close dialog">×</button></div><div class="modal-boundary">Fictional demonstration content. This is not from a connected inbox.</div><article class="source-email"><small>From: ${esc(sender)} · Sample message</small><h3>${esc(subject)}</h3><p>${esc(body)}</p></article><button class="btn btn-secondary btn-small modal-close">Close original</button>`);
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
    document.querySelector("[data-action='complete-preview']")?.addEventListener("click", () => go("preview"));
    document.querySelector("[data-action='keep-going']")?.addEventListener("click", () => go("plan"));
    document.querySelector("[data-action='retry-connect']")?.addEventListener("click", () => go("reconnect"));
    document.querySelector("[data-action='to-checkout']")?.addEventListener("click", () => go("checkout"));
    document.querySelector("[data-action='checkout-success']")?.addEventListener("click", () => go("welcome"));
    document.querySelector("[data-action='skip-settings']")?.addEventListener("click", () => { state.complete = true; save(); render(); });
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
    [nameInput, schoolInput, gradeInput].filter(Boolean).forEach(node => node.addEventListener("input", rememberDraft));
    notInSchool.addEventListener("change", () => { rememberDraft(); render(); requestAnimationFrame(() => document.getElementById("notInSchool")?.focus()); });
    document.getElementById("sameSchool")?.addEventListener("click", () => { schoolInput.value = state.children[0].school; rememberDraft(); schoolInput.focus(); });
    form.addEventListener("submit", event => {
      event.preventDefault();
      const name = nameInput.value.trim();
      const school = schoolInput?.value.trim() || "";
      const grade = gradeInput?.value || "";
      ["nameField", "schoolField", "gradeField"].forEach(id => document.getElementById(id)?.classList.remove("invalid"));
      let invalid = false;
      if (!name) { document.getElementById("nameField").classList.add("invalid"); invalid = true; }
      if (!notInSchool.checked && !school) { document.getElementById("schoolField").classList.add("invalid"); invalid = true; }
      if (!notInSchool.checked && !grade) { document.getElementById("gradeField").classList.add("invalid"); invalid = true; }
      if (invalid) { document.querySelector(".invalid input, .invalid select")?.focus(); return; }
      const child = { name, school, grade, notInSchool: notInSchool.checked };
      if (state.editing !== null) state.children[state.editing] = child;
      else state.children.push(child);
      state.draft = { ...initialState.draft };
      state.editing = null;
      save();
      render();
      toast("Family draft saved in this browser session.");
    });
    document.querySelectorAll("[data-edit-child]").forEach(node => node.addEventListener("click", () => {
      const index = Number(node.dataset.editChild);
      state.editing = index;
      state.draft = { ...state.children[index] };
      save(); render(); requestAnimationFrame(() => document.getElementById("childName")?.focus());
    }));
    document.querySelectorAll("[data-remove-child]").forEach(node => node.addEventListener("click", () => {
      state.children.splice(Number(node.dataset.removeChild), 1);
      state.editing = null;
      state.draft = { ...initialState.draft };
      save(); render(); toast("Child removed from this browser session.");
    }));
    document.getElementById("cancelEdit")?.addEventListener("click", () => { state.editing = null; state.draft = { ...initialState.draft }; save(); render(); });
    document.getElementById("familyContinue").addEventListener("click", () => {
      if (state.children.length) go("connect");
      else { document.getElementById("nameField").classList.add("invalid"); nameInput.focus(); toast("Add at least one child to continue."); }
    });
  }

  function bindPlan() {
    document.querySelectorAll("input[name='plan']").forEach(node => node.addEventListener("change", event => {
      state.plan = event.target.value; save(); render(); requestAnimationFrame(() => document.querySelector(`input[value='${state.plan}']`)?.focus());
    }));
  }
  function bindWelcome() {
    document.getElementById("welcomeForm")?.addEventListener("submit", event => {
      event.preventDefault();
      state.deliveryTime = document.getElementById("deliveryTime").value;
      state.partnerEmail = document.getElementById("partnerEmail").value;
      state.phone = document.getElementById("phone").value;
      state.complete = true; save(); render(); toast("Setup choices saved in this browser session. Nothing was sent.");
    });
  }
  function bindInstagram() {
    document.getElementById("instagramForm")?.addEventListener("submit", event => {
      event.preventDefault();
      const input = document.getElementById("instagramEmail");
      const consent = document.getElementById("instagramConsent");
      if (!input.validity.valid) { document.getElementById("instagramEmailField").classList.add("invalid"); input.focus(); return; }
      if (!consent.checked) { toast("Confirm the no-send demonstration to continue."); consent.focus(); return; }
      state.instagramEmail = input.value.trim(); save(); go("family"); toast("No email sent. Continue with the saved family flow.");
    });
  }

  function render() {
    const current = route();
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
    requestAnimationFrame(() => document.getElementById("main").focus({ preventScroll: true }));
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
  window.addEventListener("hashchange", render);
  render();
})();
