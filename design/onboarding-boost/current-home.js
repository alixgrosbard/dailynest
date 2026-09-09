(() => {
  "use strict";
  const hamburger = document.getElementById("lp-hamburger");
  const menu = document.getElementById("lp-nav-menu");
  hamburger?.addEventListener("click", () => {
    const open = hamburger.classList.toggle("open");
    menu?.classList.toggle("open", open);
    hamburger.setAttribute("aria-expanded", String(open));
  });

  const wrap = document.querySelector(".current-hero-wrap");
  const animationToggle = document.querySelector(".current-animation-toggle");
  const animationReplay = document.querySelector(".current-animation-replay");
  animationToggle?.addEventListener("click", () => {
    const paused = wrap.classList.toggle("is-paused");
    animationToggle.setAttribute("aria-pressed", String(paused));
    animationToggle.textContent = paused ? "Play animation" : "Pause animation";
  });
  animationReplay?.addEventListener("click", () => {
    wrap?.classList.remove("is-paused");
    animationToggle?.setAttribute("aria-pressed", "false");
    if (animationToggle) animationToggle.textContent = "Pause animation";
    wrap?.classList.add("is-restarting");
    requestAnimationFrame(() => {
      requestAnimationFrame(() => wrap?.classList.remove("is-restarting"));
    });
  });

  const annual = document.getElementById("lp-toggle-annual");
  const monthly = document.getElementById("lp-toggle-monthly");
  const amount = document.getElementById("lp-price-amount");
  const cadence = document.getElementById("lp-price-cadence");
  const saving = document.getElementById("lp-price-save");
  function setCadence(value) {
    const isAnnual = value === "annual";
    annual?.classList.toggle("active", isAnnual);
    monthly?.classList.toggle("active", !isAnnual);
    annual?.setAttribute("aria-selected", String(isAnnual));
    monthly?.setAttribute("aria-selected", String(!isAnnual));
    if (amount) amount.textContent = isAnnual ? "$9.99" : "$14";
    if (cadence) cadence.textContent = isAnnual ? "$119 billed annually." : "Billed monthly. Cancel anytime.";
    if (saving) {
      saving.textContent = isAnnual ? "Save $49 a year vs monthly" : "";
      saving.style.display = isAnnual ? "" : "none";
    }
  }
  annual?.addEventListener("click", () => setCadence("annual"));
  monthly?.addEventListener("click", () => setCadence("monthly"));
})();
