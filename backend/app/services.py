"""App / service usage indicators for IPDR destination IPs and ports.

These are *indicators only*: shared CDN / cloud IPs can host many services,
so every classification carries a confidence level and must be verified.
Ranges below are well-known public allocations of the respective providers.
"""
from __future__ import annotations

import ipaddress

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
