"""Families we can place for weather, set on boot. Founder approved the list 2026-09-27.

Alix, 2026-09-27: "make weather live for all customers whom we know the
city." The Sep 27 letters showed a weather line for every family placed
by a typed ZIP or a school we know, and "location: unknown" for the rest.
These are the rest whose town we researched (the "Confirm family cities
for local weather" board in Notion): a school ZIP with a source, or a
town the family's schools sit in.

Every ZIP here is OUR GUESS, not something the parent typed, so it is
stamped ``zip_code_source='admin'`` and the Settings page says "our best
guess, change it if it's wrong." A ZIP the parent typed is never
touched: the seed only fills an EMPTY ``users.zip_code``, and only
stamps the source on a row whose ZIP still equals the seed's.

Left out on purpose: a family whose town we could not tell, one torn
between two towns in two states, and a family outside the US (the
weather service is US-only).

SUNSET: delete an address once the family types their own ZIP. Delete
the module when the nightly school search places these families itself.
"""


FAMILY_ZIPS = {
    # Researched school ZIP on the city board.
    'ashleykrusso@gmail.com': '91355',        # Valencia CA
    'ashleywdeitch@gmail.com': '10024',       # Manhattan (PS 87)
    'bettyojones@gmail.com': '55422',         # Golden Valley MN (Breck)
    'blairfrosenberg@gmail.com': '10001',     # Manhattan (Alix, 2026-09-27)
    'courtney.glickman@gmail.com': '90049',   # Los Angeles CA
    'francesmfontaine@gmail.com': '10025',    # Manhattan
    'grace.b.ormond@gmail.com': '10001',      # Manhattan (Avenues)
    'jenna.p.wood@gmail.com': '11030',        # Manhasset NY
    'marisasrose@gmail.com': '06878',         # Riverside CT
    'mcbaker1021@gmail.com': '75069',         # McKinney TX
    'mrsmaryayres@gmail.com': '75252',        # Dallas TX
    'patryfa@gmail.com': '94598',             # Walnut Creek CA
    'rachelazcavanaugh@gmail.com': '75028',   # Flower Mound TX
    'thecaviefam@gmail.com': '75028',         # Flower Mound TX
    'stegman223@gmail.com': '76116',          # Fort Worth TX
    'ypearse@gmail.com': '75034',             # Frisco TX
    # Town known, ZIP is that town's.
    'joshgold@gmail.com': '11201',            # Brooklyn NY
    'karina.rousou@gmail.com': '10001',       # New York City
    'zrousou@gmail.com': '10001',             # New York City
    'jacob.alissa@gmail.com': '91601',        # North Hollywood CA
    'dlever@gmail.com': '10530',              # Hartsdale NY
    'sarahbober@gmail.com': '75069',          # McKinney TX
    'timjasoncc@gmail.com': '91731',          # El Monte CA
}


# A guess we set that turned out unusable, replaced only while it is still
# our guess (never a ZIP the family typed). 75033 is a newer Frisco ZIP the
# town lookup does not know, so her letter got no weather (2026-09-29).
REPLACED_GUESSES = {
    'ypearse@gmail.com': '75033',
}


def stamp_sqlite(cursor):
    """Fill empty ZIPs from FAMILY_ZIPS and mark them our guess.

    Idempotent. Never overwrites a ZIP the family already has."""
    for email, zip_code in FAMILY_ZIPS.items():
        cursor.execute(
            "UPDATE users SET zip_code = ?, zip_code_source = 'admin' "
            "WHERE lower(email) = ? "
            "AND (zip_code IS NULL OR trim(zip_code) = '')",
            (zip_code, email),
        )
    for email, old_zip in REPLACED_GUESSES.items():
        cursor.execute(
            "UPDATE users SET zip_code = ? "
            "WHERE lower(email) = ? AND zip_code = ? "
            "AND zip_code_source = 'admin'",
            (FAMILY_ZIPS[email], email, old_zip),
        )
