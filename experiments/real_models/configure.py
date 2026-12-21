#!/usr/bin/env python3
"""Store research-only API keys outside the manuscript tree with private permissions."""
import argparse
import getpass
import json
import os
from pathlib import Path
import stat
import tempfile
from urllib.parse import urlsplit

KEY_PATH = Path.home() / ".config/hios-research/api-keys.json"
ENV_NAMES = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def read_saved():
    if not KEY_PATH.exists():
        return {}
    info = KEY_PATH.lstat()
    if stat.S_ISLNK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("Research key file must be owned by you, not a symlink, and mode 600")
    return json.loads(KEY_PATH.read_text())


OFFICIAL_BASES = {'openai': 'https://api.openai.com/v1', 'anthropic': 'https://api.anthropic.com/v1'}


def normalize_base(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Use an HTTPS API base URL without credentials, query parameters or a fragment')
    return url.rstrip('/')


def saved_endpoint(provider):
    entry = read_saved().get(provider)
    if isinstance(entry, dict):
        return entry.get('base_url')
    return OFFICIAL_BASES[provider] if isinstance(entry, str) else None


def get_key(provider, base_url=None):
    entry = read_saved().get(provider)
    if isinstance(entry, dict):
        if base_url is not None and (not entry.get('base_url') or normalize_base(entry['base_url']) != normalize_base(base_url)):
            raise RuntimeError('The saved key is not bound to this endpoint; confirm the gateway API URL first')
        return entry.get('api_key')
    value = os.environ.get(ENV_NAMES[provider]) or entry
    if value and base_url is not None and normalize_base(base_url) != OFFICIAL_BASES[provider]:
        raise RuntimeError('Bind this key explicitly to the gateway endpoint before use')
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["openai", "anthropic", "both"], default="both")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--base-url", help="Confirmed API base URL for the selected provider(s)")
    parser.add_argument("--bind-only", action="store_true", help="Bind existing keys to an endpoint without changing their values")
    args = parser.parse_args()
    selected = list(ENV_NAMES) if args.provider == "both" else [args.provider]
    if args.status:
        for name in selected:
            state = 'configured; endpoint bound' if get_key(name) and saved_endpoint(name) else 'configured; endpoint pending' if get_key(name) else 'not configured'
            print(name + ': ' + state)
        return
    saved = read_saved()
    changed = False
    if args.bind_only and not args.base_url:
        parser.error('--bind-only requires --base-url')
    print("Keys are entered privately and saved outside the project. Enter leaves a provider unchanged.")
    for name in selected:
        current = saved.get(name)
        value = (current.get('api_key') if isinstance(current, dict) else current) if args.bind_only else getpass.getpass(name + " API key: ").strip()
        if value:
            if any(c.isspace() for c in value):
                raise SystemExit("A key must not contain whitespace; no changes saved")
            base = normalize_base(args.base_url) if args.base_url else saved_endpoint(name)
            saved[name] = {'api_key': value, 'base_url': base}
            changed = True
    if not changed:
        print("No keys changed.")
        return
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(KEY_PATH.parent, 0o700)
    fd, temporary = tempfile.mkstemp(prefix=".keys-", dir=KEY_PATH.parent)
    try:
        with os.fdopen(fd, "w") as target:
            os.fchmod(target.fileno(), 0o600)
            json.dump(saved, target)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, KEY_PATH)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()
    print("Saved private research credentials. Key values are not printed or included in research artifacts.")


if __name__ == "__main__":
    main()
