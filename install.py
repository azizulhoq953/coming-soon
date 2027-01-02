#!/usr/bin/env python3
"""Sets up the BipHip app links on this nginx server.

Run:  sudo python3 install.py

Copies the files, adds one include line to the server blocks of the BipHip
domains, tests the config and reloads nginx. If the test fails, everything is
put back as it was. Safe to run again.
"""
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SNIPPETS = '/etc/nginx/snippets'
FILES = {
    'biphip-open.html': '/var/www/biphip-links/biphip-open.html',
    'apple-app-site-association': '/var/www/biphip-links/.well-known/apple-app-site-association',
    'assetlinks.json': '/var/www/biphip-links/.well-known/assetlinks.json',
    'biphip_links.conf': '/etc/nginx/conf.d/biphip_links.conf',
    'biphip_open_app.conf': SNIPPETS + '/biphip_open_app.conf',
    'biphip_apple.conf': SNIPPETS + '/biphip_apple.conf',
}
DOMAINS = {
    'biphip.com': 'biphip_open_app.conf',
    'prod-api.biphip.com': 'biphip_open_app.conf',
    'api.biphip.com': 'biphip_apple.conf',
}
BACKUP = '/var/backups/biphip-links-' + time.strftime('%Y%m%d-%H%M%S') + '-%d' % os.getpid()
TOKEN = re.compile(r'''\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\$\{|\\.|[^\s{};])+''', re.S)


def nginx(*args):
    return subprocess.run(['nginx', *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)


def server_blocks(text):
    """Yields (names, position after server_name, block text) for each server block."""
    stack, words = [], []
    for match in TOKEN.finditer(text):
        token = match.group()
        if token.isspace() or token.startswith('#'):
            continue
        if token == '{':
            stack.append({'kind': words[0] if words else '', 'names': [], 'at': None, 'start': match.end()})
            words = []
        elif token == '}':
            if stack:
                block = stack.pop()
                if block['kind'] == 'server' and block['at']:
                    yield block['names'], block['at'], text[block['start']:match.start()]
            words = []
        elif token == ';':
            if stack and stack[-1]['kind'] == 'server' and words and words[0] == 'server_name':
                stack[-1]['names'] += [w.strip('"\'') for w in words[1:]]
                stack[-1]['at'] = match.end()
            words = []
        else:
            words.append(token)


def main():
    if os.geteuid() != 0:
        sys.exit('Run with sudo: sudo python3 install.py')
    if not shutil.which('nginx'):
        sys.exit('nginx was not found on this server. Nothing was changed.')
    current = nginx('-T')
    if current.returncode != 0:
        sys.exit('The current nginx config already has an error. Nothing was changed.\n' + current.stderr)

    # Work out every change before writing anything.
    changes, found = {}, set()
    paths = re.findall(r'^# configuration file (.+):$', current.stdout, re.M)
    for path in dict.fromkeys(os.path.realpath(p) for p in paths):
        with open(path, encoding='utf-8', errors='surrogateescape', newline='') as f:
            text = f.read()
        inserts = []
        for names, at, body in server_blocks(text):
            domains = [d for d in DOMAINS if d in names]
            if not domains:
                continue
            found.update(domains)
            if re.search(r'^\s*include\s+\S*/biphip_(open_app|apple)\.conf;', body, re.M):
                continue
            inserts.append((at, '\n    include %s/%s;' % (SNIPPETS, DOMAINS[domains[0]])))
        for at, line in sorted(inserts, reverse=True):
            text = text[:at] + line + text[at:]
        if inserts:
            changes[path] = text
    if not found:
        sys.exit('No BipHip domain was found in the nginx config of this server. Nothing was changed.')

    for name, target in FILES.items():
        with open(os.path.join(HERE, name), encoding='utf-8') as f:
            changes[target] = f.read()

    # Back up, write, test. Undo everything on any problem.
    os.makedirs(BACKUP)
    existed = {path: os.path.exists(path) for path in changes}
    for path in changes:
        if existed[path]:
            copy = BACKUP + path
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            shutil.copy2(path, copy)

    def undo():
        for path, was_there in existed.items():
            if was_there:
                shutil.copy2(BACKUP + path, path)
            elif os.path.exists(path):
                os.remove(path)

    try:
        for path, text in changes.items():
            if not os.path.isdir(os.path.dirname(path)):
                os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
                f.write(text)
            if path in FILES.values():
                os.chmod(path, 0o644)
        for folder in ('/var/www/biphip-links', '/var/www/biphip-links/.well-known'):
            os.chmod(folder, 0o755)
        test = nginx('-t')
        error = test.stderr if test.returncode != 0 else ''
    except OSError as e:
        error = str(e)
    if error:
        undo()
        sys.exit('FAILED. Everything was put back and nginx was not reloaded.\n' + error)

    reload = nginx('-s', 'reload')
    if reload.returncode != 0:
        undo()
        sys.exit('FAILED to reload nginx. Everything was put back.\n' + reload.stderr)

    print('DONE. nginx was reloaded.')
    print('Set up here: ' + ', '.join(d for d in DOMAINS if d in found))
    missing = [d for d in DOMAINS if d not in found]
    if missing:
        print('NOT on this server: %s. Run install.py on the server of these domains too.' % ', '.join(missing))
    print('Backup of the old files: ' + BACKUP)


if __name__ == '__main__':
    main()
