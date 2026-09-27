# The "worker crashes" are not crashes

**Status: reframed, not solved.** The headline finding is a negative one,
and it removes a P0 from the delayed-digest story rather than fixing it.

Companion to `SESSION_HANDOFF_2026-09-01_DELAYED_DIGESTS.md`, which lists
"worker crashes, exit 255, undiagnosed — root cause of everything above"
as open item #1. **That framing is wrong.** This is the correction.

---

## What we were looking at

Dozens of these a day, no traceback, memory fine:

```
[2026-09-01 13:05:31 +0000] [40] [ERROR] Worker (pid:707) exited with code 255
[2026-09-01 13:06:02 +0000] [40] [ERROR] Worker (pid:709) exited with code 255
[2026-09-01 13:06:47 +0000] [40] [ERROR] Worker (pid:712) exited with code 255
```

Read as "the web worker keeps dying and taking letters with it." That is
what the Aug 30 / Aug 31 counts (50+ and 15+) were counting.

---

## The decisive evidence: gunicorn never booted those pids

Every log line in the window `2026-09-01 12:45–14:20 UTC`, instance
`wd652`, matching any of `Booting worker`, `SIGKILL`, `Exception in
worker`, `Traceback`, `out of memory`, `Shutting down`, `Worker exiting`:

**Zero.**

In the same window: **22** `exited with code 255` lines.

Gunicorn logs `Booting worker with pid: N` every single time it starts a
worker — the restarts at 15:17, 15:21 and 15:24 that day all have one.
Twenty-two worker deaths with no boots and no replacement is not
possible. And `--workers 1` means one worker; had it truly died 22 times
in 80 minutes, `/health` would have gapped. It answered every 5 seconds
throughout, 200, all the way to 13:05:24 — seven seconds before "pid 707
exited."

**So the gunicorn worker never died. Those pids were never gunicorn
workers.**

## Why gunicorn says "Worker" about a process that isn't one

`Arbiter.reap_workers` waits on **any** child (`os.waitpid(-1,
WNOHANG)`), logs a non-zero exit, and only *then* looks the pid up in its
worker table:

```python
wpid, status = os.waitpid(-1, os.WNOHANG)
exitcode = status >> 8
if exitcode != 0:
    self.log.error('Worker (pid:%s) exited with code %s', wpid, exitcode)   # logged first
worker = self.WORKERS.pop(wpid, None)
if not worker:
    continue                                                                # …then discarded
```

A child the application spawned, exiting non-zero, produces exactly this
line and nothing else: no traceback, no reboot, no effect on serving.
The label "Worker" is gunicorn's, and it is wrong.

## The other tell: the pid numbers

Consecutive "deaths" are pids 607, 623, 688, 707, 709, 712, 727, 759,
775, 785, 865, 871, 906, 923, 928, 968, 976, 1144, 1165, 1179, 1193,
1201. If gunicorn were restarting one worker each time, they would be
near-consecutive. Instead ~600 pids are consumed in 80 minutes. Linux
draws thread ids from the same counter as process ids, so most of that is
the digest pipeline's own threads — but the reaped children are real
children, and something is making them.

---

## What this changes

| Before | After |
|---|---|
| "Chronic crashes are killing letters; building early shields them" | The crashes are a **log artifact**. They were never killing letters. |
| Open item #1, P0 | Not a letter-loss cause. Still worth fixing — see below. |
| The pre-builder's justification | **Unchanged.** Deploys and the Aug 31 OOM (which had real `SIGKILL` evidence) killed letters, and they still would. |

Letters were lost to three things, all still true: deploys inside send
windows, the Aug 31 out-of-memory thrash (fixed by raising the instance),
and the watchdog killing slow-but-working jobs (fixed, `STALE_DIGEST_JOB_MINUTES=75`).

**Do not let this finding become "so nothing was wrong."** Meg Roth got
no letter four times. That happened.

---

## What is still unknown

**What spawns the children.** Not identified. The obvious suspects were
checked and do not fit:

- The only `subprocess.run` in app code is `git log` on an admin page
  (`web_server.py:14042`), which is rare and exits 0.
- `pytesseract` shells out to a `tesseract` binary — but
  `gmail_client.py:481` states Render's runtime has **neither poppler nor
  tesseract**, so that call raises `FileNotFoundError` before any child
  exists. Worth re-confirming rather than trusting the comment.
- No `multiprocessing`, no `os.system`, no `Popen` anywhere else.

So a dependency is forking, not our code. Candidates to check in order:
the Google API client stack, the Anthropic/OpenAI SDKs' HTTP layer, PIL's
image plugins (some delegate to external binaries), and whatever the
school-calendar picture path pulls in — that path shipped Aug 31 and the
crash counts climbed the same week.

## How to finish it

1. **Confirm the reframing independently.** `/health` uptime across a
   burst of 255s is the cleanest proof, and it is already in the logs.
2. **Find the child.** Add a one-line `os.register_at_fork(after_in_child=...)`
   trace, or log `psutil.Process().children()` from the freeze tick. One
   morning's data names it.
3. **Then decide whether it matters.** If the children are a library's
   normal behaviour, the fix is to stop *reading* these lines as crashes
   — a note in `CLAUDE.md` and in whatever alerting counts them. If they
   are ours and failing, fix the failure.
4. **Independently: give the watchdog a heartbeat column** so a working
   job is distinguishable from a dead one instead of guessed at from
   elapsed time. `CLAUDE.md` already names this as the durable fix and it
   does not depend on any of the above.

## What NOT to do

Do not spend another session hunting a memory leak or tuning gunicorn
timeouts on the strength of these lines. They are not evidence of either.
