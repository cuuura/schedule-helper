"""Build the database states the removed in-app AI analysis used to leave behind.

The app no longer analyses anything itself, but users' databases still contain those rows (a saved but never replayed
response, an analysis marked failed). Tests that check the legacy migration or old-data compatibility create them here
with plain SQL, because the store methods that used to write them are gone.
"""


def save_receipt(store, source_id, response, expected_revision=None, review_mode=0):
    """Store a pending AI response for a pending source; False when the source moved on or already has one."""
    with store._write() as connection:
        return connection.execute(
            """
            INSERT INTO ai_registration_receipts(request_id,revision,review_mode,response)
            SELECT id,revision,?,? FROM ai_registration_requests r
            WHERE id=? AND state='pending' AND (? IS NULL OR revision=?)
                AND NOT EXISTS (SELECT 1 FROM ai_registration_receipts a WHERE a.request_id=r.id)
            """, (review_mode, response, source_id, expected_revision, expected_revision)
        ).rowcount == 1


def mark_analysis_failed(store, source_id, expected_revision=None):
    return store._connection.execute(
        "UPDATE ai_registration_requests SET failed=1 WHERE id=? AND state='pending' "
        "AND (? IS NULL OR revision=?)", (source_id, expected_revision, expected_revision)
    ).rowcount == 1
