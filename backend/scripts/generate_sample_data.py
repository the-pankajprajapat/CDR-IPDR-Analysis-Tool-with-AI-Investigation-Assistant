"""
Synthetic demo-data generator for the CDR / IPDR Analysis Tool.

ALL DATA PRODUCED HERE IS FICTITIOUS. Names, phone numbers, IMEIs, IMSIs and IP
sessions are randomly generated for development / hackathon demo use only.

Produces (in ../../sample_data by default):
  * cdr_operatorA_airtel_style_S1.csv   - "Target No / B Party / Call Type IN-OUT" layout
  * cdr_operatorB_jio_style_S2.csv      - "Calling / Called party, MOC/MTC" layout, 91-prefixed numbers
  * cdr_operatorC_vi_style_S3.xlsx      - Excel with title rows, HH:MM:SS durations, inline lat/long
  * ipdr_operatorB_sessions.csv         - CGNAT public IP / port sessions
  * cell_towers.csv                     - Cell-site list with coordinates
  * case_brief.md                       - Short case brief with suspect numbers

Deterministic (fixed random seed) so tests and demos are reproducible.
"""
from __future__ import annotations

import csv
import os
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from openpyxl import Workbook

SEED = 20260314
rnd = random.Random(SEED)

OUT_DIR = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..", "sample_data")

START = datetime(2026, 3, 1)
END = datetime(2026, 3, 20, 23, 59, 59)
INCIDENT = datetime(2026, 3, 14, 23, 30)

# ---------------------------------------------------------------------------
# Cell sites (Jaipur region + Ajmer-road escape route). Each site has a cell
# per operator; coordinates are offset slightly per operator.
# ---------------------------------------------------------------------------
SITES = {
    "JOHARI": ("Johari Bazaar, Walled City, Jaipur", 26.9196, 75.8270),
    "BAPU": ("Bapu Bazaar, Jaipur", 26.9170, 75.8180),
    "RAJAPARK": ("Raja Park, Jaipur", 26.8990, 75.8300),
    "CSCHEME": ("C-Scheme, Jaipur", 26.9050, 75.8040),
    "MANSAROVAR": ("Mansarovar Sector 7, Jaipur", 26.8530, 75.7650),
    "JHOTWARA": ("Jhotwara Industrial Area, Jaipur", 26.9520, 75.7400),
    "SANGANER": ("Sanganer, Jaipur", 26.8200, 75.7900),
    "MALVIYA": ("Malviya Nagar, Jaipur", 26.8540, 75.8150),
    "VAISHALI": ("Vaishali Nagar, Jaipur", 26.9110, 75.7430),
    "SODALA": ("Sodala, Ajmer Road, Jaipur", 26.9000, 75.7800),
    "BHANKROTA": ("Bhankrota, Ajmer Road", 26.8680, 75.6620),
    "BAGRU": ("Bagru, NH-48", 26.8130, 75.5420),
    "DUDU": ("Dudu, NH-48", 26.6860, 75.2700),
    "KISHANGARH": ("Kishangarh, Ajmer", 26.5900, 74.8600),
    "AMER": ("Amer Road, Jaipur", 26.9855, 75.8513),
    "SITAPURA": ("Sitapura Industrial Area, Jaipur", 26.7800, 75.8450),
}
OPS = {"A": ("404-70", 1100, 12000), "B": ("405-871", 2200, 33000), "C": ("404-46", 3300, 52000)}
OFFSETS = {"A": (0.0, 0.0), "B": (0.0021, -0.0017), "C": (-0.0016, 0.0024)}

CELLS: dict[tuple[str, str], str] = {}
TOWER_ROWS = []
for i, (key, (addr, lat, lon)) in enumerate(SITES.items()):
    for op, (plmn, lac, ci) in OPS.items():
        cid = f"{plmn}-{lac + i}-{ci + i * 10 + 1}"
        CELLS[(op, key)] = cid
        dlat, dlon = OFFSETS[op]
        TOWER_ROWS.append([cid, round(lat + dlat, 6), round(lon + dlon, 6), addr, rnd.choice([0, 120, 240]), f"Operator {op}"])

# Deliberately leave one Operator-A cell out of the tower list -> "unknown cell" warning
MISSING_CELL = CELLS[("A", "AMER")]
TOWER_ROWS = [r for r in TOWER_ROWS if r[0] != MISSING_CELL]

# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------
S1, S2, S3 = "9829012345", "9928011223", "7014455667"
FENCE = "9001122334"      # common to S1 & S2 (receiver of stolen goods)
BIKE = "8003344556"       # common to S2 & S3 (vehicle arranger)
HANDLER = "9116677889"    # common to all three
SIGNAL = "8890011223"     # short "missed-call" signalling to S1 & S3
OTHER_SUB = "9414000001"  # unrelated IPDR subscriber sharing CGNAT IP


def rand_number(prefixes=("98", "99", "97", "96", "94", "93", "88", "87", "70", "63", "62")):
    return rnd.choice(prefixes) + "".join(str(rnd.randint(0, 9)) for _ in range(8))


@dataclass
class Event:
    ts: datetime
    other: str
    direction: str  # IN / OUT
    service: str    # VOICE / SMS
    duration: int
    site_first: str
    site_last: str
    imei: str
    imsi: str
    scripted: bool = True


@dataclass
class Subject:
    number: str
    op: str
    home: str
    work: str
    imei: str
    imsi: str
    benign: list = field(default_factory=list)
    events: list = field(default_factory=list)

    def add(self, ts, other, direction, service="VOICE", duration=None, site=None, site_last=None, imei=None, imsi=None,
            scripted=True):
        if duration is None:
            duration = 0 if service == "SMS" else rnd.randint(15, 420)
        site = site or self.site_at(ts)
        self.events.append(Event(ts, other, direction, service, duration, site, site_last or site,
                                 imei or self.imei_at(ts), imsi or self.imsi_at(ts), scripted))

    # overridable hooks
    def site_at(self, ts):
        return self.work if 10 <= ts.hour < 18 and ts.weekday() < 6 else self.home

    def imei_at(self, ts):
        return self.imei

    def imsi_at(self, ts):
        return self.imsi


SMS_SENDERS = ["AX-HDFCBK", "JM-JIOINF", "VM-AIRTEL", "AD-SWIGGY", "BZ-PAYTMB"]


def baseline(sub: Subject, per_day=(9, 16)):
    day = START
    while day <= END:
        for _ in range(rnd.randint(*per_day)):
            hour = rnd.choices(range(24), weights=[1, 0, 0, 0, 0, 1, 2, 4, 6, 8, 9, 9, 8, 8, 8, 8, 9, 9, 9, 8, 6, 4, 2, 1])[0]
            ts = day + timedelta(hours=hour, minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))
            if rnd.random() < 0.12:
                sub.add(ts, rnd.choice(SMS_SENDERS), "IN", "SMS", scripted=False)
                continue
            other = rnd.choices(sub.benign, weights=[max(1, 12 - i) for i in range(len(sub.benign))])[0]
            service = "SMS" if rnd.random() < 0.15 else "VOICE"
            sub.add(ts, other, rnd.choice(["IN", "OUT"]), service, scripted=False)
        day += timedelta(days=1)


def at(d, h, m, s=0):
    return datetime(2026, 3, d, h, m, s)


# --- S1 Ravi (Operator A) -----------------------------------------------------
class S1Sub(Subject):
    OLD_IMEI, NEW_IMEI = "356789104512345", "861234567890123"

    def imei_at(self, ts):
        return self.OLD_IMEI if ts < at(15, 9, 0) else self.NEW_IMEI


s1 = S1Sub(S1, "A", "MANSAROVAR", "CSCHEME", S1Sub.OLD_IMEI, "404700123456789",
           benign=[rand_number() for _ in range(14)])

# --- S2 Imran (Operator B) ----------------------------------------------------
class S2Sub(Subject):
    OLD_IMSI, NEW_IMSI = "405871012345678", "405871098765432"

    def imsi_at(self, ts):
        return self.OLD_IMSI if ts < at(16, 12, 0) else self.NEW_IMSI


s2 = S2Sub(S2, "B", "JHOTWARA", "VAISHALI", "352099001761481", S2Sub.OLD_IMSI,
           benign=[rand_number() for _ in range(12)])

# --- S3 Deepak (Operator C) ---------------------------------------------------
class S3Sub(Subject):
    def imei_at(self, ts):
        # S3 starts using S1's old handset after the incident
        return "867530012345678" if ts < at(16, 8, 0) else S1Sub.OLD_IMEI


s3 = S3Sub(S3, "C", "SANGANER", "SITAPURA", "867530012345678", "404460055512345",
           benign=[rand_number() for _ in range(11)])

for s in (s1, s2, s3):
    baseline(s)

# a benign number shared by S1 and S3 (e.g. a local tea stall) - low-significance common contact
shared_benign = s1.benign[3]
s3.benign.append(shared_benign)
for d in (3, 7, 11, 18):
    s3.add(at(d, 13, rnd.randint(0, 59)), shared_benign, "OUT")


def pair_call(a: Subject, b: Subject, ts, duration=None, site_a=None, site_b=None, service="VOICE"):
    """a calls b - creates mirrored events in both CDRs."""
    duration = duration if duration is not None else (0 if service == "SMS" else rnd.randint(20, 300))
    a.add(ts, b.number, "OUT", service, duration, site_a)
    b.add(ts + timedelta(seconds=rnd.randint(0, 2)), a.number, "IN", service, duration, site_b)


# Regular suspect-suspect communication across the period
for d in range(1, 21):
    if rnd.random() < 0.55:
        pair_call(s1, s2, at(d, rnd.randint(11, 20), rnd.randint(0, 59)))
    if rnd.random() < 0.4:
        pair_call(s2, s3, at(d, rnd.randint(12, 21), rnd.randint(0, 59)))
    if rnd.random() < 0.3:
        pair_call(s3, s1, at(d, rnd.randint(10, 19), rnd.randint(0, 59)))

# Handler talks to all three, mostly late night (night-activity pattern)
for d in (2, 5, 8, 10, 12, 13, 14):
    for s in (s1, s2, s3):
        if rnd.random() < 0.8 or d in (13, 14):
            ts = at(d, rnd.choice([22, 23]) if d != 14 else 20, rnd.randint(0, 59))
            s.add(ts, HANDLER, rnd.choice(["IN", "OUT"]), "VOICE", rnd.randint(60, 600), s.home)
    if d >= 12:
        s2.add(at(d, 0, rnd.randint(5, 50)), HANDLER, "OUT", "VOICE", rnd.randint(120, 500), s2.home)

# Fence: S1 & S2
for d in (4, 9, 13):
    s1.add(at(d, 16, rnd.randint(0, 59)), FENCE, "OUT")
    s2.add(at(d, 17, rnd.randint(0, 59)), FENCE, "IN")
# Bike arranger: S2 & S3
for d in (6, 11, 13, 14):
    s2.add(at(d, 18, rnd.randint(0, 59)), BIKE, "OUT")
    s3.add(at(d, 19, rnd.randint(0, 59)), BIKE, "IN")

# Missed-call signalling (very short calls) to S1 and S3 before the incident
for d in (12, 13, 14):
    for _ in range(4):
        h = rnd.randint(18, 22 if d != 14 else 20)
        s3.add(at(d, h, rnd.randint(0, 59)), SIGNAL, "IN", "VOICE", rnd.randint(0, 6))
        s1.add(at(d, h, rnd.randint(0, 59)), SIGNAL, "IN", "VOICE", rnd.randint(0, 6))

# Recon visits: S1 and S3 both near Johari Bazaar in the afternoons of 10th & 12th
for d in (10, 12):
    for k in range(3):
        ts = at(d, 15, 10 + k * 15)
        s1.add(ts, rnd.choice(s1.benign), "OUT", site="JOHARI")
        s3.add(ts + timedelta(minutes=4), rnd.choice(s3.benign), "IN", site="JOHARI" if k != 1 else "BAPU")

# Incident night 14th March - frequent calls, all three at Johari Bazaar
for k, mm in enumerate([5, 22, 41, 58]):
    pair_call(s1, s2, at(14, 21, mm), rnd.randint(30, 200), "MANSAROVAR" if k < 2 else "RAJAPARK", "JHOTWARA")
for mm in (40, 47, 55):
    pair_call(s1, s3, at(14, 22, mm), rnd.randint(20, 90), "JOHARI", "JOHARI")
    pair_call(s2, s1, at(14, 22, mm + 2), rnd.randint(20, 90), "JOHARI", "JOHARI")
for mm in (5, 18, 29, 36, 41, 44, 47):
    pair_call(s1, s2, at(14, 23, mm), rnd.randint(4, 25), "JOHARI", "BAPU")
    pair_call(s3, s1, at(14, 23, mm + 1), rnd.randint(4, 25), "JOHARI", "JOHARI")
# Escape route for S1 (towers towards Ajmer) + calls to fence and handler
route = [(15, 0, 12, "SODALA", HANDLER), (15, 0, 40, "BHANKROTA", S2), (15, 1, 10, "BAGRU", HANDLER),
         (15, 1, 34, "BAGRU", FENCE), (15, 2, 15, "DUDU", S3), (15, 2, 52, "KISHANGARH", FENCE),
         (15, 3, 21, "KISHANGARH", HANDLER)]
for d, h, m, site, other in route:
    s1.add(at(d, h, m), other, "OUT", "VOICE", rnd.randint(30, 240), site, site)
    if other == S2:
        s2.add(at(d, h, m, 1), S1, "IN", "VOICE", 75, "JHOTWARA")
    if other == S3:
        s3.add(at(d, h, m, 1), S1, "IN", "VOICE", 64, "SANGANER")

# Remove S1 baseline events in the "switched-off" window 15th 03:30 - 09:00
s1.events = [e for e in s1.events if not (at(15, 3, 30) < e.ts < at(15, 9, 0))]
# Keep the incident night clean: drop random background events while the suspects are on the move
s1.events = [e for e in s1.events if e.scripted or not (at(14, 21, 30) <= e.ts <= at(15, 9, 0))]
for s_ in (s2, s3):
    s_.events = [e for e in s_.events if e.scripted or not (at(14, 22, 15) <= e.ts <= at(15, 0, 20))]
# S1 visits Amer on 7th March (its Operator-A cell is missing from the tower list -> "unknown cell" warning)
for k in range(3):
    s1.add(at(7, 13, 5 + k * 20), rnd.choice(s1.benign), rnd.choice(["IN", "OUT"]), site="AMER")

# ---------------------------------------------------------------------------
# Writers for each operator format
# ---------------------------------------------------------------------------
os.makedirs(OUT_DIR, exist_ok=True)


def fmt_hms(sec):
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def write_operator_a(sub: Subject, path):
    header = ["Target No", "Call Type", "TOC", "B Party No", "LRN No", "LRN TSP-LSA", "Date", "Time", "Dur(s)",
              "First Cell ID", "First Cell ID Address", "Last Cell ID", "Last Cell ID Address", "IMEI", "IMSI",
              "Roaming Nw", "SMS Centre"]
    rows = []
    for e in sorted(sub.events, key=lambda e: e.ts):
        if e.service == "SMS":
            ctype = "SMT" if e.direction == "IN" else "SMO"
        else:
            ctype = e.direction
        fc, lc = CELLS[("A", e.site_first)], CELLS[("A", e.site_last)]
        rows.append([sub.number, ctype, "Mobile", e.other, "", "", e.ts.strftime("%d/%m/%Y"), e.ts.strftime("%H:%M:%S"),
                     e.duration, fc, SITES[e.site_first][0], lc, SITES[e.site_last][0], e.imei, e.imsi, "",
                     "919849087001" if e.service == "SMS" else ""])
    # data-quality issues for the validation report
    rows[25][6] = "32/03/2026"                 # invalid date
    rows[60][3] = ""                           # missing B party
    rows.insert(101, list(rows[100]))          # exact duplicate row
    rows[140][8] = ""                          # missing duration
    rows[141][8] = "-12"                       # negative duration
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def write_operator_b(sub: Subject, path):
    header = ["Calling Party Telephone Number", "Called Party Telephone Number", "Call Forwarding", "Call Termination",
              "Call Date", "Call Time", "Call Duration", "First Cell Global Id", "Last Cell Global Id", "IMEI", "IMSI",
              "Call Type", "Roaming Circle"]
    rows = []
    for e in sorted(sub.events, key=lambda e: e.ts):
        own, other = "91" + sub.number, (("91" + e.other) if e.other.isdigit() else e.other)
        calling, called = (own, other) if e.direction == "OUT" else (other, own)
        if e.service == "SMS":
            ctype = "SMS-MO" if e.direction == "OUT" else "SMS-MT"
        else:
            ctype = "MOC" if e.direction == "OUT" else "MTC"
        rows.append([calling, called, "", "", e.ts.strftime("%d-%m-%Y"), e.ts.strftime("%H:%M:%S"), e.duration,
                     CELLS[("B", e.site_first)], CELLS[("B", e.site_last)], e.imei, e.imsi, ctype, "RAJASTHAN"])
    rows[33][9] = "N/A"                    # missing IMEI
    rows[77][1 if rows[77][0].endswith(sub.number) else 0] = "99280abc"  # malformed number
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def write_operator_c(sub: Subject, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "CDR"
    ws.append(["OPERATOR C - SUBSCRIBER CALL DETAIL RECORD (SYNTHETIC)"])
    ws.append([f"MSISDN: {sub.number}", "Period: 01-Mar-2026 to 20-Mar-2026"])
    ws.append(["Generated for: Demo / Hackathon use only"])
    ws.append([])
    ws.append(["MSISDN", "OTHER PARTY", "CALL DIRECTION", "START DATE TIME", "DURATION (HH:MM:SS)", "CELL ID",
               "SITE ADDRESS", "LAT", "LONG", "HANDSET IMEI", "SIM IMSI", "SERVICE"])
    rows = []
    for e in sorted(sub.events, key=lambda e: e.ts):
        _, lat, lon = SITES[e.site_first]
        dlat, dlon = OFFSETS["C"]
        rows.append([sub.number, e.other, "Incoming" if e.direction == "IN" else "Outgoing",
                     e.ts.strftime("%Y-%m-%d %H:%M:%S"), fmt_hms(e.duration), CELLS[("C", e.site_first)],
                     SITES[e.site_first][0], round(lat + dlat, 6), round(lon + dlon, 6), e.imei, e.imsi,
                     "SMS" if e.service == "SMS" else "Voice"])
    rows[50][3] = ""   # missing timestamp
    for r in rows:
        ws.append(r)
    wb.save(path)


write_operator_a(s1, os.path.join(OUT_DIR, "cdr_operatorA_airtel_style_S1.csv"))
write_operator_b(s2, os.path.join(OUT_DIR, "cdr_operatorB_jio_style_S2.csv"))
write_operator_c(s3, os.path.join(OUT_DIR, "cdr_operatorC_vi_style_S3.xlsx"))

with open(os.path.join(OUT_DIR, "cell_towers.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["Cell ID", "Latitude", "Longitude", "Site Address", "Azimuth", "Operator"])
    w.writerows(TOWER_ROWS)

# ---------------------------------------------------------------------------
# IPDR (Operator B) - CGNAT sessions
# ---------------------------------------------------------------------------
DESTS = [
    ("157.240.16.52", 443), ("157.240.16.52", 5222), ("149.154.167.51", 443), ("149.154.167.91", 443),
    ("142.250.183.14", 443), ("172.217.166.110", 443), ("13.235.42.10", 443), ("104.16.85.20", 443),
    ("31.13.79.35", 443), ("91.108.56.130", 443), ("8.8.8.8", 53), ("52.66.10.12", 80),
]
PUBLIC_IPS = ["49.36.128.77", "49.36.128.78", "49.36.131.12", "106.66.20.5"]

ipdr_rows = []


def session(msisdn, imsi, imei, private_ip, start, dur_s, dest, port=None, public_ip=None, cell_site=None):
    public_ip = public_ip or rnd.choice(PUBLIC_IPS)
    port = port or rnd.randint(1024, 65000)
    end = start + timedelta(seconds=dur_s)
    up = rnd.randint(2_000, 900_000)
    down = up * rnd.randint(2, 30)
    cell = CELLS[("B", cell_site or "JHOTWARA")]
    ipdr_rows.append([msisdn, imsi, imei, private_ip, public_ip, port, dest[0], dest[1],
                      start.strftime("%d/%m/%Y %H:%M:%S"), end.strftime("%d/%m/%Y %H:%M:%S"), up, down, cell, "jionet"])


s2_priv = "100.72.14.9"
day = at(8, 0, 0)
while day <= END:
    for _ in range(rnd.randint(12, 22)):
        st = day + timedelta(hours=rnd.randint(7, 23), minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))
        dest = rnd.choices(DESTS, weights=[6, 3, 5, 3, 4, 3, 2, 2, 2, 2, 2, 1])[0]
        imsi = S2Sub.OLD_IMSI if st < at(16, 12, 0) else S2Sub.NEW_IMSI
        session("91" + S2, imsi, s2.imei, s2_priv, st, rnd.randint(30, 1800), dest,
                cell_site=s2.site_at(st))
    day += timedelta(days=1)

# Telegram burst on incident night
for k in range(10):
    st = at(14, 22, 0) + timedelta(minutes=k * 9)
    session("91" + S2, S2Sub.OLD_IMSI, s2.imei, s2_priv, st, rnd.randint(60, 400), ("149.154.167.51", 443),
            cell_site="JOHARI" if k > 4 else "JHOTWARA")
# VPN usage after the incident (WireGuard port)
for k in range(6):
    st = at(15, 11, 0) + timedelta(hours=k * 5)
    session("91" + S2, S2Sub.OLD_IMSI, s2.imei, s2_priv, st, rnd.randint(600, 3600), ("185.213.154.68", 51820))

# The key session: extortion e-mail sent at 2026-03-15 10:12:33 from 49.36.128.77:40123
session("91" + S2, S2Sub.OLD_IMSI, s2.imei, s2_priv, at(15, 10, 9, 2), 540, ("142.250.183.14", 443),
        port=40123, public_ip="49.36.128.77")
# Unrelated subscribers on the same CGNAT IP at the same time (different ports)
session("91" + OTHER_SUB, "405871077700011", "490154203237518", "100.72.90.33", at(15, 10, 1, 40), 1500,
        ("157.240.16.52", 443), port=40518, public_ip="49.36.128.77", cell_site="CSCHEME")
session("919414000002", "405871077700022", "353918058122987", "100.72.90.41", at(15, 10, 11, 5), 300,
        ("172.217.166.110", 443), port=39877, public_ip="49.36.128.77", cell_site="MALVIYA")
# Background traffic from other subscribers
others = [("91" + OTHER_SUB, "405871077700011", "490154203237518", "100.72.90.33"),
          ("919414000002", "405871077700022", "353918058122987", "100.72.90.41"),
          ("919414000003", "405871077700033", "359881030314356", "100.72.91.7")]
for _ in range(160):
    m, imsi, imei, priv = rnd.choice(others)
    st = at(rnd.randint(8, 20), rnd.randint(6, 23), rnd.randint(0, 59), rnd.randint(0, 59))
    session(m, imsi, imei, priv, st, rnd.randint(30, 2400), rnd.choice(DESTS),
            cell_site=rnd.choice(["CSCHEME", "MALVIYA", "RAJAPARK", "VAISHALI"]))

ipdr_rows.sort(key=lambda r: datetime.strptime(r[8], "%d/%m/%Y %H:%M:%S"))
with open(os.path.join(OUT_DIR, "ipdr_operatorB_sessions.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["MSISDN", "IMSI", "IMEI", "PRIVATE IP", "PUBLIC IP", "PUBLIC PORT", "DESTINATION IP",
                "DESTINATION PORT", "SESSION START", "SESSION END", "UPLINK VOLUME(BYTES)",
                "DOWNLINK VOLUME(BYTES)", "CELL ID", "APN"])
    w.writerows(ipdr_rows)

BRIEF = f"""# Case Brief (SYNTHETIC - for demo only)

**Case:** FIR 112/2026 - Jewellery shop robbery, Johari Bazaar, Jaipur
**Incident:** 14 March 2026, approx. 23:30 - 23:50 hrs
**Follow-up:** An extortion e-mail was sent to the shop owner on 15 March 2026 at 10:12:33 IST.
The e-mail provider reported the sender's public IP **49.36.128.77**, source port **40123**.

## Suspects

| Label | Name (fictitious) | Mobile number | Operator / CDR format |
|-------|-------------------|---------------|------------------------|
| S1 | Ravi Meena   | {S1} | Operator A (Airtel-style CSV) |
| S2 | Imran Khan   | {S2} | Operator B (Jio-style CSV) + IPDR |
| S3 | Deepak Saini | {S3} | Operator C (Vi-style Excel) |

## Files supplied
* `cdr_operatorA_airtel_style_S1.csv` - CDR of S1
* `cdr_operatorB_jio_style_S2.csv` - CDR of S2
* `cdr_operatorC_vi_style_S3.xlsx` - CDR of S3 (title rows above the header)
* `ipdr_operatorB_sessions.csv` - IPDR (CGNAT public IP/port sessions) from Operator B
* `cell_towers.csv` - Cell-site list with coordinates

## Points to examine
1. Common numbers between the suspects and the strength of their links.
2. Movement of the suspects on the night of 14/15 March (tower timeline).
3. Any handset (IMEI) or SIM change after the incident.
4. Which subscriber was using 49.36.128.77:40123 at 10:12:33 on 15 March.
5. Night-time communication and unusual contact patterns.

*All names, numbers, device identifiers and IP sessions are fictitious and generated by a script.*
"""
with open(os.path.join(OUT_DIR, "case_brief.md"), "w", encoding="utf-8") as f:
    f.write(BRIEF)

print(f"Sample data written to {os.path.abspath(OUT_DIR)}")
for s in (s1, s2, s3):
    print(f"  {s.number}: {len(s.events)} events")
print(f"  IPDR sessions: {len(ipdr_rows)}; towers: {len(TOWER_ROWS)}")


# ---------------------------------------------------------------------------
# Tower dumps (SYNTHETIC). Generated last with a separate RNG so the files above
# stay identical. Dump 1 = crime-scene cell (Operator A, Johari Bazaar) in the
# LEA-portal layout with a metadata block; dump 2 = escape-route cell (Operator A,
# Kishangarh) in a plain layout. S1's rows are taken from his own CDR events, so
# the dump and the CDR agree. LOOKOUT is unknown to all CDRs but appears in both
# dumps and calls FENCE (a contact of S1 & S2) from the scene.
# ---------------------------------------------------------------------------
td_rnd = random.Random(SEED + 7)
LOOKOUT = "9636201457"
LOOKOUT_IMEI = "359871045566778"


def td_number():
    return td_rnd.choice(("98", "99", "97", "96", "94", "93", "88", "87", "70", "63", "62", "78")) + \
        "".join(str(td_rnd.randint(0, 9)) for _ in range(8))


def td_imei():
    return "35" + "".join(str(td_rnd.randint(0, 9)) for _ in range(13))


def build_dump(site, t0, t1, background, extra):
    cell = CELLS[("A", site)]
    rows = []
    for e in s1.events:
        if t0 <= e.ts <= t1 and e.site_first == site:
            rows.append((e.ts, S1, e.other, e.direction, e.service, e.duration, e.imei, e.imsi))
    span = int((t1 - t0).total_seconds())
    people = [(td_number(), td_imei(), "40470" + "".join(str(td_rnd.randint(0, 9)) for _ in range(10))) for _ in range(background)]
    # one handset used with two SIMs on site (noise the analyst should be able to see)
    people.append((td_number(), people[0][1], "40470" + "".join(str(td_rnd.randint(0, 9)) for _ in range(10))))
    for num, imei, imsi in people + extra:
        for _ in range(td_rnd.randint(1, 4)):
            ts = t0 + timedelta(seconds=td_rnd.randint(0, span))
            if td_rnd.random() < 0.25:
                rows.append((ts, num, td_rnd.choice(SMS_SENDERS), "IN", "SMS", 0, imei, imsi))
            else:
                rows.append((ts, num, td_number(), td_rnd.choice(["IN", "OUT"]), "VOICE", td_rnd.randint(8, 400), imei, imsi))
    return cell, sorted(rows, key=lambda r: r[0])


LOOKOUT_P = (LOOKOUT, LOOKOUT_IMEI, "404701234509876")
cell1, dump1 = build_dump("JOHARI", at(14, 22, 30), at(15, 0, 30), 140, [LOOKOUT_P])
for mm in (52, 26):  # lookout calls the fence from the scene
    dump1.append((at(14, 23 if mm == 26 else 22, mm), LOOKOUT, FENCE, "OUT", "VOICE", td_rnd.randint(20, 70), LOOKOUT_IMEI, LOOKOUT_P[2]))
dump1.append((at(14, 23, 49), LOOKOUT, s1.benign[2], "OUT", "VOICE", 31, LOOKOUT_IMEI, LOOKOUT_P[2]))
dump1.sort(key=lambda r: r[0])
addr1 = SITES["JOHARI"][0]
with open(os.path.join(OUT_DIR, "tower_dump_johari_bazaar_operatorA.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["Ticket Number :", "TD-2026-0315-0042"])
    w.writerow(["Input Value :", cell1])
    w.writerow(["Input Type :", "CELL ID"])
    w.writerow(["Date Range :", "14/03/2026 22:30:00 - 15/03/2026 00:30:00"])
    w.writerow(["Total Records :", len(dump1)])
    w.writerow(["Report Generated At :", "15/03/2026 11:05:12"])
    w.writerow(["SYNTHETIC DEMO DATA - not real subscribers"])
    w.writerow([])
    w.writerow(["Target / A Party Number", "Call Type (In/Out)", "B Party Number", "Call Date", "Call Time", "Call Duration",
                "First BTS Location-Address", "First Cell ID", "Last BTS Location-Address", "Last Cell ID",
                "Service Type (Voice/SMS)", "IMEI", "IMSI", "Roaming Circle Name"])
    for ts, a, b, d, svc, dur, imei, imsi in dump1:
        w.writerow(["'91" + a, d.lower() if td_rnd.random() < 0.5 else d, "'" + (("91" + b) if b.isdigit() else b),
                    ts.strftime("%d/%m/%Y"), ts.strftime("%H:%M:%S"), dur if svc == "VOICE" else "", addr1, "'" + cell1,
                    addr1, "'" + cell1, "Voice" if svc == "VOICE" else "A2P" if not b.isdigit() else "P2P",
                    "'" + imei, "'" + imsi, "RJ"])
    w.writerow(["Disclaimer : This is system generated synthetic demo data."])

# Escape-route dump: a few background numbers also seen at the scene (highway traffic noise)
carry = [(r[1], r[6], r[7]) for r in dump1 if r[1] not in (S1, LOOKOUT)][:3]
cell2, dump2 = build_dump("KISHANGARH", at(15, 2, 30), at(15, 3, 45), 70, [LOOKOUT_P] + carry)
with open(os.path.join(OUT_DIR, "tower_dump_kishangarh_operatorA.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["A PARTY", "B PARTY", "CALL TYPE", "DATE TIME", "DURATION", "CELL ID", "IMEI", "IMSI", "SERVICE"])
    for ts, a, b, d, svc, dur, imei, imsi in dump2:
        w.writerow([a, b, "MO" if d == "OUT" else "MT", ts.strftime("%d-%m-%Y %H:%M:%S"), dur, cell2, imei, imsi, svc])
print("tower dumps:", len(dump1), len(dump2))
