# encoding: utf-8


'''
author: Taehong Kim
email: peppy0510@hotmail.com
'''


import bisect
import sqlite3
import time

import claudelogin
import gitstats
import usagedata
import usageindex


SESSION_ACTIVE = 2 * 60
SESSION_WAITING = 15 * 60
SESSION_DAYS = 7
TREND_DAYS = 400
HEAT_DAYS = 7
CALENDAR_WEEKS = 22
HOURLY_DAYS = 30
TOP_MODELS = 4

LOCAL_DAY = "date(ts / 1000, 'unixepoch', 'localtime')"
LOCAL_HOUR = "CAST(strftime('%H', ts / 1000, 'unixepoch', 'localtime') AS INTEGER)"
TOKENS = 'input + output + cache_write + cache_read'

AGENT_NAMES = {'claude': 'Claude', 'codex': 'Codex', 'antigravity': 'Antigravity'}

CLAUDE_LIMITS_TTL = 5 * 60
claude_limits = {}

SHARE_DAYS = 14
# a limit reading can lag the call that moved it by one poll
SHARE_GRACE = 10 * 60
# a longer gap between readings may hide use here and elsewhere at once
SHARE_GAP = 20 * 60
# percent points the rate must stand on before it splits long gaps
SHARE_MIN_POINTS = 3
# expected points carried to later readings, for rounding and lag
SHARE_SLACK = 1.5
SAME_RESET = 120


def get_claude_limits(index, account, fresh):
    now = time.time()
    key = claudelogin.get_key('claude_limits', account)
    held = claude_limits.get(account)
    if fresh or held is None or now - held['at'] > CLAUDE_LIMITS_TTL:
        value, error, profile = usagedata.get_limits(account)
        held = claude_limits[account] = {'at': now, 'value': value, 'error': error,
                                         'profile': profile}
        if value is not None:
            index.add_limits(claudelogin.get_key('claude', account), now, [
                (limit['name'], limit['percent'], now + limit['remains'])
                for limit in value if limit['remains'] is not None])
            index.set_meta(key, {'at': now, 'profile': profile, 'limits': [
                dict(limit, resets_at=None if limit['remains'] is None else now + limit['remains'])
                for limit in value]})
    if held['value'] is not None:
        spent = now - held['at']
        return [dict(limit, remains=None if limit['remains'] is None else
                     max(0, limit['remains'] - spent))
                for limit in held['value']], None, held['profile']

    status = {'error': held['error'] or 'offline', 'age': None}
    stored = index.get_meta(key)
    if not stored:
        return None, status, None
    status['age'] = now - stored['at']
    limits = []
    for limit in stored['limits']:
        limit = dict(limit, stale=True)
        resets_at = limit.pop('resets_at', None)
        if resets_at is None:
            limit['remains'] = None
        elif resets_at <= now:
            limit.update(percent=0, remains=None, idle='window reset · waiting for fresh data')
        else:
            limit['remains'] = resets_at - now
        limits.append(limit)
    return limits, status, stored.get('profile')


def get_claude_accounts(index, options, fresh):
    if 'claude' not in options['agents']:
        return []
    accounts = []
    for account in claudelogin.get_accounts():
        limits, status, profile = get_claude_limits(index, account, fresh)
        profile = profile or {}
        item = {'provider': 'claude', 'account': account, 'limits': limits, 'status': status,
                'id': profile.get('id'), 'name': profile.get('name'),
                'email': profile.get('email'),
                'plan': profile.get('plan') or usagedata.get_plan_name(account), 'twin': None}
        twin = next((other for other in accounts if item['id'] and other['id'] == item['id'] and
                     other['twin'] is None), None)
        if twin and twin['account'] == claudelogin.MAIN and twin['status'] and not status:
            # Claude Code's own sign-in fails, so the working one shows the limits
            twin['twin'] = account
        elif twin and (twin['account'] == claudelogin.MAIN or (status and twin['status'])):
            item['twin'] = twin['account']
        elif twin:
            # added twice: the newer sign-in stays while it works
            spare = item if status else twin
            claudelogin.remove_account(spare['account'])
            forget_account(index, spare['account'])
            if spare is item:
                continue
            accounts.remove(twin)
        accounts.append(item)
    return accounts


def get_other_accounts(index, options):
    accounts = []
    if 'codex' in options['agents']:
        name, email = usagedata.get_codex_account()
        stored = index.get_meta('codex_limits') or {}
        kind = usageindex.as_text(usageindex.as_dict(stored.get('limits')).get('plan_type'))
        accounts.append({'provider': 'codex', 'account': 'codex', 'name': name, 'email': email,
                         'plan': kind.replace('_', ' ').title()})
    if 'antigravity' in options['agents']:
        accounts.append({'provider': 'antigravity', 'account': 'antigravity', 'name': None,
                         'email': usagedata.get_antigravity_account(), 'plan': None})
    return [dict(item, status=None, twin=None) for item in accounts]


def forget_account(index, account):
    claude_limits.pop(account, None)
    usagedata.profiles.pop(account, None)
    index.forget_account(account)


def get_short_names(accounts):
    emails = [item['email'] or '' for item in accounts]
    names = [email.split('@')[0] for email in emails]
    if len(set(names)) < len(names):
        names = emails
    # one address can belong to two organizations
    return [f'{name or "Claude"} {order + 1}' if not name or names.count(name) > 1 else name
            for order, name in enumerate(names)]


codex_resets = {'at': 0, 'value': None}


def get_codex_resets(index, options, fresh):
    if 'codex' not in options['agents']:
        return None
    now = time.time()
    if fresh or now - codex_resets['at'] > CLAUDE_LIMITS_TTL:
        codex_resets['value'] = usagedata.get_codex_resets()
        codex_resets['at'] = now
        if codex_resets['value'] is not None:
            index.set_meta('codex_resets', {'at': now, 'credits': codex_resets['value']})
    credits = codex_resets['value']
    stale = credits is None
    if stale:
        credits = (index.get_meta('codex_resets') or {}).get('credits')
        if credits is None:
            return None
    credits = [credit for credit in credits if not credit['expires'] or credit['expires'] > now]
    return {'credits': credits, 'stale': stale}


def get_day(offset=0):
    return time.strftime('%Y-%m-%d', time.localtime(time.time() - offset * 86400))


def get_midnight(day):
    return int(time.mktime(time.strptime(day, '%Y-%m-%d')) * 1000)


def get_local(days):
    # same days as SQLite's per-row localtime, far cheaper, while no DST change is in range
    now = time.time()
    offsets = {time.localtime(now - offset * 86400).tm_gmtoff for offset in range(-1, days + 2)}
    if len(offsets) != 1:
        return LOCAL_DAY, LOCAL_HOUR
    offset = offsets.pop()
    return (f"date(ts / 1000 + {int(offset)}, 'unixepoch')",
            f"CAST(strftime('%H', ts / 1000 + {int(offset)}, 'unixepoch') AS INTEGER)")


def get_filter(options, column_prefix=''):
    agents = [name for name in options['agents'] if name != 'antigravity']
    if not agents:
        return '0', []
    sql = f'{column_prefix}provider IN ({",".join("?" * len(agents))})'
    args = list(agents)
    excluded = options.get('excluded') or []
    if excluded:
        sql += f' AND {column_prefix}project NOT IN ({",".join("?" * len(excluded))})'
        args += excluded
    return sql, args


def get_state(last_ms):
    age = time.time() - last_ms / 1000.0
    if age < SESSION_ACTIVE:
        return 'active'
    if age < SESSION_WAITING:
        return 'waiting'
    return 'idle'


def get_cache_ratio(rows):
    # Claude measures hits against cache reads and writes, the others against all input
    hit = 0
    base = 0
    for provider, fresh, written, read in rows:
        hit += read or 0
        if provider == 'claude':
            base += (read or 0) + (written or 0)
        else:
            base += (fresh or 0) + (written or 0) + (read or 0)
    return hit / float(base) if base else 0.0


def get_totals(index, where, args, since_day=None):
    extra = ''
    extra_args = []
    if since_day:
        extra = ' AND ts >= ?'
        extra_args = [get_midnight(since_day)]
    row = index.query('SELECT COALESCE(SUM(cost), 0), COALESCE(SUM(saved), 0), COUNT(*), '
                      f'COUNT(DISTINCT session) FROM entries WHERE {where}{extra}',
                      args + extra_args)[0]
    ratio_rows = index.query('SELECT provider, SUM(input), SUM(cache_write), SUM(cache_read) '
                             f'FROM entries WHERE {where}{extra} GROUP BY provider',
                             args + extra_args)
    return {'cost': row[0], 'saved': row[1], 'calls': row[2], 'sessions': row[3],
            'ratio': get_cache_ratio(ratio_rows)}


class Spend:

    def __init__(self, rows):
        self.minutes = [minute for minute, _ in rows]
        self.sums = [0.0]
        for _, cost in rows:
            self.sums.append(self.sums[-1] + cost)

    def between(self, start, end):
        low = bisect.bisect_right(self.minutes, start // 60)
        high = bisect.bisect_right(self.minutes, end // 60)
        return self.sums[high] - self.sums[low]


def get_intervals(samples, window):
    intervals = []
    last = None
    for stamp, percent, resets_at in samples:
        if last is None or abs(resets_at - last[2]) > SAME_RESET:
            begin, before = resets_at - window, 0
        else:
            begin, before = last[0], last[1]
        if stamp > begin:
            intervals.append((begin, stamp, max(0, percent - before), resets_at))
        last = (stamp, percent, resets_at)
    return intervals


def split_intervals(intervals, spend, rate):
    here = elsewhere = unclear = 0.0
    budget = 0.0
    for begin, end, rise, _ in intervals:
        if rate is None:
            busy = spend.between(begin - SHARE_GRACE, end)
            if not busy:
                elsewhere += rise
            elif end - begin <= SHARE_GAP:
                here += rise
            else:
                unclear += rise
            continue
        budget = min(budget, SHARE_SLACK) + rate * spend.between(begin, end)
        take = min(rise, budget)
        budget -= take
        here += take
        elsewhere += rise - take
    return here, elsewhere, unclear


history_cache = {}


def get_history(index, provider):
    since = int((time.time() - SHARE_DAYS * 86400) * 1000)
    try:
        key = (index.query('SELECT COUNT(*), SUM(offset) FROM files')[0],
               index.query('SELECT COUNT(*), MAX(ts) FROM limits WHERE provider = ?',
                           (provider,))[0], since // 3600000)
        cached = history_cache.get(provider)
        if cached and cached[0] == key:
            return cached[1]
        rows = index.query('SELECT name, ts, percent, resets_at FROM limits '
                           'WHERE provider = ? AND ts >= ? ORDER BY ts', (provider, since))
    except sqlite3.OperationalError:
        return None
    # the spend reaches back a window further so the oldest readings have their start
    spend = Spend(index.query('SELECT ts / 60000 AS minute, SUM(cost) FROM entries '
                              'WHERE provider = ? AND ts >= ? GROUP BY minute ORDER BY minute',
                              (provider, since - 7 * 86400000)))
    samples = {}
    for name, stamp, percent, resets_at in rows:
        samples.setdefault(name, []).append((stamp / 1000.0, percent, resets_at))
    history = {'spend': spend, 'samples': samples, 'rates': {}}
    history_cache[provider] = (key, history)
    return history


def get_rate(history, name, window):
    # percent per dollar spent here, from short gaps that are this device's alone
    if name in history['rates']:
        return history['rates'][name]
    points = cost = 0.0
    for interval in get_intervals(history['samples'].get(name, ()), window):
        begin, end, rise, _ = interval
        if end - begin <= SHARE_GAP and history['spend'].between(begin - SHARE_GRACE, end):
            points += rise
            cost += history['spend'].between(begin, end)
    rate = points / cost if points >= SHARE_MIN_POINTS and cost > 0 else None
    history['rates'][name] = rate
    return rate


def get_share(history, name, percent, reset_at, window):
    if history is None or reset_at is None or not percent:
        return None
    samples = [sample for sample in history['samples'].get(name, ())
               if abs(sample[2] - reset_at) <= SAME_RESET]
    if not samples:
        return None
    here, elsewhere, unclear = split_intervals(get_intervals(samples, window), history['spend'],
                                               get_rate(history, name, window))
    total = here + elsewhere + unclear
    if total <= 0:
        return None
    scale = min(1.0, percent / total)
    return {'here': here * scale, 'elsewhere': elsewhere * scale, 'unclear': unclear * scale}


def get_limit_groups(index, accounts):
    groups = [dict(item) for item in accounts
              if item['provider'] == 'claude' and item['twin'] is None]
    # the records do not say which account paid for a call, so only a lone one can be split
    alone = len(groups) == 1
    history = get_history(index, 'claude') if alone else None
    for group, short in zip(groups, get_short_names(groups)):
        limits = []
        for limit in group['limits'] or ():
            share = None
            if ' · ' not in limit['name'] and limit['remains'] is not None:
                share = get_share(history, limit['name'], limit['percent'],
                                  time.time() + limit['remains'], limit['window'])
            limits.append(dict(limit, provider='claude', share=share,
                               title=limit['name'] if alone else f'{short} · {limit["name"]}'))
        group['limits'] = limits
    codex = next((item for item in accounts if item['provider'] == 'codex'), None)
    if codex:
        limits = []
        stored = index.get_meta('codex_limits') or {}
        rates = usageindex.as_dict(stored.get('limits'))
        defaults = ({'window_minutes': 300}, {'window_minutes': 10080})
        # Pro plans have no 5-hour window (OpenAI pricing, 2026-10); a missing slot is no limit
        pro = usageindex.as_text(rates.get('plan_type')).startswith('pro')
        history = get_history(index, 'codex')
        for slot, default in zip(('primary', 'secondary'), defaults):
            if rates and not isinstance(rates.get(slot), dict):
                continue
            window = rates.get(slot) or default
            minutes = usageindex.as_float(window.get('window_minutes')) or \
                default['window_minutes']
            if pro and minutes < 1440:
                continue
            resets_at = usageindex.as_epoch(window.get('resets_at'))
            remains = (resets_at or 0) - time.time()
            name = 'Codex · ' + usagedata.get_window_name(minutes)
            if remains <= 0:
                limits.append({'name': name, 'percent': 0, 'severity': 'normal',
                               'remains': None, 'window': minutes * 60, 'provider': 'codex',
                               'idle': 'starts with the next request'})
                continue
            percent = int(round(usageindex.as_float(window.get('used_percent')) or 0))
            limits.append({'name': name, 'percent': percent,
                           'severity': 'normal', 'remains': remains, 'window': minutes * 60,
                           'provider': 'codex',
                           'share': get_share(history, slot, percent, resets_at, minutes * 60)})
        groups.append(dict(codex, limits=limits))
    now = time.time()
    for limit in [limit for group in groups for limit in group['limits']]:
        limit['when'] = limit.pop('idle', None) or usagedata.format_remaining(limit['remains'])
        limit['reached'] = limit['percent'] >= 100 and limit['remains'] is not None
        limit['until'] = now + limit['remains'] if limit['reached'] else None
        limit['reset_at'] = None if limit['remains'] is None else now + limit['remains']
        window = limit.get('window')
        limit['elapsed'] = None if not window or limit['remains'] is None else \
            max(0, min(100, int(round((1 - limit['remains'] / float(window)) * 100))))
    return groups


def get_tool_filter(options):
    where, args = get_filter(dict(options, excluded=[]))
    excluded = options.get('excluded') or []
    if excluded and args:
        where += (' AND session NOT IN (SELECT DISTINCT session FROM entries '
                  f'WHERE project IN ({",".join("?" * len(excluded))}))')
        args = args + list(excluded)
    return where, args


def get_daily(index, options, where, args, local):
    since = get_day(TREND_DAYS)
    rows = index.query(
        f'SELECT {local[0]} AS day, SUM(cost), SUM({TOKENS}), COUNT(*), SUM(input), SUM(output), '
        'SUM(cache_read), SUM(cache_write), SUM(reasoning) FROM entries '
        f'WHERE {where} AND ts >= ? GROUP BY day ORDER BY day',
        args + [get_midnight(since)])
    tool_where, tool_args = get_tool_filter(options)
    tools = index.query(
        f'SELECT {local[0]} AS day, category, COUNT(*), SUM(tokens) FROM tools '
        f'WHERE {tool_where} AND ts >= ? GROUP BY day, category',
        tool_args + [get_midnight(since)])
    daily = {}
    for day, cost, tokens, calls, fresh, output, read, written, thinking in rows:
        daily[day] = {'cost': cost, 'tokens': tokens, 'calls': calls,
                      'panorama': [fresh, output, read, written, thinking or 0],
                      'tools': {}}
    for day, category, count, tokens in tools:
        slot = daily.setdefault(day, {'cost': 0, 'tokens': 0, 'calls': 0,
                                      'panorama': [0, 0, 0, 0, 0], 'tools': {}})
        slot['tools'][category] = [count, tokens or 0]
    return daily


def get_activity(index, where, args, local):
    today = get_day()
    hours = index.query(
        f'SELECT {local[0]} AS day, {local[1]} AS hour, SUM({TOKENS}), SUM(cost), COUNT(*) FROM '
        f'entries WHERE {where} AND ts >= ? GROUP BY day, hour',
        args + [get_midnight(get_day(max(HOURLY_DAYS, HEAT_DAYS) - 1))])
    days = [get_day(index) for index in range(HEAT_DAYS - 1, -1, -1)]
    heat = {day: [0] * 24 for day in days}
    hourly = [[0, 0.0, 0] for _ in range(24)]
    for day, hour, tokens, cost, calls in hours:
        if day in heat:
            heat[day][hour] += tokens
        hourly[hour][0] += tokens
        hourly[hour][1] += cost
        hourly[hour][2] += calls

    weekday = int(time.strftime('%w'))
    span = CALENDAR_WEEKS * 7 - (6 - weekday)
    calendar_rows = index.query(
        f'SELECT {local[0]} AS day, SUM({TOKENS}) FROM entries WHERE {where} AND ts >= ? GROUP BY '
        'day', args + [get_midnight(get_day(span - 1))])
    calendar = dict(calendar_rows)
    calendar_days = [[get_day(offset), calendar.get(get_day(offset), 0)]
                     for offset in range(span - 1, -1, -1)]

    weeks = []
    for week in range(3, -1, -1):
        start, end = get_day(week * 7 + 6), get_day(week * 7)
        row = index.query(f'SELECT COALESCE(SUM({TOKENS}), 0), COALESCE(SUM(cost), 0), COUNT(*) '
                          f'FROM entries WHERE {where} AND ts >= ? AND ts < ?',
                          args + [get_midnight(start), get_midnight(get_day(week * 7 - 1))])[0]
        weeks.append({'from': start, 'to': end, 'tokens': row[0], 'cost': row[1],
                      'calls': row[2]})

    return {'days': days, 'heat': [heat[day] for day in days], 'today': today,
            'calendar': calendar_days, 'hourly': hourly, 'weeks': weeks}


def get_models(index, where, args):
    rows = index.query(f'SELECT model, provider, SUM(cost), SUM({TOKENS}), COUNT(*) FROM entries '
                       f"WHERE {where} AND model != '<synthetic>' GROUP BY model, provider "
                       'ORDER BY SUM(cost) DESC', args)
    top = [{'model': model, 'provider': provider, 'cost': cost, 'tokens': tokens,
            'calls': calls} for model, provider, cost, tokens, calls in rows[:TOP_MODELS]]
    rest = rows[TOP_MODELS:]
    if rest:
        top.append({'model': 'Other', 'provider': '', 'cost': sum(row[2] for row in rest),
                    'tokens': sum(row[3] for row in rest), 'calls': sum(row[4] for row in rest)})
    return top


def get_sessions(index, where, args, options):
    since = (time.time() - SESSION_DAYS * 86400) * 1000
    rows = index.query(
        'SELECT s.provider, s.session, s.cwd, s.project, s.model, s.source, s.last, '
        's.context, s.context_max, s.file FROM sessions s WHERE s.last >= ? '
        'ORDER BY s.last DESC', (since,))
    agents = options['agents']
    excluded = set(options.get('excluded') or [])
    sessions = []
    seen = set()
    for provider, session, cwd, project, model, source, last, context, context_max, path in rows:
        if provider not in agents or project in excluded or (provider, session) in seen:
            continue
        seen.add((provider, session))
        sessions.append({'provider': provider, 'session': session, 'cwd': cwd,
                         'project': project, 'model': model, 'source': source,
                         'last': last, 'state': get_state(last),
                         'context': context, 'contextMax': context_max})
    if sessions:
        keys = [item['session'] for item in sessions]
        marks = ','.join('?' * len(keys))
        totals = {row[0]: row[1:] for row in index.query(
            f'SELECT session, SUM(cost), SUM({TOKENS}), COUNT(*) FROM entries WHERE session IN '
            f'({marks}) GROUP BY session', keys)}
        tools = {}
        for session, category, count in index.query(
                f'SELECT session, category, COUNT(*) FROM tools WHERE session IN ({marks}) '
                'GROUP BY session, category', keys):
            tools.setdefault(session, {})[category] = count
        for item in sessions:
            cost, tokens, calls = totals.get(item['session'], (0, 0, 0))
            item.update({'cost': cost or 0, 'tokens': tokens or 0, 'calls': calls,
                         'tools': tools.get(item['session'], {})})

    if 'antigravity' in agents:
        for conversation, last, steps, workspaces in usageindex.read_antigravity():
            if last < since:
                continue
            folder = workspaces.split(',')[0].strip().strip('[]"')
            project = usageindex.get_project(folder.replace('file:///', ''))
            if project in excluded:
                continue
            sessions.append({'provider': 'antigravity', 'session': conversation,
                             'cwd': folder, 'project': project, 'model': '', 'source': '',
                             'last': last, 'state': get_state(last), 'context': 0,
                             'contextMax': 0, 'cost': 0, 'tokens': 0, 'calls': steps,
                             'tools': {}})
        sessions.sort(key=lambda item: -item['last'])
    return sessions


def get_code(index, options, refresh_git):
    folders = [row[0] for row in index.query('SELECT DISTINCT cwd FROM sessions WHERE provider IN '
                                             "('claude', 'codex')")]
    excluded = set(options.get('excluded') or [])
    folders = [folder for folder in folders if usageindex.get_project(folder) not in excluded]
    if refresh_git:
        repos = gitstats.collect(folders)
    else:
        cache = gitstats.load_cache()
        tops = {cache['folders'].get(folder) for folder in folders}
        repos = {top: cache['repos'][top]['days'] for top in tops
                 if top and top in cache['repos']}
    days = {}
    for repo in repos.values():
        for day, stats in repo.items():
            slot = days.setdefault(day, {'commits': 0, 'added': 0, 'removed': 0, 'paths': {}})
            slot['commits'] += stats['commits']
            slot['added'] += stats['added']
            slot['removed'] += stats['removed']
            for name, (added, removed) in stats['paths'].items():
                pair = slot['paths'].setdefault(name, [0, 0])
                pair[0] += added
                pair[1] += removed
    return days, len(repos)


# the full-table aggregates change only with newly read records, the filter or the day
aggregates = {'key': None, 'value': None}


def get_aggregates(index, options, where, args, today):
    local = get_local(TREND_DAYS)
    key = (index.query('SELECT COUNT(*), SUM(offset) FROM files')[0], where, tuple(args), today,
           local)
    if key != aggregates['key']:
        aggregates['value'] = {
            'today': get_totals(index, where, args, today),
            'all': get_totals(index, where, args),
            'daily': get_daily(index, options, where, args, local),
            'activity': get_activity(index, where, args, local),
            'models': get_models(index, where, args),
        }
        aggregates['key'] = key
    return aggregates['value']


def build(index, options, refresh_git=False, fresh_limits=False):
    where, args = get_filter(options)
    today = get_day()
    code, repos = get_code(index, options, refresh_git)
    accounts = get_claude_accounts(index, options, fresh_limits) + \
        get_other_accounts(index, options)
    groups = get_limit_groups(index, accounts)
    totals = get_aggregates(index, options, where, args, today)
    return {
        'agents': list(options['agents']),
        'claude': 'claude' in options['agents'],
        'today': totals['today'],
        'all': totals['all'],
        'accounts': accounts,
        'limit_groups': groups,
        'limits': [limit for group in groups for limit in group['limits']],
        'codex_resets': get_codex_resets(index, options, fresh_limits),
        'daily': totals['daily'],
        'code': code,
        'repos': repos,
        'activity': totals['activity'],
        'models': totals['models'],
        'sessions': get_sessions(index, where, args, options),
        'hidden': list(options.get('hidden') or []),
        'currency': options.get('currency', 'USD'),
        'rate': options.get('rate', 1.0),
        'sections': options.get('sections'),
        'wide': options.get('wide', True),
        'updated': time.time(),
    }
