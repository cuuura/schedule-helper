"""Planning dates alongside, and independent from, a confirmed external deadline."""
from datetime import date, datetime, timedelta
import re

from .deadline_evidence import _CALENDAR_CUE, _DATE, _flat, _quote
from . import relative_dates

_PERIOD = ('period_start', 'period_end', 'period_evidence')
_RECOMMENDED = ('recommended_start', 'recommended_finish')
_TIME = ('start_time', 'start_time_evidence')
_BASE_FIELDS = (*_PERIOD, *_RECOMMENDED)
_FIELDS = (*_BASE_FIELDS, *_TIME)
_CLOCK = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
_RELATIVE_WEEK = re.compile(r'금주\s*중|이번\s*주\s*(?:중|까지)|다음\s*주\s*(?:중|까지)')
_RANGE = re.compile(r'기간|부터.*까지|[~～〜–—]')
_SHARED_YEAR_END = re.compile(r'\s*(?:부터|[~～〜–—])\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일(?!\d)')
_REVOKED = re.compile(r'취소|철회|무효|미정|추후|별도\s*안내')
_AUTO_SEPARATOR = re.compile(r'\s*(?:부터|[~～〜–—])\s*')
_AUTO_CONFLICT = re.compile(r'또는|혹은|아니면|대체|변경|정정|연기|잠정|예정|미확정|상황에\s*따라|확인\s*(?:한\s*)?후')
_AUTO_OTHER_TIMING = re.compile(r'기한|마감|[0-9]+\s*일(?:까지|부터)|[0-9]+\s*시(?:\s*[0-9]+\s*분)?|오전|오후')
_AUTO_HEADER = re.compile(r'^(?:발신(?:처)?|수신(?:처)?|문서\s*번호|공문\s*번호|시행\s*일(?:자)?)\s*[:：]')
_OPTIONALS = {
    'ai_registration_schedules': ('request_id','position',*_BASE_FIELDS),
    'task_recommendations': ('task_id','source_id',*_BASE_FIELDS),
}
_COLUMNS = ','.join(f'{field} TEXT' for field in _FIELDS)


def _columns(db, table):
    return {row[1] for row in db.execute(f'PRAGMA table_info({table})')}


def _ensure_time_columns(db, table):
    """Schedule tables created before event times existed gain the two columns on the first write."""
    present = _columns(db, table)
    for field in _TIME:
        if present and field not in present:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {field} TEXT')


def _select(db, table, alias=''):
    present = _columns(db, table)
    return ','.join((alias + field) if field in present else f'NULL AS {field}' for field in _FIELDS)


def normalize_schedule(value):
    if value is None:
        return None
    if not isinstance(value, dict) or not value or value.keys() - set(_FIELDS):
        raise ValueError('AI 권장 일정 형식을 확인하세요.')
    schedule = {}
    for field in _FIELDS:
        if (raw := value.get(field)) is None:
            continue
        if field in ('period_evidence', 'start_time_evidence'):
            schedule[field] = _quote(raw)
        elif field == 'start_time':
            if not isinstance(raw, str) or not _CLOCK.fullmatch(raw):
                raise ValueError('AI 일정 시각을 확인하세요.')
            schedule[field] = raw
        elif not isinstance(raw, str) or date.fromisoformat(raw).isoformat() != raw:
            raise ValueError('AI 권장 일정 날짜를 확인하세요.')
        else:
            schedule[field] = raw
    if ('start_time' in schedule) != ('start_time_evidence' in schedule):
        raise ValueError('AI 일정 시각과 근거를 함께 확인하세요.')
    if 'start_time' in schedule and not any(key in schedule for key in _PERIOD):
        raise ValueError('AI 일정 시각은 기간·일정과 함께 보낼 수 있습니다.')
    if any(key in schedule for key in _PERIOD):
        complete = all(schedule.get(key) for key in _PERIOD) and schedule['period_start'] <= schedule['period_end']
        evidence = schedule.get('period_evidence') or ''
        relative = not any(key in schedule for key in _PERIOD[:2]) and _RELATIVE_WEEK.search(evidence)
        # The app, not the model, supplies the dates of a year-less or relative expression.
        computed = not any(key in schedule for key in _PERIOD[:2]) and relative_dates.could_be_application_period(evidence)
        if not (complete or relative or computed):
            raise ValueError('AI 기간의 시작일·종료일·원문을 확인하세요.')
    if all(key in schedule for key in _RECOMMENDED) and schedule['recommended_start'] > schedule['recommended_finish']:
        raise ValueError('AI 권장 착수일과 완료일 순서를 확인하세요.')
    return schedule or None


def _verified_period(schedule, title, originals, created, calendar):
    quote = _flat(schedule['period_evidence'])
    terms = set(re.findall(r'[^\W_]+', _flat(title).casefold())) - {'업무', '제출', '접수', '회신', '신청', '마감'}
    computed = relative_dates.application_period(quote, created) if created is not None else None
    # A year-less range is often one sentence for several tasks, so keep the whole line for the title to match.
    contexts = (_flat(clause) for text in originals for clause in re.split(r'\n' if computed else r'[\n,;；]', text))
    matching = [line for line in contexts if quote in line and not _REVOKED.search(line)
                and all(term in line.casefold() for term in terms)]
    if not terms or not matching:
        return None
    if computed and not _RELATIVE_WEEK.search(quote):
        return tuple(day.isoformat() for day in computed)
    weeks = list(_RELATIVE_WEEK.finditer(quote))
    explicit = list(_DATE.finditer(quote))
    if weeks:
        if len(weeks) != 1 or explicit or created is None:
            return None
        try:
            nominal = created - timedelta(days=created.weekday()) + timedelta(days=7 if weeks[0][0].startswith('다음') else 0)
            last = calendar.preparation_day(nominal + timedelta(days=6))
            return (nominal.isoformat(), last.isoformat()) if last is not None and last >= nominal else None
        except OverflowError:
            return None
    values = (schedule.get('period_start'), schedule.get('period_end'))
    try:
        dates = [date(*map(int, match.groups())) for match in explicit]
        if len(dates) == 1 and values == (dates[0].isoformat(),) * 2:
            # Check the surrounding source as well: a short quotation may omit "부터" or "마감".
            exact_day = explicit[0].group()
            other_date = r'부터|까지|마감|기한|또는|아니면|[~～〜–—]|\d+\s*(?:월|일)|\d{4}[-./]\d'
            if all(not re.search(other_date, line.replace(exact_day, '', 1)) for line in matching):
                return values
            return None
        if not _RANGE.search(quote):
            return None
        if len(dates) == 1:
            end = _SHARED_YEAR_END.match(quote, explicit[0].end())
            if end is None or re.search(r'\d+\s*월\s*\d+\s*일', quote[end.end():]):
                return None
            dates.append(date(dates[0].year, int(end[1]), int(end[2])))
        return values if tuple(day.isoformat() for day in dates) == values else None
    except ValueError:
        return None


def auto_period_grounded(proposal, originals, *, memo='', reference=None):
    """Allow only a single literal period, without a competing temporal claim."""
    schedule = proposal.get('schedule') or {}
    if proposal['date_status'] != 'none' or set(schedule) != set(_PERIOD):
        return False
    quote = schedule['period_evidence']
    if _RELATIVE_WEEK.search(quote) or _verified_period(schedule, proposal['title'], originals, reference, None) is None:
        return False
    dates = list(_DATE.finditer(quote))
    if not dates and reference is not None and relative_dates.resolve_period(quote, reference):
        # A year-less range or day (12.21~12.23, 12.28 하루만): the whole quotation is the one temporal mention.
        dates, end, quote = [re.match(r'', quote)], len(quote), quote
    elif len(dates) == 2:
        separator = _AUTO_SEPARATOR.fullmatch(quote[dates[0].end():dates[1].start()])
        end = dates[1].end()
        if not separator or (separator[0].strip() == '부터' and not quote[end:].lstrip().startswith('까지')):
            return False
    elif len(dates) == 1:
        end = dates[0].end()
        if schedule['period_start'] != schedule['period_end']:
            shared = _SHARED_YEAR_END.match(quote, end)
            if not shared or ('부터' in shared[0] and not quote[shared.end():].lstrip().startswith('까지')):
                return False
            end = shared.end()
    else:
        return False
    # Check the full retained material, including qualifiers beyond the model's quote.
    mention = quote[dates[0].start():end]
    normalized = [_flat(line) for original in originals for line in original.splitlines()]
    if any(_REVOKED.search(line) or _AUTO_CONFLICT.search(line) for line in normalized):
        return False
    lines = [line for line in normalized if not _AUTO_HEADER.match(line)]
    if sum(line.count(mention) for line in lines) != 1:
        return False
    # A user memo can require review, while grounding still comes from retained source text.
    lines.append(_flat(memo))
    residual = '\n'.join(line.replace(mention, '', 1) for line in lines)
    return not (_REVOKED.search(residual) or _AUTO_CONFLICT.search(residual) or _RELATIVE_WEEK.search(residual)
                or _DATE.search(residual) or _CALENDAR_CUE.search(residual) or _AUTO_OTHER_TIMING.search(residual))


def _has(db, name):
    return db.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?', (name,)).fetchone() is not None


def source_reference_day(stamp):
    from .desktop_timing import KST

    try:
        parsed = datetime.fromisoformat(stamp.replace('Z', '+00:00')) if stamp else None
        return parsed.astimezone(KST).date() if parsed and parsed.tzinfo else None
    except (ValueError, OverflowError):
        return None


def store_proposal_schedules(store, db, source_id, rows, originals):
    from .desktop_timing import read_workday_calendar

    row = db.execute('SELECT created_utc,memo FROM ai_registration_requests WHERE id=?', (source_id,)).fetchone()
    reference = source_reference_day(row['created_utc']) if row else None
    sources = (*originals, row['memo']) if row and row['memo'] else originals
    calendar = read_workday_calendar(store)
    records = []
    for position, (title, schedule) in enumerate(rows):
        if not schedule:
            continue
        if 'period_evidence' in schedule:
            dates = _verified_period(schedule, title, sources, reference, calendar)
            if dates:
                schedule = dict(schedule, period_start=dates[0], period_end=dates[1])
                schedule = _verified_time(schedule, sources)
            else:
                schedule = {key: value for key, value in schedule.items() if key in _RECOMMENDED}
        else:
            schedule = {key: value for key, value in schedule.items() if key not in _TIME}
        if schedule:
            records.append((source_id, position, *(schedule.get(field) for field in _FIELDS)))
    if not records:
        return
    db.execute(f'''CREATE TABLE IF NOT EXISTS ai_registration_schedules (
        request_id INTEGER NOT NULL, position INTEGER NOT NULL, {_COLUMNS}, PRIMARY KEY(request_id,position),
        FOREIGN KEY(request_id,position) REFERENCES ai_registration_items(request_id,position) ON DELETE CASCADE)''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS discard_proposal_schedule_quotes AFTER INSERT ON ai_deleted_sources
        BEGIN UPDATE ai_registration_schedules SET period_evidence=NULL WHERE request_id=NEW.request_id; END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS redact_extracted_proposal_schedule_quotes AFTER UPDATE OF input ON ai_registration_requests
        WHEN NEW.input='[원본 미보관 · 추출 결과만 저장]' AND NEW.state IN ('approved','dismissed')
        BEGIN UPDATE ai_registration_schedules SET period_evidence=NULL WHERE request_id=NEW.id; END''')
    _ensure_time_columns(db, 'ai_registration_schedules')
    db.executemany(f'INSERT INTO ai_registration_schedules VALUES (?,?,{",".join("?" * len(_FIELDS))})', records)


def _verified_time(schedule, sources):
    """Keep an event time only when its quotation is in the source; the app reads the clock itself."""
    quote = _flat(schedule.get('start_time_evidence') or '')
    clock = relative_dates.clock_from_quote(quote) if quote else None
    if clock and any(quote in _flat(text) for text in sources if text):
        return dict(schedule, start_time=clock)
    return {key: value for key, value in schedule.items() if key not in _TIME}


def read_proposal_schedules(db, source_id, proposals):
    if not proposals or not _has(db, 'ai_registration_schedules'):
        return
    for row in db.execute('SELECT * FROM ai_registration_schedules WHERE request_id=?', (source_id,)):
        index = row['position']
        if type(index) is not int or not 0 <= index < len(proposals):
            raise ValueError('AI 권장 일정에 연결된 업무 제안을 확인하세요.')
        values = {field: row[field] for field in _FIELDS if field in row.keys() and row[field] is not None}
        if row['period_evidence'] is None:
            values = {field: value for field, value in values.items() if field in _RECOMMENDED}
        if schedule := normalize_schedule(values or None):
            proposal = proposals[index]
            proposal['schedule'] = schedule
            evidence = schedule.get('period_evidence', '')
            if schedule.get('period_end') and _RELATIVE_WEEK.search(evidence):
                if proposal['date_status'] == 'none' or (
                    proposal['date_status'] == 'inferred' and _flat(proposal['date_evidence']) in _flat(evidence)
                ):
                    proposal.update(due_date=schedule['period_end'], date_status='inferred', date_evidence=evidence)


def adopt_schedule(db, task_id, source_id, proposal, actual_due):
    if not (schedule := proposal.get('schedule')):
        return
    # An external deadline takes precedence over a proposed processing target.
    schedule = dict(schedule)
    if actual_due:
        schedule.pop('recommended_finish', None)
        if schedule.get('recommended_start', '') > actual_due:
            schedule.pop('recommended_start', None)
    if not schedule:
        return
    db.execute(f'''CREATE TABLE IF NOT EXISTS task_recommendations (
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        source_id INTEGER REFERENCES ai_registration_requests(id), {_COLUMNS})''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS discard_task_schedule_quotes AFTER INSERT ON ai_deleted_sources
        BEGIN UPDATE task_recommendations SET period_evidence=NULL,source_id=NULL WHERE source_id=NEW.request_id; END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS redact_extracted_task_schedule_quotes AFTER UPDATE OF input ON ai_registration_requests
        WHEN NEW.input='[원본 미보관 · 추출 결과만 저장]' AND NEW.state IN ('approved','dismissed')
        BEGIN UPDATE task_recommendations SET period_evidence=NULL,source_id=NULL WHERE source_id=NEW.id; END''')
    _ensure_time_columns(db, 'task_recommendations')
    updates = ','.join(f'{field}=excluded.{field}' for field in ('source_id', *_FIELDS))
    db.execute(f'''INSERT INTO task_recommendations VALUES (?,?,{",".join("?" * len(_FIELDS))})
        ON CONFLICT(task_id) DO UPDATE SET {updates}''', (task_id, source_id, *(schedule.get(field) for field in _FIELDS)))


def auto_schedule_unchanged(db, task_id, source_id, position):
    expected = db.execute(f'SELECT {_select(db, "ai_registration_schedules")} FROM ai_registration_schedules '
                          'WHERE request_id=? AND position=?',
                          (source_id, position)).fetchone() if _has(db, 'ai_registration_schedules') else None
    actual = db.execute(f'SELECT source_id,{_select(db, "task_recommendations")} FROM task_recommendations WHERE task_id=?',
                        (task_id,)).fetchone() if _has(db, 'task_recommendations') else None
    if expected is None:
        return actual is None
    # Extraction-only retention clears both quotes and the recommendation's source key.
    origin = source_id if expected['period_evidence'] else None
    return actual is not None and tuple(actual) == (origin, *expected)


def select_task_schedule(db):
    if not _has(db, 'task_recommendations'):
        return ','.join('NULL AS ' + field for field in _FIELDS), ''
    return _select(db, 'task_recommendations', 'tr.'), ' LEFT JOIN task_recommendations tr ON tr.task_id=t.id'


def preparation_day(task, calendar):
    if nominal := task.get('recommended_start'):
        if not task.get('due') or nominal <= task['due'][:10]:
            return calendar.preparation_day(date.fromisoformat(nominal))
    return None


def finish_day(task):
    return date.fromisoformat(task['recommended_finish']) if task.get('recommended_finish') and not task.get('due') else None


def schedule_labels(task, today=None):
    """Read-only schedule lines; with `today` the dates use the shared 7.2 format, otherwise ISO."""
    from .display_text import schedule_date, schedule_with_relative

    def shown(value, relative=True):
        if today is None:
            return value
        return (schedule_with_relative if relative else schedule_date)(value, today)

    if task.get('period_start') and task.get('period_end'):
        if task['period_start'] == task['period_end']:
            yield f"일정 {shown(task['period_start'], False)}" + (f" {task['start_time']}" if task.get('start_time') else "")
        else:
            yield f"기간 {shown(task['period_start'], False)} ~ {shown(task['period_end'], False)}"
    due = task.get('due')
    if task.get('recommended_start') and (not due or task['recommended_start'] <= due[:10]):
        yield f"권장 착수 {shown(task['recommended_start'])}"
    if task.get('recommended_finish') and not due:
        yield f"권장 완료 {shown(task['recommended_finish'])}"


def validate_task_schedules(db):
    objects = dict(db.execute('SELECT name,type FROM sqlite_master'))
    for table, fields in _OPTIONALS.items():
        if table not in objects:
            continue
        if objects[table] != 'table' or not set(fields) <= {row[1] for row in db.execute(f'PRAGMA table_info({table})')}:
            raise ValueError('AI 권장 일정 저장 구조를 읽을 수 없습니다.')
        present = [field for field in _FIELDS if field in _columns(db, table)]
        for row in db.execute(f'SELECT {",".join(present)} FROM {table}'):
            values = {field: value for field, value in zip(present, row) if value is not None}
            if not values.get('period_evidence') and all(key in values for key in _PERIOD[:2]):
                values['period_evidence'] = '보존된 기간'
            normalize_schedule(values or None)
