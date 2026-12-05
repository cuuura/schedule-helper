"""Offsets of locally saved voice segments inside a source's combined text."""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS source_voice_spans (
    request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    start_char INTEGER NOT NULL CHECK(start_char >= 0),
    end_char INTEGER NOT NULL CHECK(end_char > start_char),
    PRIMARY KEY(request_id,ordinal)
)
"""


def record_span(connection, request_id, start, end):
    connection.execute(_SCHEMA)
    connection.execute("""
        INSERT INTO source_voice_spans(request_id,ordinal,start_char,end_char)
        SELECT ?,COALESCE(MAX(ordinal)+1,0),?,? FROM source_voice_spans WHERE request_id=?
    """, (request_id, start, end, request_id))


def spans(connection, request_id, original):
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_voice_spans'"
    ).fetchone():
        return []
    results = []
    previous = 0
    for ordinal, start, end in connection.execute("""
        SELECT ordinal,start_char,end_char FROM source_voice_spans WHERE request_id=? ORDER BY ordinal
    """, (request_id,)):
        if not all(type(value) is int for value in (ordinal, start, end)) or not previous <= start < end <= len(original):
            raise ValueError("저장한 받아쓰기의 위치를 확인할 수 없습니다.")
        results.append(dict(ordinal=ordinal, start=start, end=end, text=original[start:end]))
        previous = end
    return results


def shift_spans(connection, request_id, ordinal, change):
    connection.execute("""
        UPDATE source_voice_spans SET start_char=start_char+?,end_char=end_char+?
        WHERE request_id=? AND ordinal>?
    """, (change, change, request_id, ordinal))
    connection.execute("""
        UPDATE source_voice_spans SET end_char=end_char+? WHERE request_id=? AND ordinal=?
    """, (change, request_id, ordinal))
