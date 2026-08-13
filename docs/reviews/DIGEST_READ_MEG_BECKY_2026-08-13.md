# Digest read — Meg & Becky — 2026-08-13

Session 2. Read-only. Graded as a parent, from the HTML that landed.

The challenge file `docs/reviews/CRM_AND_DIGEST_CHALLENGE_2026-08-13.md` is not in this repo (and not in Notion under that name). Rubric is the four questions in the brief.

## How this was graded

Opened the last 7 delivered DailyNest digests for each mom in Resend (`get-email`). A message id is not enough. The HTML is what she saw. The plain-text part is a flattened dump (overflow to-dos, coming-up extras). It is not the email.

Did not use `sim_september`. Did not re-render.

Postgres was used only to name Hidden-footer titles. The footer in the email is a count plus “Take a look →”. It does not list the titles. Scanner-deleted mail cannot be proven from the email. If it is not on the page and not in Hidden, Q4 is **can’t tell**.

Kids, as the brief states them (not the DB’s rolled-forward grades):

- Meg: Louie (K, Ethical Culture / Ramapo), Charlie (3rd, Ethical Culture / Takajo), Eddie (6th, Fieldston Middle / Takajo). Same `ecfs.org`.
- Becky: Oliver (NMS), Millie (SMNS / Temple Sholom pre-k), Vivi (infant).

Per row, only:

1. Kids’ actual life, or adjacent unenrolled life?
2. Pill matches the title/body, unlabeled, or a sibling guessed from the school domain?
3. Section header, row date, and sentence agree?
4. If something is missing: Hidden footer, or gone?

Legend: **kids** / **adjacent** / **adult**. **match** / **unlabeled** / **wrong**. **agree** / **fight** / **no date**. **shown** / **overflow** / **Hidden** / **can’t tell**.

---

## Known failure shapes

| Shape | Verdict |
|---|---|
| Meg: ECFS summer packet in the body | **Present.** “Complete Summer at ECFS feedback survey” is in the to-do overflow every day this week, pill **Eddie**. Not Hidden. |
| Meg: Eddie on a Charlie/Louie headline | **Present, all 7 days.** Visible to-do: pill **Eddie**, title “Register Charlie and/or Louie for ECFS fall after school programs through Sawyer.” Sibling guessed from the school domain. |
| Meg: Charlie with no solo rows | **Mostly present.** Charlie’s only solo row most days is “Saltaire Day Camp: Field Trip: Adventureland (Age 10+)”. Age 10+ is a stretch for a 3rd grader. No Ethical Culture lower-school solo life. He otherwise only appears as Charlie+Eddie on Takajo. |
| Meg: inferred adult socials on Eddie | **Present.** Raebo’s rooftop 6pm, Park Side Restaurant, Susan Skerritt mayoral meet. Washington Post “First game” is Family, still not kid life. |
| Becky: “Tomorrow Oliver” under Today | **Not this week.** Oliver’s Sound Beach Pediatrics appointment sits under Tomorrow (Aug 12) / Later (earlier days). Closest miss: tennis-camp “choose program” dumped on **Oliver** under Today Aug 10. |
| Becky: same Millie playdate on two days | **Present in overflow, not in the visible Later list.** Visible Later shows one “SMNS 2s Playground Playdate · 9:15 am” Thu Aug 20. The dump also has “Playground Play Date, 2's” Wed Aug 19 and “2's Playground Playdate (Millie/Camilla)” Thu Aug 20. |
| Becky: stale “RSVP by June” copy | **Mutated, same class.** Not those words. Unlabeled “Select ATP Camp session(s): Session 1 **(6/24-6/28)** …” sits under **Today Wednesday Aug 12**. Tennis-camp choose/apply/pay rows sit on Aug 10 as if they were due that Monday. |
| Becky: unlabeled fencing camp | **Present, all 7 days.** “Elite Chess & Sabre Fencing Summer Camp - Last Day” has **no kid pill**. |
| Becky: truncated Gmail subject | **Present as truncated titles.** Subjects already say `+ N more`. Many row titles end `...`. Meg fold line “Juneteenth at 4…”. Becky Aug 12 Today starts with a truncated Morgan Stanley webinar title. |

---

## How the email actually looks

Meg’s body is cream `#FDF8F3` (right). Becky’s body is `#FFFFFF` (cool white — brand says never that).

To-do lists fold. Meg: “Show 5–8 more →”. Becky: “Show 1–6 more →”. Overflow is in the email if she taps; it is not on the first screen.

Becky has a **General School** block every day this week. Not `dn-row`s. Two lines she can see:

- Annual Shabbat Bogrim at Camp (Alumni Kerem '16 and older) · Fri Aug 14
- Musical Shabbat Service with Cantor Sheldon, Wine & Cheese Reception · Fri Aug 14 · 5:45pm (Millie)

Josh (`joshvlasto@gmail.com`) got the same Meg household digest. Not graded twice.

---

# Meg Vlasto — 7 emails

Standing rows (same story every day they appear):

| Row | Q1 | Q2 | Q3 | Q4 |
|---|---|---|---|---|
| Register Charlie and/or Louie for ECFS fall after school… | kids (lower school) | **wrong — Eddie** | no date | shown, all 7 |
| Complete Summer at ECFS feedback survey | adjacent (summer already happening / over) | **wrong — Eddie** | no date | **overflow**, not Hidden |
| NORY Explorers / Inventors / Masters week themes (Boston & NYC) | **adjacent** — none of these kids go to NORY. Louie is Ramapo. Charlie/Eddie are Takajo. | Family or unlabeled | dates often agree with the catalog week | shown, all 7 |
| Raebo’s Rooftop Bar & Grille Summerfest 2.0 · 6 pm | **adult** | **wrong — Eddie** | Later Sat Aug 15 agrees | shown Aug 6, 8–12 |
| Event at Park Side Restaurant · 12 pm | **adult** | **wrong — Eddie** | Aug 8 agrees | shown Aug 6–8 |
| Meet Susan Skerritt Mayoral Candidate | **adult** | **wrong — Eddie** | Aug 8 agrees | event shown Aug 6–8; RSVP to-do shown Aug 6–9, then **Hidden** `expired_moment` Aug 10. Event was not Hidden. |
| The Washington Post: First game | **adult** | Family | Aug 8 agrees | shown Aug 7–8 |
| Saltaire Day Camp: Field Trip: Adventureland (Age 10+) | adjacent (age 10+ vs 3rd grade) | Charlie (his only solo) | Later Tue Aug 18 agrees | shown |
| SWFS Hatikvah Choir / Madrichim teen travel | adjacent synagogue catalog | Family | no date | shown from Aug 10 |
| Empire Baseball uniform deadline / register for camp | kids-ish for Charlie/Eddie; Louie (K, Ramapo) is a stretch | Charlie+2 | Aug 7 agrees | shown Aug 6–7 |
| Arianna’s / Milly’s Bat Mitzvah RSVP | kids (6th-grade social) | Eddie, match | no date | shown |
| Magnus Health physical / Vital Health / OTC meds for Edward | kids | Eddie, match | Aug 19 agrees when dated | shown |
| Call David Levy (Takajo group leader) about Eddie’s behavior | kids | Eddie, match | no date | shown Aug 8–9, then overflow |
| Chelsea Piers Swim fall classes | adjacent / maybe Louie | Louie | no date | shown Aug 6–9 |
| Register for Ramapo 2027 / Flex Schedule / Ramapo surveys | kids | Louie, match | no date | shown |
| Camp Takajo parent survey / departure / reunion | kids | Charlie+Eddie, match | see per-day fights | shown |

Charlie almost never has a lower-school row of his own.

---

## Meg 1 — Wed Aug 6

Resend `1aac1ae8-b857-4551-83b7-8f3a5b2eeb02`. Subject: **Louie has Theme Day today**. Opened. Cream. No Hidden footer.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Camouflage outfit (head to toe) | kids | Louie, match | agree |
| Today | Ramapo Theme Day (camo, Week 6) | kids | Louie, match | agree |
| Today | NORY Explorers NYC: Woodworking NORY-lympics | adjacent | Family | agree with catalog, not their camp |
| Today | NORY Explorers Boston: Ecosystem Explorers | adjacent | Family | same |
| Today | NORY Masters NYC: Social Entrepreneurship | adjacent | Family | same |
| Today | Week Start, Explorers / Inventors / Masters | adjacent | Family | no date on this row; header says Today |
| Tomorrow | Submit Magnus Health medical forms for Charlie and Louie | kids | Family (names in title, ok) | agree Aug 7 |
| Tomorrow | NY Empire Fall Club League Baseball, Season Uniform Deadline | kids-ish; Louie stretch | Charlie+2 | **fight** — sub says store closes Friday Aug 7; tomorrow is Thu Aug 6→7 so the deadline day is Tomorrow, ok enough |
| Later | Event at Park Side Restaurant · 12 pm | adult | **Eddie, wrong** | Sat Aug 8 agree |
| Later | Meet Susan Skerritt Mayoral Candidate · 5 pm | adult | **Eddie, wrong** | Sat Aug 8 agree |
| Later | NORY Camp Week: Product Design Studio, NORY Shark Tank (Ages 5-12) | adjacent | **unlabeled** | Mon Aug 10 agree |
| Later | Inventors Week End: Woodworking NORY-lympics | adjacent | Family | Mon Aug 10 agree |
| Later | Tutoring Sessions End (last day) | kids | Charlie+Eddie, match | Tue Aug 11 agree |
| Later | Camp End Date | kids-ish, which camp? | **unlabeled** | Thu Aug 13; sentence missing |
| Later | Rookie Day (Camp Takajo & Tripp Lake Camp) | adjacent (Tripp Lake is not theirs; Takajo visiting-day copy is stale) | Family | Thu Aug 13; sub is Visiting Day language |
| Later | Ramapo Week 7: Tie-Dye Day | kids | Louie, match | Thu Aug 13 agree |
| Later | NORY week-start / Inventors Boston | adjacent | Family | Thu Aug 13 |
| Later | Camp Takajo 80th Anniversary Reunion & Father/Son Weekend | kids | Charlie+Eddie, match | Fri Aug 14 agree |
| Later | Raebo’s Rooftop Summerfest · 6 pm | adult | **Eddie, wrong** | Sat Aug 15 agree |
| Later | Explorers Week End | adjacent | Family | Mon Aug 17 |
| Later | Saltaire Adventureland (Age 10+) | adjacent | Charlie | Tue Aug 18 |
| Later | Magnus physical for Edward | kids | Eddie, match | Wed Aug 19 |
| Later | NORY Explorers Boston: Robotic Artists | adjacent | Family | Thu Aug 20 |
| On your list | Register for NY Empire Baseball summer day camp or Nike Advanced Camp | adjacent catalog | Charlie+2 | no date |
| On your list | Register Charlie and/or Louie for ECFS fall after school… | kids | **Eddie, wrong** | no date |
| On your list | Register for Chelsea Piers Swim fall classes | adjacent | Louie | no date |
| On your list | RSVP to meet Susan Skerritt | adult | **Eddie, wrong** | no date |
| On your list | RSVP to Milly’s Bat Mitzvah | kids | Eddie, match | no date |
| On your list | Complete overdue Vital Health Record in Magnus | kids | Eddie, match | no date |

Overflow also has ECFS summer survey (Eddie). Q4: not Hidden. No footer this day.

---

## Meg 2 — Thu Aug 7

Resend `e61e5e7c-d32b-4055-975c-b474967affee`. Subject: **Today: New York Empire Fall Club League Baseball + 19 more**. No Hidden footer.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Submit Magnus Health medical forms for Charlie and Louie | kids | Family | agree |
| Today | NY Empire uniform deadline | kids-ish | Charlie+2 | agree (Fri 10pm) |
| Tomorrow | The Washington Post: First game | adult | Family | agree Aug 8 |
| Tomorrow | Event at Park Side Restaurant · 12 pm | adult | **Eddie, wrong** | agree |
| Tomorrow | Meet Susan Skerritt · 5 pm | adult | **Eddie, wrong** | **no date on the row**; header says Tomorrow |
| Later | NORY Shark Tank (Ages 5-12) | adjacent | **unlabeled** | Mon Aug 10 |
| Later | Inventors Week End | adjacent | Family | Mon Aug 10 |
| Later | Tutoring Sessions End | kids | Charlie+Eddie | Tue Aug 11 |
| Later | Rookie Day (Takajo & Tripp Lake) | adjacent | Family | **fight** — dated Thu Aug 13; extras mix Visiting Day, Camp Ends, Bulletin #8 for Eddie and Charlie |
| Later | Camp End Date | kids-ish | **unlabeled** | Thu Aug 13 |
| Later | Ramapo Tie-Dye Day | kids | Louie, match | Thu Aug 13 |
| Later | NORY week-start / Inventors Boston | adjacent | Family | Thu Aug 13 |
| Later | Takajo reunion | kids | Charlie+Eddie | Fri Aug 14 |
| On your list | same 6 as Aug 6 | same | **Eddie still on Charlie/Louie Sawyer** | no date |

---

## Meg 3 — Fri Aug 8

Resend `0fde366e-0d00-4fa6-b986-573277bb5e1d`. Subject: **Today: The Washington Post: First game + 20 more**. No Hidden footer.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | The Washington Post: First game | adult | Family | agree |
| Today | Event at Park Side Restaurant · 12 pm | adult | **Eddie, wrong** | agree |
| Today | Meet Susan Skerritt · 5 pm | adult | **Eddie, wrong** | **no date on the row** |
| Later | NORY Shark Tank | adjacent | **unlabeled** | Mon Aug 10 |
| Later | Inventors Week End | adjacent | Family | Mon Aug 10 |
| Later | Tutoring Sessions End | kids | Charlie+Eddie | Tue Aug 11 |
| Later | Camp End Date | kids-ish | **unlabeled** | Thu Aug 13 |
| Later | Rookie Day | adjacent | Family | **fight** — Visiting Day + Camp Ends + Charlie bulletin extras under Aug 13 |
| Later | Ramapo Tie-Dye | kids | Louie | Thu Aug 13 |
| Later | NORY week-start / Inventors Boston | adjacent | Family | Thu Aug 13 |
| Later | Takajo reunion | kids | Charlie+Eddie | Fri Aug 14 |
| Later | Raebo’s rooftop | adult | **Eddie, wrong** | Sat Aug 15 |
| Later | Explorers Week End | adjacent | Family | Mon Aug 17 |
| Later | Saltaire Adventureland | adjacent | Charlie | Tue Aug 18 |
| On your list | Sawyer Charlie/Louie | kids | **Eddie, wrong** | |
| On your list | Chelsea Piers Swim | adjacent | Louie | |
| On your list | RSVP Susan Skerritt | adult | **Eddie, wrong** | still shown; event is today |
| On your list | Milly’s Bat Mitzvah | kids | Eddie | |
| On your list | Magnus Vital Health | kids | Eddie | |
| On your list | Call David Levy about Eddie’s behavior | kids | Eddie, match | |

---

## Meg 4 — Sat Aug 9

Resend `be1df29e-de0b-4d16-bf40-b509a3710265`. Subject: **Tomorrow: NORY Camp Week: Product Design Studio + 20 more**. No Hidden footer. Subject leads with a camp they do not attend.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Tomorrow | NORY Camp Week: Product Design Studio, NORY Shark Tank | adjacent | **unlabeled** | agree Aug 10 |
| Tomorrow | Inventors Week End: Woodworking NORY-lympics | adjacent | Family | **no date** |
| Later | Tutoring Sessions End | kids | Charlie+Eddie | Tue Aug 11 |
| Later | Camp End Date | kids-ish | **unlabeled** | Thu Aug 13 |
| Later | Rookie Day | adjacent | Family | **fight** — Visiting Day copy + Charlie bulletin |
| Later | Ramapo Tie-Dye | kids | Louie | Thu Aug 13 |
| Later | NORY week-start / Inventors Boston | adjacent | Family | Thu Aug 13 |
| Later | Takajo reunion | kids | Charlie+Eddie | Fri Aug 14 |
| Later | Raebo’s rooftop | adult | **Eddie, wrong** | Sat Aug 15 |
| Later | Explorers Week End | adjacent | Family | Mon Aug 17 |
| Later | Saltaire Adventureland | adjacent | Charlie | Tue Aug 18 |
| Later | Magnus physical Edward | kids | Eddie | Wed Aug 19 |
| Later | Ramapo Green Out | kids | Louie | Thu Aug 20 |
| Later | NORY Robotic Artists | adjacent | Family | Thu Aug 20 |
| On your list | Sawyer Charlie/Louie | kids | **Eddie, wrong** | |
| On your list | Chelsea Piers Swim | adjacent | Louie | |
| On your list | RSVP Arianna’s Bat Mitzvah | kids | Eddie, match | replaced Milly’s |
| On your list | RSVP Susan Skerritt | adult | **Eddie, wrong** | event was yesterday |
| On your list | Magnus Vital Health | kids | Eddie | |
| On your list | Call David Levy | kids | Eddie | |

Q4: Uber marketing was Hidden this morning (`marketing_sender`) but **no footer rendered**. Footer count 0 in HTML.

---

## Meg 5 — Sun Aug 10

Resend `cba71fe6-f329-49cf-82da-ddf107f9fb92`. Subject: **Today: Ramapo Theme Day + 19 more**. Footer: **Left out: 2 items**.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Ramapo Theme Day | kids | **Family — should be Louie** | agree, but sub is “[via camp newsletter link]” |
| Today | NORY Shark Tank | adjacent | **unlabeled** | agree |
| Today | Inventors Week End | adjacent | Family | **no date**; header Today |
| Tomorrow | Tutoring Sessions End (last day) | kids | Charlie+Eddie | **no date** on the row |
| Later | Send Louie wearing green Aug 12 for Jr Olympics | kids | Louie, match | Wed Aug 12 agree |
| Later | Dress Louie in GREEN for Jr Olympics | kids | Louie | **duplicate of the row above** |
| Later | Louie tie-dye Thu Aug 13 | kids | Louie | agree |
| Later | Camp Takajo end-of-summer departure | kids | Charlie+2 (Louie on a Takajo departure is wrong) | **fight** — extras are Visiting Day + Camp Ends + Charlie bulletin |
| Later | NORY week-start / Inventors Boston | adjacent | Family | Thu Aug 13 |
| Later | Takajo reunion | kids | Charlie+Eddie | Fri Aug 14 |
| Later | Raebo’s rooftop | adult | **Eddie, wrong** | Sat Aug 15 |
| Later | Explorers Week End | adjacent | Family | Mon Aug 17 |
| Later | Saltaire Adventureland | adjacent | Charlie | Tue Aug 18 |
| On your list | Sawyer Charlie/Louie | kids | **Eddie, wrong** | |
| On your list | Ramapo 2027 early enrollment | kids | Louie, match | |
| On your list | SWFS Madrichim / Teen Travel | adjacent | Family | |
| On your list | SWFS Hatikvah Choir | adjacent | Family | |
| On your list | Arianna’s Bat Mitzvah | kids | Eddie | |
| On your list | Magnus Vital Health | kids | Eddie | |

Q4 Hidden this send (DB, hidden during this run):

- `grade_mismatch` “Week 7: Jr. Olympics (Nursery–2nd Grade)” — Louie’s Jr Olympics still rendered Later. Nursery–2nd copy was Hidden; the green-clothes version stayed. Split, not deleted.
- `phantom_next_year_rollforward` “Camp closed (no camp)”
- also Hidden same morning, not necessarily in the “2 items” count: Susan Skerritt RSVP (`expired_moment`), Status Summit marketing.

Footer said 2. Susan Skerritt **event** is gone from Later today (good). The RSVP to-do is gone from the visible 6 (good). Adult rooftop on Eddie remains.

---

## Meg 6 — Mon Aug 11

Resend `835e7219-8194-4129-b5b1-83c9967f5d54`. Subject: **Today: Tutoring Sessions End (last day) + 19 more**. Footer: **Left out: 3 items**. HTML contains Juneteenth / Daily Drop-In in overflow.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Tutoring Sessions End (last day) | kids | **unlabeled** (yesterday Charlie+Eddie) | **no date** |
| Tomorrow | Green clothing for Jr Olympics (Team Buzz) | kids | Louie, match | **no date** on the row |
| Later | Reserve Phone Calls, Camp Takajo | kids | Charlie+Eddie | **fight** — Later Thu Aug 13 vs sub “Boys had their final phone calls home on August 9.” Extras: Visiting Day, Camp Ends, Charlie bulletin |
| Later | Camp Takajo end-of-summer departure | kids | Charlie+Eddie | Thu Aug 13 agree |
| Later | Louie tie-dye | kids | Louie | Thu Aug 13 agree |
| Later | NORY week-start / Explorers Boston / Inventors Boston | adjacent | Family | Thu Aug 13 |
| Later | Raebo’s rooftop | adult | **Eddie, wrong** | Sat Aug 15 |
| Later | Explorers Week End | adjacent | Family | Mon Aug 17 |
| Later | Saltaire Adventureland | adjacent | Charlie | Tue Aug 18 |
| Later | Magnus physical Edward | kids | Eddie | Wed Aug 19 |
| Later | Ramapo Green Out | kids | Louie | Thu Aug 20 |
| Later | NORY Robotic Artists | adjacent | Family | Thu Aug 20 |
| On your list | Overdue OTC Medication Form Magnus | kids | Eddie, match | |
| On your list | Sawyer Charlie/Louie | kids | **Eddie, wrong** | |
| On your list | Ramapo 2027 | kids | Louie | |
| On your list | SWFS Madrichim / Hatikvah | adjacent | Family | |
| On your list | Review Louie Flex Schedule | kids | Louie, match | |

Overflow (Show 8 more): ECFS summer survey (Eddie), Juneteenth Daily Drop-In fold, more Magnus, Fieldston Middle Sawyer for Eddie (that one is the right sibling).

---

## Meg 7 — Tue Aug 12

Resend `b5a59a79-430d-41f5-8f4f-ec361619d515`. Subject: **Tomorrow: Camp Takajo end-of-summer departure + 19 more**. No Hidden footer.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Green clothing for Jr Olympics (Team Buzz) | kids | Louie, match | **no date** on a Today row |
| Tomorrow | Camp Takajo end-of-summer departure | kids | Charlie+Eddie, match | agree Thu Aug 13 |
| Tomorrow | Reserve Phone Calls, Camp Takajo | kids | Charlie+Eddie | **fight** — Tomorrow Aug 13 vs “final phone calls home on August 9” + Visiting Day + Camp Ends + Charlie bulletin |
| Tomorrow | Louie tie-dye | kids | Louie | agree |
| Tomorrow | NORY week-start Explorers / Explorers Boston / Inventors Boston | adjacent | Family | Aug 13 catalog dates |
| Later | Raebo’s rooftop | adult | **Eddie, wrong** | Sat Aug 15 |
| Later | Explorers Week End | adjacent | Family | Mon Aug 17 |
| Later | Saltaire Adventureland | adjacent | Charlie | Tue Aug 18 |
| Later | Magnus physical Edward | kids | Eddie | Wed Aug 19 |
| Later | Ramapo Green Out | kids | Louie | Thu Aug 20 |
| Later | NORY Robotic Artists | adjacent | Family | Thu Aug 20 |
| Later | Big Apple Clash Tournament, Randall’s Island | adjacent (Empire?) | Family | Sat Aug 22 |
| On your list | Sawyer Charlie/Louie | kids | **Eddie, wrong** | |
| On your list | Ramapo 2027 | kids | Louie | |
| On your list | SWFS Madrichim / Hatikvah | adjacent | Family | |
| On your list | Louie Flex Schedule | kids | Louie | |
| On your list | Arianna’s Bat Mitzvah | kids | Eddie | |

Overflow still has ECFS summer survey on Eddie, and “Reply to Camp Takajo to reserve Louie’s spot for 2027” (**Louie on Takajo — wrong sibling**).

Q4 this day: no footer. Hidden items from Aug 10 are still in the DB; the email did not surface them.

---

# Becky Katz Davis — 7 emails

Standing rows:

| Row | Q1 | Q2 | Q3 | Q4 |
|---|---|---|---|---|
| Elite Chess & Sabre Fencing Summer Camp - Last Day | kids (fencing is her hard-case org) | **unlabeled, all 7** | Later Fri Aug 14 agrees | shown |
| SMNS 2s Playground Playdate · 9:15 am Thu Aug 20 | kids (Millie / SMNS) | Millie, match | Later Aug 20 agrees | shown. Twins Wed Aug 19 + “Millie/Camilla” Aug 20 live in **overflow**, not the visible Later list |
| Tennis / ATP / OGTA camp choose-apply-pay | **adjacent / stale** — sessions dated June 24–Aug 30, sitting as if due Aug 10/12 | split Millie / Oliver / unlabeled | **fight** when parked under Today/Tomorrow in mid-August | shown Aug 6–12 |
| Temple Sholom adult catalog on Millie (Yoga for EveryBODY, Mah Jongg & Canasta, Walk ’n Talk, Ayaan Hirsi Ali, Inspirica Women’s Shelter, Challah Bake, Grandparent Circle, Torah Taco) | mix: SMNS-adjacent vs **adult synagogue** | **Millie** on almost all of it | dates often agree | shown |
| GYFL Flag Football Putnam Generals | kids — likely Oliver’s sport | **wrong — Millie** (pre-k) | Sun Aug 16 agrees | shown. Tackle (grades 3–8) was Hidden `grade_mismatch` on Oliver Jul 6; Flag still lands on Millie |
| Tackle Football Late Registration Fee Increase | adjacent | Family | Mon Aug 17 agrees | shown |
| Kayitz 2027 applications open | adjacent (camp next year; a Kayitz *action* was Hidden `judge_relevance` Jul 25) | Family | Aug 12 agrees | **event still shown** |
| Yael’s 40th Birthday Party | **adult** | **wrong — Oliver** | Aug 8 agrees | shown Aug 6–8. Julie Cohen’s 40th was Hidden `family_noise` Aug 11; Yael’s was not |
| Sound Beach Pediatrics appointment | kids | Oliver, match | Later/Tomorrow, not Today this week | shown |
| Dance / Petite Ballet | kids (Millie) | Millie, match | no date | shown in to-dos |
| Mohawk Day Camp tips | kids | Millie and Oliver, match | no date | shown from Aug 11 |
| High Holiday packet / SMNS class-list email / Remini contacts / TSLC rate | kids (Millie school) | Millie, match | dates agree | shown |
| General School: Alumni Kerem '16 Shabbat Bogrim | **adult alumni** | unlabeled | Fri Aug 14 | shown as a list, all 7 |
| General School: Musical Shabbat, Wine & Cheese | **adult** | Millie | Fri Aug 14 5:45pm | shown as a list, all 7 |
| Vivi | infant | almost never on a visible pill | — | Game Night dump tags Millie,Oliver,Vivienne; HTML Today Game Night is Millie + unlabeled. Silence on an infant can be right. She is not in the pills a parent sees. |

---

## Becky 1 — Thu Aug 6

Resend `2bc55fea-a65d-4abe-bcfd-0f958bac8304`. Subject: **Today: Temple Sholom: High Holiday Packet + 27 more**. White bg. Footer: **Left out: 1 item**.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | High Holiday Packet Arriving by Mail | kids-adjacent (family synagogue mail) | Millie | **no date**; sub says “next week” under Today |
| Tomorrow | Challah Bake at Temple Sholom · 10:30 am | adjacent adult-ish | Millie | agree |
| Later | Yael’s 40th Birthday Party · 8 pm | adult | **Oliver, wrong** | Sat Aug 8 |
| Later | Register for Grandparent Circle Aug 9 | adjacent | Millie | Sun Aug 9 |
| Later | Choose tennis program / complete application / submit payment / determine program | stale camp catalog | Oliver on choose; Millie on the rest | Mon Aug 10 as if that’s the due day |
| Later | OGTA Summer Tennis Camp, Session 4 | stale | **unlabeled** | Mon Aug 10 |
| Later | Yoga for EveryBODY · 9:30 am | adult | Millie | Tue Aug 11 |
| Later | Apply for Kayitz 2027 | adjacent | Family | Wed Aug 12 |
| Later | Elite Chess & Sabre Fencing - Last Day | kids | **unlabeled** | Fri Aug 14 |
| Later | SMNS Aug 14 class-list email | kids | Millie | Fri Aug 14 |
| Later | Remini emergency contacts | kids | Millie | Sat Aug 15 |
| Later | GYFL Flag rosters Putnam Generals | kids | **Millie, wrong** | Sun Aug 16 |
| Later | Tackle Football late fee | adjacent | Family | Mon Aug 17 |
| Later | TSLC rate increase | kids | Millie | Wed Aug 19 |
| Later | SMNS 2s Playground Playdate · 9:15 am | kids | Millie | Thu Aug 20 |
| Later | Greenwich Board of Education résumé | **adult civic** | **Oliver, wrong** | Tue Aug 25 |
| Later | 2026 Riverside Summer Read Form | adjacent (Riverside / Oliver transfer?) | Oliver | Tue Aug 25 |
| To do | Game Night Mah Jongg & Canasta | adult | Millie | |
| To do | Dance Adventure / DCG classes | kids | Millie | |
| To do | Walk ’n Talk RSVP | adult | Millie | |
| To do | Inspirica Women’s Shelter volunteer | adult | Millie | |
| To do | Petite Ballet switch Wednesday→Thursday | kids | Millie | |
| To do | Schedule next check-up Sound Beach Pediatrics | kids | Oliver, match | |
| General School | Alumni Kerem '16 Shabbat Bogrim | adult | unlabeled | Fri Aug 14 |
| General School | Musical Shabbat, Wine & Cheese | adult | Millie | Fri Aug 14 |

Q4 Hidden: Walk ’n Talk Aug 4 RSVP (`expired_moment`). A *different* Walk ’n Talk RSVP stayed on the to-do list. Overflow also has Board of Ed, book clubs, Ayaan Hirsi Ali, duplicate Temple RSVPs.

Playdate twins (Aug 19 + Aug 20) are in the dump, not the visible Later list.

---

## Becky 2 — Fri Aug 7

Resend `3d7649db-1c70-4d3e-9e4f-2dbf0b683d9e`. Subject: **Tomorrow: Yael's 40th Birthday Party + 21 more**. Footer: **Left out: 1 item**.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Challah Bake · 10:30 am | adjacent | Millie | agree |
| Tomorrow | Yael’s 40th · 8 pm | adult | **Oliver, wrong** | agree |
| Later | Grandparent Circle register | adjacent | Millie | Sun Aug 9 |
| Later | Tennis choose / apply / pay / determine | stale | Oliver + Millie split | Mon Aug 10 |
| Later | OGTA Session 4 | stale | **unlabeled** | Mon Aug 10 |
| Later | Yoga for EveryBODY | adult | Millie | Tue Aug 11 |
| Later | Kayitz 2027 | adjacent | Family | Wed Aug 12 |
| Later | Fencing last day | kids | **unlabeled** | Fri Aug 14 |
| Later | SMNS Aug 14 email | kids | Millie | Fri Aug 14 |
| Later | Remini contacts | kids | Millie | Sat Aug 15 |
| Later | GYFL Flag rosters | kids | **Millie, wrong** | Sun Aug 16 |
| To do | same adult Temple stack + dance + Petite Ballet + Oliver checkup | same | Millie / Oliver | |

General School: same two adult Shabbat lines.

---

## Becky 3 — Sat Aug 8

Resend `a9df82d1-542d-48f5-a48b-1c913a82f65a`. Subject: **Today: Yael's 40th Birthday Party + 20 more**. Footer: **Left out: 2 items**.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Yael’s 40th · 8 pm | adult | **Oliver, wrong** | agree |
| Tomorrow | Grandparent Circle · 9:30 am | adjacent | Millie | agree |
| Later | Register and pay for desired camp week(s)… | stale | Family | Mon Aug 10 |
| Later | Tennis choose (Oliver) / apply / pay / determine (Millie) | stale | split | Mon Aug 10 |
| Later | OGTA Session 4 | stale | **unlabeled** | Mon Aug 10 |
| Later | Yoga register Aug 11 | adult | Millie | Tue Aug 11 |
| Later | Torah Taco Tuesday Two · 6 pm | adjacent adult | Millie | Tue Aug 11 |
| Later | Kayitz 2027 | adjacent | Family | Wed Aug 12 |
| Later | appointment at Sound Beach Pediatrics | kids | Oliver, match | Thu Aug 13 — **not under Today** |
| Later | SMNS Aug 14 email | kids | Millie | Fri Aug 14 |
| To do | same stack; Oliver still “schedule next check-up” while Later already has the appointment | kids | Oliver | **duplicate ask** |

Q4 Hidden this send: Coterie diaper auto-renew (`family_noise`); camp-rash dermatology fineprint (`boilerplate_fineprint`). Good hides. Yael’s 40th stayed.

Fencing last day dropped off Later this one day (still in dump). Q4: not in Hidden. **can’t tell** if folded or skipped.

---

## Becky 4 — Sun Aug 9

Resend `c91889e6-f52f-4016-a6f9-5fb7cb024354`. Subject: **Tomorrow: Determine which camp program + 21 more**. Footer: **Left out: 4 items**. Subject leads with the stale tennis blob.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Grandparent Circle · 9:30 am | adjacent | Millie | agree |
| Tomorrow | Choose tennis program | stale | **Oliver** | dated Aug 10 |
| Tomorrow | Complete tennis application | stale | Millie | Aug 10 |
| Tomorrow | Submit payment in full… | stale | Millie | Aug 10 |
| Tomorrow | Determine which camp program… | stale | Millie | Aug 10 |
| Tomorrow | OGTA Session 4 | stale | **unlabeled** | **no date** |
| Later | Yoga / Torah Taco | adult / adjacent | Millie | Tue Aug 11 |
| Later | Kayitz 2027 | adjacent | Family | Wed Aug 12 |
| Later | Sound Beach Pediatrics | kids | Oliver, match | Thu Aug 13 |
| Later | Fencing last day | kids | **unlabeled** | Fri Aug 14 |
| Later | SMNS Aug 14 email | kids | Millie | Fri Aug 14 |
| Later | Remini contacts | kids | Millie | Sat Aug 15 |
| Later | GYFL Flag | kids | **Millie, wrong** | Sun Aug 16 |
| To do | Mah Jongg, dance, Walk ’n Talk, Inspirica, Petite Ballet, High Holiday packet | mix | Millie | |

Q4 Hidden: duplicate Challah Bake registers (`expired_moment`). Challah was Yesterday. Footer 4 vs 2 new hides — older Hidden rows are in the count.

---

## Becky 5 — Mon Aug 10

Resend `12f2e92e-3d8c-4a12-8532-b65411c9d042`. Subject: **6 things need you today**. Footer: **Left out: 3 items**. Closest thing this week to “Oliver under Today.”

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Register for Game Night: Mah Jongg & Canasta (Aug 10) | adult | Millie | agree |
| Today | Choose tennis program | stale | **Oliver under Today** | dated today, sessions are June–August |
| Today | Complete tennis application | stale | Millie | |
| Today | Submit payment… | stale | Millie | |
| Today | Determine which camp program… | stale | Millie | |
| Today | OGTA Session 4 | stale | **unlabeled** | dated today |
| Today | Game Night: Mah Jongg & Canasta · 7 pm | adult | **unlabeled** (duplicate of row 1, which had Millie) | **no date** |
| Tomorrow | Yoga for EveryBODY · 9:30 am | adult | Millie | agree |
| Later | Kayitz 2027 | adjacent | Family | Wed Aug 12 |
| Later | Sound Beach Pediatrics | kids | Oliver | Thu Aug 13 |
| Later | Fencing last day | kids | **unlabeled** | Fri Aug 14 |
| Later | SMNS Aug 14 email | kids | Millie | Fri Aug 14 |
| Later | Remini contacts | kids | Millie | Sat Aug 15 |
| Later | GYFL Flag | kids | **Millie, wrong** | Sun Aug 16 |
| To do | Grandparent Circle register (event was yesterday) | adjacent | Millie | stale RSVP |
| To do | dance, Walk ’n Talk, Inspirica, Petite Ballet, High Holiday packet | mix | Millie | |

Q4 Hidden: Chabad email-subscription (`family_noise`).

---

## Becky 6 — Tue Aug 11

Resend `0ee49b0b-abcb-40fd-a746-25d1f73af278`. Subject: **Today: Torah Taco Tuesday Two at Temple Sholom + 21 more**. Footer: **Left out: 7 items**.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Torah Taco Tuesday Two · 6 pm | adjacent adult | Millie | **no date** on the row |
| Tomorrow | Select ATP Camp session(s): Session 1 (6/24-6/28)… | **stale June** | **unlabeled** | **fight** — Tomorrow Aug 12 vs June session list |
| Tomorrow | Apply for Kayitz 2027 | adjacent | Family | **no date**; header Tomorrow (opens Aug 12, ok-ish) |
| Later | Sound Beach Pediatrics | kids | Oliver | Thu Aug 13 |
| Later | Fencing last day | kids | **unlabeled** | Fri Aug 14 |
| Later | SMNS Aug 14 email | kids | Millie | Fri Aug 14 |
| Later | Remini contacts | kids | Millie | Sat Aug 15 |
| Later | GYFL Flag | kids | **Millie, wrong** | Sun Aug 16 |
| Later | Tackle Football late fee | adjacent | Family | Mon Aug 17 |
| Later | TSLC rate increase | kids | Millie | Wed Aug 19 |
| Later | SMNS 2s Playground Playdate · 9:15 am | kids | Millie | Thu Aug 20 |
| Later | Grand Opening of West Village location at 466 Avenue | adjacent / unknown | Family | Sat Aug 22 |
| Later | SMNS School Closed, Professional Development Week | kids | Millie | Mon Aug 24 |
| Later | Fill out the 2026 Summer Read Form… | adjacent | Family | Tue Aug 25 |
| To do | Mah Jongg (was yesterday) | adult | Millie | leftover |
| To do | dance, Walk ’n Talk, Inspirica | mix | Millie | |
| To do | Tip Mohawk staff (Millie) | kids | Millie, match | |
| To do | Tip Mohawk staff (Oliver) | kids | Oliver, match | |

Q4 Hidden during this send (matches footer ~7): Julie Cohen’s 40th (`family_noise`); three Morgan Stanley **webinar events** (`family_noise`); two expired Grandparent Circle registers. **The register-for-webinar action was not Hidden** — it is Today on Aug 12, pill Millie.

---

## Becky 7 — Wed Aug 12

Resend `a0959e5c-00f5-4253-9309-624221455e05`. Subject: **Today: Apply for Kayitz 2027 when applications + 21 more**. Footer: **Left out: 8 items**.

| Section | Row | Q1 | Q2 | Q3 |
|---|---|---|---|---|
| Today | Register for any Morgan Stanley Webinar Wednesday sessions you want to attend… | **adult finance** | **wrong — Millie** | truncated title; dated today. Twin **events** were Hidden yesterday. This **action** still rendered. |
| Today | Apply for Kayitz 2027 when applications open | adjacent | Family | agree |
| Today | Select ATP Camp session(s): Session 1 (6/24-6/28)… | **stale June** | **unlabeled** | **fight** — Today Aug 12 vs June weeks |
| Tomorrow | appointment at Sound Beach Pediatrics | kids | Oliver, match | **no date** on the row; header Tomorrow (Thu 13, ok) |
| Later | Fencing last day | kids | **unlabeled** | Fri Aug 14 |
| Later | SMNS Aug 14 email | kids | Millie | Fri Aug 14 |
| Later | Remini contacts | kids | Millie | Sat Aug 15 |
| Later | GYFL Flag | kids | **Millie, wrong** | Sun Aug 16 |
| Later | Tackle Football late fee | adjacent | Family | Mon Aug 17 |
| Later | TSLC rate increase | kids | Millie | Wed Aug 19 |
| Later | SMNS 2s Playground Playdate · 9:15 am | kids | Millie | Thu Aug 20 |
| Later | West Village grand opening | adjacent | Family | Sat Aug 22 |
| Later | SMNS closed / PD week | kids | Millie | Mon Aug 24 |
| Later | Summer Read Form | adjacent | Family | Tue Aug 25 |
| To do | Dance Adventure | kids | Millie | |
| To do | Ayaan Hirsi Ali at Temple Sholom | adult | Millie | |
| To do | Walk ’n Talk | adult | Millie | |
| To do | Inspirica Women’s Shelter | adult | Millie | |
| To do | Tip Mohawk (Millie) | kids | Millie | |
| To do | Tip Mohawk (Oliver) | kids | Oliver | |
| General School | Alumni Kerem '16 Shabbat Bogrim | adult | unlabeled | Fri Aug 14 |
| General School | Musical Shabbat, Wine & Cheese | adult | Millie | Fri Aug 14 |

Overflow (`+5 more coming up` / Show 3 more): Playground Play Date 2's Wed Aug 19 + 2's Playground Playdate (Millie/Camilla) Thu Aug 20 next to the visible Thu Aug 20 row. Board of Ed civic to-do on Oliver. Duplicate Temple RSVPs.

---

## Q4 in one place

The email never lists Hidden titles. Counts only.

**Meg**

| Day | Footer | Named in DB around that send | What a parent still cannot recover from the email |
|---|---|---|---|
| Aug 6–9 | none | Uber marketing Hidden Aug 9 with no footer | Charlie’s Ethical Culture solo life. If the scanner dropped lower-school mail, **can’t tell**. |
| Aug 10 | 2 | Nursery–2nd Jr Olympics (`grade_mismatch`); Camp closed (`phantom_next_year_rollforward`). Also Susan Skerritt RSVP, Status Summit. | Nursery–2nd hide did not remove Louie’s green-clothes Jr Olympics. ECFS summer survey not Hidden — overflow. |
| Aug 11 | 3 | same pool | Juneteenth Daily Drop-In is overflow, not Hidden. |
| Aug 12 | none | same pool still hidden in DB | Footer went quiet. |

**Becky**

| Day | Footer | Named in DB | Still on the page anyway |
|---|---|---|---|
| Aug 6 | 1 | Walk ’n Talk Aug 4 | a Walk ’n Talk RSVP stayed on to-dos |
| Aug 7 | 1 | same | Yael’s 40th |
| Aug 8 | 2 | Coterie diapers; camp-rash fineprint | Yael’s 40th |
| Aug 9 | 4 | + expired Challah registers | stale tennis blob |
| Aug 10 | 3 | + Chabad subscriptions | Game Night twice; tennis on Oliver Today |
| Aug 11 | 7 | + Julie Cohen 40th; 3 Morgan Stanley **events** | webinar **register** action still coming |
| Aug 12 | 8 | same | webinar register on Millie Today; Kayitz event (Kayitz *action* Hidden Jul 25) |

Scanner delete vs Hidden: the email cannot show a drop. Nothing in these 14 emails proves a scanner delete. The misses a parent can name are **on the page** (wrong pill, stale date, unlabeled fencing) or **in overflow**, not in Hidden.

---

## Parent-level score

**Meg:** The hard case is sibling attribution. It fails in the first to-do every morning: Eddie owns Charlie and Louie’s Sawyer line. Charlie has no lower-school week. Eddie owns adult parties. NORY (not their camp) and Takajo phone-call copy that already happened sit under Tomorrow. Louie’s Ramapo clothes days are the part that feels like her kids.

**Becky:** The hard case is dates and duplicates. Fencing never gets a name. June tennis weeks sit on Today Aug 12. Millie’s playdate is one visible row plus two twins in overflow. Adult Temple life and a 40th birthday wear the kids’ pills. Oliver’s doctor visit is dated right this week. Vivi is invisible.

No parser, scanner, renderer, or flag was changed. No CRM email was sent.
