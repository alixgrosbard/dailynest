"""Conservative window reduction. Never infer coverage from send time."""
import os
import re


def unique_mail(messages):
    """Reuse a source only for an identical copy in this same build.

    Keep ambiguous IDs, edits, changed attachments and all distinct mail.
    No state survives a retry. Retire the override after two weeks of
    clean delivery audits, or revert if there are no duplicates.
    """
    if os.getenv("WRITER_EXACT_REUSE", "1") != "1":
        return messages
    try:
        by_key = {}
        kept = []
        for message in messages:
            owner = message.get("source_mailbox_user_id")
            mid = message.get("gmail_id")
            if (type(owner) not in (str, int) or not owner or not str(owner).strip()
                    or not isinstance(mid, str) or mid.isdigit()
                    or not re.fullmatch(r"[a-f0-9]{16}", mid)
                    or any(str(message[k]) != str(owner)
                           for k in ("mailbox_user_id", "source_user_id")
                           if k in message)
                    or ("id" in message and message["id"] != mid)):
                kept.append(message)
                continue
            key = (owner, mid)
            if key in by_key:
                if message != by_key[key]:
                    return messages
                continue
            by_key[key] = message
            kept.append(message)
        if len(kept) == len(messages):
            return messages
        print(f"[writer-window] exact_repeats={len(messages) - len(kept)}")
        return kept
    except Exception:
        return messages
