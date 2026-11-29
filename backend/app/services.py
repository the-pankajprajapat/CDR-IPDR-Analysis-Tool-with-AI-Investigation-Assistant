"""App / service usage indicators for IPDR destination IPs and ports.

These are *indicators only*: shared CDN / cloud IPs can host many services,
so every classification carries a confidence level and must be verified.
Ranges below are well-known public allocations of the respective providers.
"""
from __future__ import annotations

import ipaddress
from functools import lru_cache

IP_RANGES = [
    ("157.240.0.0/16", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("31.13.64.0/18", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("129.134.0.0/16", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("149.154.160.0/20", "Telegram", "high"),
    ("91.108.0.0/16", "Telegram", "high"),
    ("95.161.64.0/20", "Telegram", "high"),
    ("142.250.0.0/15", "Google services (Gmail / YouTube / Search)", "medium"),
    ("172.217.0.0/16", "Google services (Gmail / YouTube / Search)", "medium"),
    ("216.58.192.0/19", "Google services (Gmail / YouTube / Search)", "medium"),
    ("8.8.8.0/24", "Google Public DNS", "high"),
    ("13.232.0.0/14", "Amazon AWS (Mumbai) - hosted app/service", "low"),
    ("52.66.0.0/16", "Amazon AWS (Mumbai) - hosted app/service", "low"),
    ("104.16.0.0/13", "Cloudflare CDN - hosted website/app", "low"),
    ("17.0.0.0/8", "Apple services (iMessage / FaceTime / iCloud)", "medium"),
    ("20.0.0.0/11", "Microsoft services", "low"),
    ("185.213.154.0/24", "VPN provider exit node", "medium"),
    # more Meta / Google / CDN allocations seen in Indian IPDRs
    ("57.144.0.0/14", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("163.70.128.0/17", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("102.132.96.0/20", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("185.60.216.0/22", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("74.125.0.0/16", "Google services (Gmail / YouTube / Search)", "medium"),
    ("173.194.0.0/16", "Google services (Gmail / YouTube / Search)", "medium"),
    ("64.233.160.0/19", "Google services (Gmail / YouTube / Search)", "medium"),
    ("108.177.0.0/17", "Google services (Gmail / YouTube / Search)", "medium"),
    ("8.8.4.0/24", "Google Public DNS", "high"),
    ("1.1.1.0/24", "Cloudflare DNS", "high"),
    ("23.32.0.0/11", "Akamai CDN - hosted website/app", "low"),
    ("96.16.0.0/15", "Akamai CDN - hosted website/app", "low"),
    ("2.16.0.0/13", "Akamai CDN - hosted website/app", "low"),
    ("43.204.0.0/15", "Amazon AWS (Mumbai) - hosted app/service", "low"),
    ("3.6.0.0/15", "Amazon AWS (Mumbai) - hosted app/service", "low"),
    # IPv6
    ("2a03:2880::/32", "WhatsApp / Facebook / Instagram (Meta)", "medium"),
    ("2404:6800::/32", "Google services (Gmail / YouTube / Search)", "medium"),
    ("2607:f8b0::/32", "Google services (Gmail / YouTube / Search)", "medium"),
    ("2a00:1450::/32", "Google services (Gmail / YouTube / Search)", "medium"),
    ("2001:4860::/32", "Google services (Gmail / YouTube / Search)", "medium"),
    ("2001:67c:4e8::/48", "Telegram", "high"),
    ("2001:b28:f23d::/48", "Telegram", "high"),
    ("2001:b28:f23f::/48", "Telegram", "high"),
    ("2a0a:f280::/32", "Telegram", "high"),
    ("2620:149::/32", "Apple services (iMessage / FaceTime / iCloud)", "medium"),
    ("2403:300::/32", "Apple services (iMessage / FaceTime / iCloud)", "medium"),
    ("2606:4700::/32", "Cloudflare CDN - hosted website/app", "low"),
    ("2600:1400::/24", "Akamai CDN - hosted website/app", "low"),
    ("2a02:26f0::/29", "Akamai CDN - hosted website/app", "low"),
    ("2600:1f00::/24", "Amazon AWS - hosted app/service", "low"),
    ("2603:1000::/24", "Microsoft services", "low"),
]
_NETS = [(ipaddress.ip_network(n), label, conf) for n, label, conf in IP_RANGES]

PORT_HINTS = {
    53: ("DNS lookup", "high"),
    80: ("Web browsing (HTTP)", "medium"),
    443: ("Encrypted web / app traffic (HTTPS)", "low"),
    5222: ("XMPP messaging (WhatsApp / chat apps)", "medium"),
    5223: ("Push notifications / chat (Apple / WhatsApp)", "medium"),
    3478: ("VoIP / video call (STUN/TURN)", "medium"),
    3479: ("VoIP / video call (STUN/TURN)", "medium"),
    3480: ("VoIP / video call (STUN/TURN)", "medium"),
    1194: ("VPN (OpenVPN)", "high"),
    51820: ("VPN (WireGuard)", "high"),
    500: ("VPN (IPSec IKE)", "medium"),
    4500: ("VPN (IPSec NAT-T)", "medium"),
    1723: ("VPN (PPTP)", "high"),
    9001: ("Tor relay (possible)", "medium"),
    25: ("E-mail (SMTP)", "medium"),
    465: ("E-mail (SMTPS)", "medium"),
    587: ("E-mail submission (SMTP)", "medium"),
    993: ("E-mail (IMAPS)", "medium"),
}


@lru_cache(maxsize=65536)
def classify(dest_ip: str | None, dest_port: int | None) -> str:
    """Return a short service label."""
    label = None
    if dest_port in (51820, 1194, 1723, 500, 4500):
        return PORT_HINTS[dest_port][0]
    if dest_ip:
        try:
            ip = ipaddress.ip_address(dest_ip)
            for net, lbl, _ in _NETS:
                if ip in net:
                    label = lbl
                    break
        except ValueError:
            pass
    if label:
        if dest_port in (3478, 3479, 3480):
            return label + " - VoIP call"
        return label
    if dest_port in PORT_HINTS:
        return PORT_HINTS[dest_port][0]
    return "Unclassified"


def confidence(dest_ip: str | None, dest_port: int | None) -> str:
    if dest_port in (51820, 1194, 1723):
        return "high"
    if dest_ip:
        try:
            ip = ipaddress.ip_address(dest_ip)
            for net, _, conf in _NETS:
                if ip in net:
                    return conf
        except ValueError:
            pass
    if dest_port in PORT_HINTS:
        return PORT_HINTS[dest_port][1]
    return "none"
