"""PET-CARE SENDERS ARE NOT KIDS' CAMPS (2026-08-03).

THE DEFECT, found in a live fleet audit of allison.hamilton33.

Dog boarding/daycare franchises describe themselves in vocabulary that is
word-for-word identical to a children's day camp: "camp", "The Camp Report",
"daycare", "camp reaches capacity on holidays and school breaks", "a free day
of camp". The scanner's POSITIVE camp tiers fire on exactly those tokens, so
the email is admitted, and the parser then attaches a roster child to whatever
it extracts.

Measured specimen — Camp Bow Wow Alpharetta <alpharetta@campbowwow.com>,
subject "The Camp Report for August", produced FOUR live action items in a
7-year-old's digest:

    "Vote daily for Camp Bow Wow Alpharetta in 2026 Best of Georgia
     (Pet Boarders & Sitters)..."                       child_name=Carter
    "Refer a friend with a dog to Camp Bow Wow..."      child_name=Carter
    "Book boarding reservations early..."               child_name=Carter

each stamped attribution_evidence='named_in_source' — i.e. the pipeline
believed it had positively identified the child.

WHY HERE AND NOT A NEW SCANNER RULE: the rule moratorium is in force, and this
does not need a new rule. These are commercial senders, and a commercial-sender
list already exists and already runs. This is data for an existing mechanism.

WHY IT IS A CLASS: Camp Bow Wow is a ~200-location franchise; Dogtopia,
PetSmart, Petco and Best Friends are national. Any customer with a dog is
exposed, and the failure is silent (it adds junk, it does not error).

The match stays CONDITIONAL — is_marketing_sender is consulted by callers that
keep an email carrying a real enrolled-program token, so a genuine
"your child's camp" email from an unexpected domain is not collateral.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import attribution_rules  # noqa: E402


# --------------------------------------------------------------------------- #
# 1 — THE SPECIMEN, in the exact header form Gmail delivered it.
# --------------------------------------------------------------------------- #

def test_the_camp_bow_wow_specimen_is_flagged_commercial():
    assert attribution_rules.is_marketing_sender(
        'Camp Bow Wow Alpharetta <alpharetta@campbowwow.com>'), (
        'the exact sender that put "refer a friend with a dog" and "book '
        "boarding reservations early\" into a 7-year-old's digest, labeled "
        'with his name, is still not recognized as commercial.')


@pytest.mark.parametrize('sender', [
    'alpharetta@campbowwow.com',
    'Camp Bow Wow <noreply@campbowwow.com>',
    'hello@dogtopia.com',
    'PetSmart <news@petsmart.com>',
    'offers@petco.com',
    'reservations@bestfriendspetcare.com',
])
def test_petcare_senders_are_commercial(sender):
    assert attribution_rules.is_marketing_sender(sender), sender


# --------------------------------------------------------------------------- #
# 2 — THE HALF THAT MUST NOT REGRESS. Real kid camps/schools still pass.
#     Several of these deliberately contain the same tokens ("camp", "dog",
#     "pet") that the pet-care entries match on.
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize('sender', [
    'Ramapo Country Day Camp <office@ramapocamp.com>',
    'Camp Takajo <info@takajo.com>',
    'Ethical Culture Fieldston <office@ecfs.org>',
    'Whitlow Elementary <news@forsyth.k12.ga.us>',
    # A booking platform — exempted by _CAMP_PLATFORM_ROOTS and must stay so.
    'CampMinder <mail@campminder.com>',
    'Camp Site <mail@campsite-mail.com>',
    # Adjacent-but-real: a school whose name contains an animal word.
    'Bulldog Elementary PTA <pta@bulldogelementary.org>',
])
def test_real_kid_orgs_are_not_flagged(sender):
    assert not attribution_rules.is_marketing_sender(sender), (
        f'{sender!r} is a real school/camp sender and must not be treated as '
        'commercial — this is the direction that loses a real obligation.')


# --------------------------------------------------------------------------- #
# 3 — the entries are exact-domain, not substring. A school must not be
#     caught by living on a domain that merely CONTAINS a pet-care name.
# --------------------------------------------------------------------------- #

def test_match_is_domain_scoped_not_substring():
    # Contains 'petco' as a substring of a longer, unrelated registrable name.
    assert not attribution_rules.is_marketing_sender(
        'office@petcoveschool.org'), (
        'substring matching would silently hide a real school whose domain '
        'happens to contain a pet-care brand name.')
