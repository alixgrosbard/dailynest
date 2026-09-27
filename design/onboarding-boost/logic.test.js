"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  childDraftState,
  sameSchoolSuggestion,
  saveWelcomePreferences,
  normalizeWelcomeDraft,
  nextAfterExampleEmail,
  safePreviewReturn
} = require("./logic.js");

test("child draft state distinguishes empty, partial, and valid enrolled children", () => {
  assert.equal(childDraftState({ name: "", school: "", grade: "", notInSchool: false }), "empty");
  assert.equal(childDraftState({ name: "Sage", school: "", grade: "", notInSchool: false }), "partial");
  assert.equal(childDraftState({ name: " Sage ", school: " Maple Grove ", grade: "3rd grade", notInSchool: false }), "valid");
});

test("not-in-school child requires a name but no school or grade", () => {
  assert.equal(childDraftState({ name: "", school: "", grade: "", notInSchool: true }), "partial");
  assert.equal(childDraftState({ name: "Theo", school: "", grade: "", notInSchool: true }), "valid");
});

test("same school suggestion skips blank and not-in-school records", () => {
  const children = [
    { name: "Theo", school: "", grade: "", notInSchool: true },
    { name: "Sage", school: "  ", grade: "3rd grade", notInSchool: false },
    { name: "Rose", school: "Maple Grove", grade: "1st grade", notInSchool: false }
  ];
  assert.deepEqual(sameSchoolSuggestion(children), { name: "Rose", school: "Maple Grove" });
  assert.equal(sameSchoolSuggestion(children.slice(0, 2)), null);
});

test("text opt-in requires a phone and unchecked text does not enable a typed number", () => {
  assert.deepEqual(saveWelcomePreferences({ deliveryTime: "7:30 PM", timezone: "America/Chicago", partnerEmail: "", phone: "", textOptIn: true }), { ok: false, error: "phone_required" });
  assert.deepEqual(saveWelcomePreferences({ deliveryTime: "7:30 PM", timezone: "America/Chicago", partnerEmail: "", phone: "call me", textOptIn: true }), { ok: false, error: "phone_invalid" });
  assert.deepEqual(saveWelcomePreferences({ deliveryTime: "7:30 PM", timezone: "America/Chicago", partnerEmail: " partner@example.com ", phone: " (555) 111-2222 ", textOptIn: false }), {
    ok: true,
    value: { deliveryTime: "7:30 PM", timezone: "America/Chicago", partnerEmail: "partner@example.com", phone: "", textOptIn: false }
  });
});

test("welcome draft normalizes persisted values without dropping the selected time", () => {
  assert.deepEqual(normalizeWelcomeDraft({ deliveryTime: "7:30 PM", timezone: "America/Los_Angeles", partnerEmail: "a@example.com", phone: "555", textOptIn: true }), {
    deliveryTime: "7:30 PM", timezone: "America/Los_Angeles", partnerEmail: "a@example.com", phone: "555", textOptIn: true
  });
  assert.deepEqual(normalizeWelcomeDraft(null), { deliveryTime: "7:00 AM", timezone: "America/New_York", partnerEmail: "", phone: "", textOptIn: false });
});

test("example email resumes at connect only when a valid family is saved", () => {
  assert.equal(nextAfterExampleEmail([{ name: "Sage", school: "Maple", grade: "3rd", notInSchool: false }]), "connect");
  assert.equal(nextAfterExampleEmail([]), "family");
  assert.equal(nextAfterExampleEmail([{ name: "", school: "Maple", grade: "3rd", notInSchool: false }]), "family");
});

test("preview return accepts only real prior preview states", () => {
  for (const value of ["building", "slow", "quiet", "failed", "preview"]) assert.equal(safePreviewReturn(value), value);
  assert.equal(safePreviewReturn("plan"), "preview");
  assert.equal(safePreviewReturn("made-up"), "preview");
});
