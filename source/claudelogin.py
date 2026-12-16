# encoding: utf-8


'''
author: Taehong Kim
email: peppy0510@hotmail.com
'''


import json
import os
import shutil
import subprocess
import time


CREDENTIALS = os.path.join(os.path.expanduser('~'), '.claude', '.credentials.json')

# each further account signs in to a Claude Code folder of its own here
ACCOUNTS = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'PyWinAgent',
                        'accounts')
MAIN = 'claude'

# these would stand in for the folder's own sign-in
TOKEN_VARIABLES = ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN')

REFRESH_ARGS = ['-p', 'ok', '--model', 'haiku', '--strict-mcp-config',
                '--mcp-config', '{"mcpServers":{}}', '--no-session-persistence']
REFRESH_TIMEOUT = 120
REFRESH_SKEW = 5 * 60


def find_claude():
    appdata = os.environ.get('APPDATA', '')
    candidates = [
        os.path.join(appdata, 'npm', 'node_modules', '@anthropic-ai', 'claude-code', 'bin',
                     'claude.exe'),
        os.path.join(appdata, 'npm', 'claude.cmd'),
        shutil.which('claude.exe') or '',
        shutil.which('claude.cmd') or '',
        os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude.exe'),
    ]
    return next((path for path in candidates if path and os.path.exists(path)), None)


def get_folder(account):
    return os.path.join(ACCOUNTS, account)


def get_credentials(account=MAIN):
    if account == MAIN:
        return CREDENTIALS
    return os.path.join(get_folder(account), '.credentials.json')


def get_key(name, account):
    return name if account == MAIN else f'{name}:{account}'


def list_folders():
    try:
        return sorted(name for name in os.listdir(ACCOUNTS) if name.isdigit())
    except OSError:
        return []


def get_accounts():
    return [MAIN] + [name for name in list_folders() if os.path.exists(get_credentials(name))]


def create_account():
    for name in list_folders():
        if not os.path.exists(get_credentials(name)):
            return name
    name = str(int(time.time()))
    os.makedirs(get_folder(name))
    return name


def remove_account(account):
    if account in list_folders():
        shutil.rmtree(get_folder(account), ignore_errors=True)


def get_environment(account):
    if account == MAIN:
        return None
    environment = {name: value for name, value in os.environ.items()
                   if name.upper() not in TOKEN_VARIABLES}
    environment['CLAUDE_CONFIG_DIR'] = get_folder(account)
    return environment


def get_start_folder(account):
    return os.path.expanduser('~') if account == MAIN else get_folder(account)


def read_expiry(account=MAIN):
    try:
        with open(get_credentials(account), encoding='utf-8') as file:
            oauth = json.load(file)['claudeAiOauth']
    except Exception:
        return None
    if not oauth.get('refreshToken'):
        return None
    return (oauth.get('expiresAt') or 0) / 1000.0


def refresh(claude, account=MAIN):
    before = read_expiry(account)
    if before is None or before > time.time() + REFRESH_SKEW:
        return False
    # Claude Code refreshes its own token; using the refresh token here would rotate it
    command = [claude] + REFRESH_ARGS
    if claude.lower().endswith('.cmd'):
        command = [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c'] + command
    try:
        subprocess.run(command, cwd=get_start_folder(account), env=get_environment(account),
                       timeout=REFRESH_TIMEOUT, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    after = read_expiry(account)
    return after is not None and after != before and after > time.time()


def open_login(claude, account=MAIN, email=None):
    terminal = shutil.which('wt.exe') or os.path.join(
        os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'WindowsApps', 'wt.exe')
    login = [claude, 'auth', 'login'] + (['--email', email] if email else [])
    if claude.lower().endswith('.cmd'):
        login = [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/k'] + login
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # a Windows Terminal already running may not hand the environment on
        if account == MAIN and os.path.exists(terminal):
            subprocess.Popen([terminal, '-w', 'new', 'new-tab', '--title', 'Claude Code login'] +
                             login, cwd=os.path.expanduser('~'), creationflags=flags)
        else:
            subprocess.Popen(login, cwd=get_start_folder(account), env=get_environment(account),
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
    except OSError:
        return False
    return True


def sign_in(account=MAIN, email=None):
    claude = find_claude()
    if not claude:
        return 'missing'
    if refresh(claude, account):
        return 'refreshed'
    return 'login' if open_login(claude, account, email) else 'failed'
