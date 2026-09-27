(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DailyNestLogic = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const EMPTY_WELCOME = Object.freeze({ deliveryTime: "7:00 AM", timezone: "America/New_York", partnerEmail: "", phone: "", textOptIn: false });
  const clean = value => typeof value === "string" ? value.trim() : "";

  function childDraftState(draft) {
    const value = draft && typeof draft === "object" ? draft : {};
    const name = clean(value.name);
    const school = clean(value.school);
    const grade = clean(value.grade);
    const notInSchool = value.notInSchool === true;
    if (!name && !school && !grade && !notInSchool) return "empty";
    if (!name) return "partial";
    if (notInSchool) return "valid";
    return school && grade ? "valid" : "partial";
  }

  function sameSchoolSuggestion(children) {
    if (!Array.isArray(children)) return null;
    const child = children.find(item => item && item.notInSchool !== true && clean(item.school));
    return child ? { name: clean(child.name), school: clean(child.school) } : null;
  }

  function normalizeWelcomeDraft(raw) {
    const value = raw && typeof raw === "object" ? raw : {};
    return {
      deliveryTime: clean(value.deliveryTime) || EMPTY_WELCOME.deliveryTime,
      timezone: clean(value.timezone) || EMPTY_WELCOME.timezone,
      partnerEmail: typeof value.partnerEmail === "string" ? value.partnerEmail : "",
      phone: typeof value.phone === "string" ? value.phone : "",
      textOptIn: value.textOptIn === true
    };
  }

  function saveWelcomePreferences(raw) {
    const draft = normalizeWelcomeDraft(raw);
    if (draft.textOptIn && !clean(draft.phone)) return { ok: false, error: "phone_required" };
    if (draft.textOptIn) {
      const digits = draft.phone.replace(/\D/g, "");
      if (!(digits.length === 10 || (digits.length === 11 && digits.startsWith("1")))) return { ok: false, error: "phone_invalid" };
    }
    return {
      ok: true,
      value: {
        deliveryTime: draft.deliveryTime,
        timezone: draft.timezone,
        partnerEmail: clean(draft.partnerEmail),
        phone: draft.textOptIn ? clean(draft.phone) : "",
        textOptIn: draft.textOptIn
      }
    };
  }

  function nextAfterExampleEmail(children) {
    return Array.isArray(children) && children.some(child => childDraftState(child) === "valid") ? "connect" : "family";
  }

  function safePreviewReturn(value) {
    return ["building", "slow", "quiet", "failed", "preview"].includes(value) ? value : "preview";
  }

  return {
    childDraftState,
    sameSchoolSuggestion,
    saveWelcomePreferences,
    normalizeWelcomeDraft,
    nextAfterExampleEmail,
    safePreviewReturn
  };
});
