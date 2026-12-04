"""Printable, privacy-filtered support report for SideLoader."""
import datetime
import ipaddress
import re
from . import config, store
from .installed import enrich_apps

SENSITIVE_LINE = re.compile(r'(?:^\s*\d{6,8}\s*$|(?:verification|two.?factor|2fa|code)\D{0,30}\d{6,8}|X-Apple-|X-Mme-|X-MMe-|HMAC_OUT|One-Time Password|MachineID|^Byte:|^Value\s*:|^Data\s*:|Authorization:|Bearer |session.?token|Cookie:)', re.I)
UDID = re.compile(r'(?<![A-Za-z0-9])[0-9A-Fa-f]{8}-[0-9A-Fa-f-]{12,60}(?![A-Za-z0-9])')
EMAIL = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
IP = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
IPV6_CANDIDATE = re.compile(r'(?<![0-9A-Za-z:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:%[A-Za-z0-9._-]+)?(?![0-9A-Za-z:])')


def _scrub_ipv6(match):
    value = match.group(0)
    try:
        address = ipaddress.ip_address(value.split('%', 1)[0])
    except ValueError:
        return value  # A clock time such as 19:01:43 is not an IPv6 address.
    return '[IP_ADDRESS]' if address.version == 6 else value


def scrub(line, secrets=()):
    line = str(line).strip()[:600]
    if SENSITIVE_LINE.search(line):
        return '[sensitive signing output omitted]'
    for secret in secrets:
        if secret:
            line = line.replace(secret, '[REDACTED]')
    line = EMAIL.sub('[APPLE_ID]', line)
    line = UDID.sub('[DEVICE_ID]', line)
    line = IP.sub('[IP_ADDRESS]', line)
    line = IPV6_CANDIDATE.sub(_scrub_ipv6, line)
    return line


def report(app):
    cfg = config.read()
    state = app.state()  # Includes verified install states or offline/unknown.
    secrets = (cfg.get('APPLE_PASSWORD', ''), cfg.get('APPLE_ID', ''))
    lines = [
        'SideLoader diagnostic report (sanitized)',
        'UTC: ' + datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
        'NOTE: Diagnostic errors are not proof of an installed app.',
        'Services: device_mux=' + str(state['services']['muxer']) + ', anisette=' + str(state['services']['anisette']),
        'Auto refresh: ' + str(state['config']['auto_check']),
        'Registered devices: ' + str(len(state['registered'])),
        'Signing safety: blocked=' + str(bool(state.get('signing_guard', {}).get('blocked'))) +
            ' code=' + str(state.get('signing_guard', {}).get('code', 'none')) +
            ' reason=' + str(state.get('signing_guard', {}).get('reason', 'none')),
        '', 'Device connectivity:',
    ]
    remote = state.get('remote_access') or {}
    remote_devices = {str(d.get('udid') or '').lower(): d for d in remote.get('devices') or []
                      if isinstance(d, dict)}
    for device in state.get('registered') or []:
        live = device.get('live') or {}
        connection = device.get('connection') or {}
        route = connection.get('type') or 'none'
        if connection.get('address'):
            route += ' ' + str(connection['address'])
        detail = remote_devices.get(str(device.get('udid') or '').lower()) or {}
        lines.append(scrub(
            '- device=' + str(device.get('name') or device.get('udid') or 'unknown') +
            ' listed=' + str(bool(device.get('live'))) +
            ' reachable=' + str(bool(live.get('reachable'))) +
            ' route=' + route +
            ' configured_hosts=' + str(len(detail.get('hosts') or [])) +
            ' discovered_host=' + str(detail.get('auto_host') or 'none') +
            ' answering_host=' + str(detail.get('reachable_host') or 'none') +
            ' fixed_route_in_use=' + str(bool(detail.get('via_fixed'))), secrets))
    netbird = remote.get('netbird') or {}
    lines += ['', 'NetBird: state=' + str(netbird.get('state') or 'unavailable') +
              ' management_connected=' + str(bool(netbird.get('management_connected'))) +
              ' peer_count=' + str(len(netbird.get('peers') or []))]
    for peer in netbird.get('peers') or []:
        lines.append(scrub(
            '- peer=' + str(peer.get('name') or 'unnamed') +
            ' ip=' + str(peer.get('ip') or 'none') +
            ' status=' + str(peer.get('status') or 'unknown') +
            ' connected=' + str(bool(peer.get('connected'))) +
            ' path=' + str(peer.get('connection') or 'none'), secrets))
    lines += ['', 'App inventory:']
    for entry in state['apps']:
        lines.append('- ' + scrub(entry['name'], secrets) + ' (' + scrub(entry['bundle_id'], secrets) + ')')
        for target in entry.get('targets', []):
            sign = target.get('signature', {})
            install = target.get('installation', {}).get('state', 'unknown')
            last = sign.get('last_run') or {}
            lines.append('  device=' + scrub(target['name'], secrets) + ' installed=' + install +
                         ' cached_profile_expiry=' + str(sign.get('expiry') or 'none') +
                         ' last_result=' + str(last.get('result', 'none')))
    lines += ['', 'Latest Activity/signing log (last 500 lines):']
    try:
        raw = (config.STATE / 'refresh.log').read_text(errors='replace').splitlines()[-500:]
    except OSError:
        raw = []
    if not raw:
        lines.append('(no saved Activity/signing logs)')
    for ln in raw:
        clean = scrub(ln, secrets)
        if clean != '[sensitive signing output omitted]':
            lines.append(clean)
    for job_name, job in (('Manual job', app.jobs.current), ('Automatic job', app.jobs.auto)):
        if job:
            lines += ['', job_name + ': ' + scrub(job.title, secrets)]
            for ln in job.view(0).get('lines', [])[-200:]:
                clean = scrub(ln, secrets)
                if clean != '[sensitive signing output omitted]':
                    lines.append(clean)
    if any('-80046' in ln for ln in lines):
        lines += ['', 'HINT: -80046 after 2FA is commonly a Mac-anisette / Apple app-token issue, not proof of a Wi-Fi failure.']
    return '\n'.join(lines) + '\n'
