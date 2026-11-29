import os
import shutil
import tempfile

import pytest

TMP = tempfile.mkdtemp(prefix="cdrtest_")
os.environ["CDR_DATA_DIR"] = TMP
os.environ["CDR_DB_PATH"] = os.path.join(TMP, "test.sqlite3")

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402

db.DATA_DIR = TMP
db.DB_PATH = os.environ["CDR_DB_PATH"]
db.UPLOAD_DIR = os.path.join(TMP, "uploads")
db.reset_connection()

from app.main import app  # noqa: E402

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "..", "sample_data")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
    shutil.rmtree(TMP, ignore_errors=True)


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def io_h(client):
    return login(client, "io.sharma", "Investigator@123")


@pytest.fixture(scope="module")
def case_id(client, io_h):
    r = client.post("/api/cases", json={"name": "Test case", "fir_no": "1/2026"}, headers=io_h)
    cid = r.json()["id"]
    for label, name, num in [("S1", "Ravi Meena", "9829012345"), ("S2", "Imran Khan", "+91 99280 11223"), ("S3", "Deepak Saini", "7014455667")]:
        assert client.post(f"/api/cases/{cid}/suspects", json={"label": label, "name": name, "number": num}, headers=io_h).status_code == 200
    return cid


def upload_and_import(client, h, cid, fname, **override):
    with open(os.path.join(SAMPLE, fname), "rb") as f:
        r = client.post(f"/api/cases/{cid}/upload", files={"file": (fname, f)}, headers=h)
    assert r.status_code == 200, r.text
    p = r.json()
    body = {"token": p["token"], "filename": fname, "kind": p["kind"], "mapping": p["mapping"],
            "header_row": p["header_row"], "profile": p["profile"], **override}
    r = client.post(f"/api/cases/{cid}/import", json=body, headers=h)
    assert r.status_code == 200, r.text
    return p, r.json()


def test_auth_required(client):
    assert client.get("/api/cases").status_code == 401
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401


def test_import_all_formats(client, io_h, case_id):
    p, rep = upload_and_import(client, io_h, case_id, "cell_towers.csv")
    assert p["kind"] == "tower" and rep["rows_imported"] == 47
    p, rep = upload_and_import(client, io_h, case_id, "cdr_operatorA_airtel_style_S1.csv")
    assert p["profile"].startswith("Operator A")
    assert rep["rows_rejected"] == 2
    reasons = {x["reason"] for x in rep["rejected"]}
    assert "Missing or invalid date/time" in reasons and "Missing other-party (B party) number" in reasons
    assert any(w["type"] == "duplicate" for w in rep["warnings"])
    p, rep = upload_and_import(client, io_h, case_id, "cdr_operatorB_jio_style_S2.csv")
    assert rep["targets"][0] == "9928011223"   # 91-prefixed calling/called normalised, target inferred
    p, rep = upload_and_import(client, io_h, case_id, "cdr_operatorC_vi_style_S3.xlsx")
    assert p["header_row"] == 4                 # title rows skipped
    assert rep["targets"] == ["7014455667"]
    p, rep = upload_and_import(client, io_h, case_id, "ipdr_operatorB_sessions.csv")
    assert p["kind"] == "ipdr" and rep["rows_imported"] > 300


def test_duplicate_file_rejected(client, io_h, case_id):
    with open(os.path.join(SAMPLE, "cell_towers.csv"), "rb") as f:
        p = client.post(f"/api/cases/{case_id}/upload", files={"file": ("cell_towers.csv", f)}, headers=io_h).json()
    r = client.post(f"/api/cases/{case_id}/import", json={"token": p["token"], "filename": "x.csv", "kind": "tower",
                                                          "mapping": p["mapping"], "header_row": p["header_row"]}, headers=io_h)
    assert r.status_code == 400 and "SHA-256" in r.json()["detail"]


def test_auto_mapping_without_profile(client, io_h, case_id, tmp_path):
    # a "new operator" layout with different headers and ; delimiter
    path = tmp_path / "new_operator.csv"
    path.write_text("A Party;B Party;Event Type;Call Date;Call Time;Duration (sec);Cell Global Id;IMEI Number\n"
                    "9829012345;9001122334;Outgoing;2026-03-21;10:00:00;30;404-70-1104-12041;356789104512345\n"
                    "9829012345;9001122334;Incoming;2026-03-21;11:00:00;45;404-70-1104-12041;356789104512345\n")
    with open(path, "rb") as f:
        p = client.post(f"/api/cases/{case_id}/upload", files={"file": ("new_operator.csv", f)}, headers=io_h).json()
    assert p["profile"] is None
    m = p["mapping"]
    assert m["A Party"] == "target_number" and m["B Party"] == "other_number"
    assert m["Event Type"] == "call_type" and m["Call Date"] == "date" and m["Duration (sec)"] == "duration"
    assert not p["missing_required"]


def test_analysis_endpoints(client, io_h, case_id):
    ov = client.get(f"/api/cases/{case_id}/overview", headers=io_h).json()
    assert len(ov["targets"]) == 3
    types = {h["type"] for h in ov["highlights"]}
    assert {"common", "device", "colocation"} <= types
    common = client.get(f"/api/cases/{case_id}/common", headers=io_h).json()
    nums = [c["number"] for c in common["common"]]
    assert "9116677889" in nums and common["common"][0]["targets"] == 3
    dev = client.get(f"/api/cases/{case_id}/devices", headers=io_h).json()
    assert any(s["imei"] == "356789104512345" for s in dev["shared_imei"])
    lk = client.get(f"/api/cases/{case_id}/ipdr/lookup", params={"ip": "49.36.128.77", "port": 40123,
                                                                 "ts": "2026-03-15T10:12:33"}, headers=io_h).json()
    assert [m["msisdn"] for m in lk["strong"]] == ["9928011223"]
    net = client.get(f"/api/cases/{case_id}/network", headers=io_h).json()
    assert net["nodes"] and net["edges"]
    loc = client.get(f"/api/cases/{case_id}/location", params={"target": "9829012345"}, headers=io_h).json()
    assert loc["located"] > 0 and loc["unknown_cells"]
    rec = client.get(f"/api/cases/{case_id}/records", params={"target": "9829012345", "night": True}, headers=io_h).json()
    assert rec["total"] > 0


def test_assistant_evidence_and_hindi(client, io_h, case_id):
    r = client.post(f"/api/cases/{case_id}/assistant", json={"question": "Which numbers are common between the suspects?"}, headers=io_h).json()
    assert r["supported"] and r["evidence"]
    ev = r["evidence"][0]
    assert ev["file"] and ev["row"] and ev["ts"]
    assert all(ref.startswith("E") for b in r["bullets"] for ref in b["refs"])
    r = client.post(f"/api/cases/{case_id}/assistant", json={"question": "S1 के सबसे ज्यादा संपर्क कौन हैं?"}, headers=io_h).json()
    assert r["lang"] == "hi" and r["intent"] == "top" and r["evidence"]
    r = client.post(f"/api/cases/{case_id}/assistant", json={"question": "What apps did S1 use?"}, headers=io_h).json()
    assert r["supported"] is False   # no IPDR for S1 -> clearly unsupported
    r = client.post(f"/api/cases/{case_id}/assistant", json={"question": "Calls of 9000000001"}, headers=io_h).json()
    assert r["supported"] is False and "does not appear" in r["answer"]


def test_rbac_and_findings(client, io_h, case_id):
    admin = login(client, "admin", "Admin@123")
    client.post(f"/api/cases/{case_id}/members", json={"user_id": 3}, headers=admin)
    an = login(client, "analyst", "Analyst@123")
    assert client.get(f"/api/cases/{case_id}/overview", headers=an).status_code == 200
    assert client.post("/api/cases", json={"name": "nope"}, headers=an).status_code == 403
    fid = client.post(f"/api/cases/{case_id}/findings", json={"statement": "S1 and S2 co-located at Johari Bazaar",
                                                              "evidence": [{"kind": "cdr", "id": 1, "file": "f.csv", "row": 2}]},
                      headers=an).json()["id"]
    assert client.patch(f"/api/cases/{case_id}/findings/{fid}", json={"status": "verified", "note": "ok"}, headers=an).status_code == 403
    assert client.patch(f"/api/cases/{case_id}/findings/{fid}", json={"status": "verified", "note": ""}, headers=io_h).status_code == 400
    assert client.patch(f"/api/cases/{case_id}/findings/{fid}", json={"status": "verified", "note": "Checked rows 215-230"}, headers=io_h).status_code == 200
    log = client.get("/api/audit", headers=admin).json()
    actions = {x["action"] for x in log}
    assert {"assistant_query", "file_import", "finding_verified", "login"} <= actions
    assert client.get("/api/audit", headers=io_h).status_code == 403


def test_reports(client, io_h, case_id):
    r = client.get(f"/api/cases/{case_id}/report.pdf", headers=io_h)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    r = client.get(f"/api/cases/{case_id}/report.xlsx", headers=io_h)
    assert r.status_code == 200 and r.content[:2] == b"PK"


LEA_CSV = (
    "Ticket Number :,TKT-0001\n"
    "Input Value :,'919900011122\n"
    "Date Range :,01/09/2026 - 02/09/2026\n"
    "Total Records :,5\n"
    "Subscriber Name :,SYNTHETIC PERSON\n"
    "\n"
    "Target / A Party Number,Call Type (In/Out),Type of Connection,B Party Number,LRN Called No,Call Date,Call Time,"
    "Call Duration,First BTS Location-Address,First Cell ID,Last Cell ID,SMS Center Number,Service Type (Voice/SMS),IMEI,IMSI,"
    "Roaming Circle Name\n"
    "'919900011122,out,PREPAID,'919900033344,'1234,01/09/2026,10:00:00,65,Test Road Jaipur,'40586838A9H56,'40586838A9H56,,Voice,"
    "'866179602982907,'404701234567890,RJ\n"
    "'919900011122,IN,PREPAID,'AX-EBILLS-T,,01/09/2026,11:00:00,,Test Road Jaipur,'40586838A9H56,'40586838A9H56,"
    "'917000012345,A2P,'866179602982907,'404701234567890,RJ\n"
    "'919900011122,in,PREPAID,'AD-549876-S,,01/09/2026,12:00:00,,,,,'917000012345,A2P,'866179602982907,'404701234567890,RJ\n"
    "'919900011122,OUT,PREPAID,'919900033344,,02/09/2026,09:30:00,,Test Road Jaipur,'40586838A9H56,'40586838A9H56,"
    "'917000012345,P2P,'866179602982907,'404701234567890,RJ\n"
    "'919900011122,IN,PREPAID,'919900055566,,02/09/2026,23:15:00,120,Test Road Jaipur,'40586838A9H56,'40586838A9H56,,Voice,"
    "'866179602982907,'404701234567890,RJ\n"
    "Disclaimer : This is system generated data\n"
)


def test_lea_portal_format(client, io_h, tmp_path):
    cid = client.post("/api/cases", json={"name": "LEA format"}, headers=io_h).json()["id"]
    path = tmp_path / "LEA_test_9900011122.csv"
    path.write_text(LEA_CSV)
    with open(path, "rb") as f:
        p = client.post(f"/api/cases/{cid}/upload", files={"file": (path.name, f)}, headers=io_h).json()
    assert p["kind"] == "cdr" and p["profile"].startswith("LEA portal")
    assert p["file_info"]["input_type"] == "MSISDN" and p["file_info"]["total_records"] == 5
    assert "LRN Called No" not in p["mapping"] and "SMS Center Number" not in p["mapping"]
    body = {"token": p["token"], "filename": path.name, "kind": p["kind"], "mapping": p["mapping"], "header_row": p["header_row"],
            "profile": p["profile"]}
    rep = client.post(f"/api/cases/{cid}/import", json=body, headers=io_h).json()
    assert rep["rows_total"] == 5 and rep["rows_imported"] == 5 and rep["rows_rejected"] == 0   # footer is not a data row
    assert rep["targets"] == ["9900011122"]
    types = {w["type"] for w in rep["warnings"]}
    assert "footer_lines" in types and "non_standard_number" in types and "record_count_mismatch" not in types
    assert "missing_duration" not in types                      # SMS rows have no duration by design
    rows = client.get(f"/api/cases/{cid}/records", params={"page_size": 10}, headers=io_h).json()["rows"]
    assert {r["service"] for r in rows} == {"VOICE", "SMS"}
    assert {r["cell_first"] for r in rows if r["cell_first"]} == {"40586838A9H56"}   # apostrophe stripped
    assert {r["other"] for r in rows if not r["other_valid"]} == {"AX-EBILLS-T", "AD-549876-S"}


def test_tower_dump(client, io_h, case_id):
    for f in ("tower_dump_johari_bazaar_operatorA.csv", "tower_dump_kishangarh_operatorA.csv"):
        p, rep = upload_and_import(client, io_h, case_id, f)
        assert p["kind"] == "towerdump" and rep["rows_rejected"] == 0 and rep["dump"]["unique_numbers"] > 50
    td = client.get(f"/api/cases/{case_id}/towerdump", headers=io_h).json()
    assert len(td["dumps"]) == 2
    multi = {m["number"] for m in td["multi_dump"]}
    assert {"9829012345", "9636201457"} <= multi            # S1 and the synthetic "lookout" are on both sites
    links = {l["number"]: {x["type"] for x in l["reasons"]} for l in td["case_links"]}
    assert "suspect" in links["9829012345"] and "called_contact" in links["9636201457"]
    ev = td["case_links"][0]["evidence"][0]
    assert ev["kind"] == "tdump" and ev["file"].startswith("tower_dump") and ev["row"] > 9
    r = client.post(f"/api/cases/{case_id}/assistant", json={"question": "Which numbers appear in multiple tower dumps?"},
                    headers=io_h).json()
    assert r["intent"] == "towerdump" and r["supported"] and r["evidence"]
    r = client.post(f"/api/cases/{case_id}/assistant", json={"question": "Was 9000000001 present at the scene?"}, headers=io_h).json()
    assert "does not appear" in r["bullets"][0]["text"]
    recs = client.get(f"/api/cases/{case_id}/records", params={"kind": "tdump", "target": "9636201457"}, headers=io_h).json()
    assert recs["total"] >= 4


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    old = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(old)
    conn.executescript("CREATE TABLE cases (id INTEGER PRIMARY KEY);"
                       "CREATE TABLE files (id INTEGER PRIMARY KEY, case_id INTEGER REFERENCES cases(id) ON DELETE CASCADE, "
                       "kind TEXT NOT NULL CHECK (kind IN ('cdr','ipdr','tower')));"
                       "INSERT INTO cases VALUES (1); INSERT INTO files VALUES (1, 1, 'cdr');")
    conn.commit()
    db._migrate(conn)
    conn.execute("INSERT INTO files VALUES (2, 1, 'towerdump')")
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    conn.close()


def test_quick_import_dashboard_and_edit(client, io_h, tmp_path):
    cid = client.post("/api/cases", json={"name": "Quick"}, headers=io_h).json()["id"]
    path = tmp_path / "LEA_quick_9900011122.csv"
    path.write_text(LEA_CSV.replace("Subscriber Name :,SYNTHETIC PERSON", "Subscriber Name :,'test person'"))
    with open(path, "rb") as f:
        r = client.post(f"/api/cases/{cid}/quick-import", files={"file": (path.name, f)}, headers=io_h).json()
    assert r["status"] == "imported" and r["report"]["rows_imported"] == 5
    assert r["new_suspects"] == [{"label": "S1", "name": "Test Person", "number": "9900011122"}]
    # same file again -> clear error, nothing imported
    with open(path, "rb") as f:
        r = client.post(f"/api/cases/{cid}/quick-import", files={"file": (path.name, f)}, headers=io_h).json()
    assert r["status"] == "error" and "SHA-256" in r["message"]
    # unrecognisable columns -> kept for review
    odd = tmp_path / "odd.csv"
    odd.write_text("foo,bar\n1,2\n3,4\n")
    with open(odd, "rb") as f:
        r = client.post(f"/api/cases/{cid}/quick-import", files={"file": (odd.name, f)}, headers=io_h).json()
    assert r["status"] == "needs_review" and r["token"] and r["missing_required"]
    # rename case + suspect, dashboard totals
    assert client.patch(f"/api/cases/{cid}", json={"name": "Renamed case", "incident_start": "2026-09-01T10:00"}, headers=io_h).status_code == 200
    c = client.get(f"/api/cases/{cid}", headers=io_h).json()
    assert c["name"] == "Renamed case" and c["incident_start"] == "2026-09-01 10:00:00" and c["counts"]["cdr"] == 5
    sid = c["suspects"][0]["id"]
    assert client.patch(f"/api/cases/{cid}/suspects/{sid}", json={"name": "Alias X"}, headers=io_h).status_code == 200
    assert client.get(f"/api/cases/{cid}", headers=io_h).json()["suspects"][0]["name"] == "Alias X"
    d = client.get("/api/dashboard", headers=io_h).json()
    assert d["totals"]["cases"] >= 1 and d["totals"]["cdr"] >= 5 and any(a["case_id"] == cid for a in d["activity"])
    lst = {x["id"]: x for x in client.get("/api/cases", headers=io_h).json()}
    assert lst[cid]["targets"] == 1 and "last_activity" in lst[cid]
    # analyst (read-only) cannot quick-import
    an = login(client, "analyst", "Analyst@123")
    with open(path, "rb") as f:
        assert client.post(f"/api/cases/{cid}/quick-import", files={"file": (path.name, f)}, headers=an).status_code == 403


def test_approx_location_from_pin_code(client, io_h, tmp_path):
    from app import geo_pin
    hit = geo_pin.locate("Plot No 1, Near Sanganer Thana, Sanganer, Jaipur, Rajasthan 302029")
    assert hit and hit[2] == geo_pin.LOCALITY and abs(hit[0] - 26.81) < 0.1 and abs(hit[1] - 75.78) < 0.1
    assert geo_pin.locate("Somewhere 110001")[2] == geo_pin.PIN
    assert geo_pin.locate("no pin here") is None
    cid = client.post("/api/cases", json={"name": "Map"}, headers=io_h).json()["id"]
    path = tmp_path / "LEA_map_9900011122.csv"
    path.write_text(LEA_CSV.replace("Test Road Jaipur", "Near Sanganer Thana Sanganer Jaipur Rajasthan 302029"))
    with open(path, "rb") as f:
        assert client.post(f"/api/cases/{cid}/quick-import", files={"file": (path.name, f)}, headers=io_h).json()["status"] == "imported"
    d = client.get(f"/api/cases/{cid}/locations", headers=io_h).json()
    assert d["targets"] and d["with_cell"] > 0
    assert d["located"] == d["approx_located"] > 0  # no cell-site list -> approximate only
    assert all(t["approx"] for t in d["targets"][0]["towers"] if t["lat"] is not None)


AIRTEL_TD = (
    "BHARTI AIRTEL LIMITED \n\nRAJASTHAN \n\n"
    "Call Details of CELL ID '404-70-1402-111' from '24-Sep-2026 11:00:00' to '24-Sep-2026 14:00:00' \n\n"
    "Target No,Call Type,TOC,B Party No,LRN No,LRN TSP-LSA,Date,Time,Dur(s),First CGI Lat/Long,First CGI,Last CGI Lat/Long,Last CGI,"
    "SMSC No,Service Type,IMEI,IMSI\n"
    "'9000000001',OUT,Pre,'9000000002',3091,RJIL-RJ,'24/09/2026',11:00:19,43,26.553988/74.827298,404-70-1402-111,26.553988/74.827298,404-70-1402-111,'-',Voice,'352103032206035','404709649435600'\n"
    "'9000000003',SMT,Post,'CP-RCHRGE-S',,-,'24/09/2026',11:00:59,0,26.553988/74.827298,404-70-1402-111,,---,'919001800111',SMS,'868337568470295','404702648142988'\n"
    "'9000000001',OUT-CC,Pre,'9000000004',4102,VODA-RJ,'24/09/2026',12:12:30,240,,404-70--,,---,'-',Voice,'352103032206035','404709649435600'\n"
    "\nThis is System generated report and needs no signature. Report generated on: 14-Oct-2026 11:42\n"
)


def test_airtel_tower_dump_with_latlong(client, io_h, tmp_path):
    cid = client.post("/api/cases", json={"name": "Airtel TD"}, headers=io_h).json()["id"]
    p = tmp_path / "404_70_1402_111_01.csv"
    p.write_text(AIRTEL_TD)
    with open(p, "rb") as f:
        r = client.post(f"/api/cases/{cid}/quick-import", files={"file": (p.name, f)}, headers=io_h).json()
    assert r["status"] == "imported" and r["report"]["kind"] == "towerdump", r
    rep = r["report"]
    assert rep["rows_imported"] == 3 and rep["mapping"]["First CGI Lat/Long"] == "latlon"
    assert rep["file_info"]["input_type"] == "CELL ID" and rep["file_info"]["fields"]["Operator"] == "BHARTI AIRTEL LIMITED"
    assert {w["type"] for w in rep["warnings"]} >= {"incomplete_cell"}
    td = client.get(f"/api/cases/{cid}/towerdump", headers=io_h).json()
    site = td["dumps"][0]
    assert abs(site["lat"] - 26.553988) < 1e-6 and site["approx"] == 0 and site["requested"] == "2026-09-24 11:00 → 14:00"
    recs = client.get(f"/api/cases/{cid}/records", params={"kind": "tdump"}, headers=io_h).json()
    rows = recs.get("rows", recs.get("records", []))
    assert any(x.get("direction") == "OUT" and x.get("duration") == 240 for x in rows)


def test_map_settings(client, io_h, monkeypatch):
    monkeypatch.delenv("MAPTILER_KEY", raising=False)
    monkeypatch.delenv("MAPTILER_STYLE", raising=False)
    adm = login(client, "admin", "Admin@123")
    # investigators can read the browser config but not change settings
    assert client.get("/api/config", headers=io_h).json()["map"]["provider"] == "free"
    assert client.put("/api/settings/map", json={"maptiler_key": "abcdEFGH1234"}, headers=io_h).status_code == 403
    assert client.put("/api/settings/map", json={"maptiler_key": "bad key!<>"}, headers=adm).status_code == 400
    r = client.put("/api/settings/map", json={"maptiler_key": "abcdEFGH1234", "style": "streets-v2"}, headers=adm).json()
    assert r["maptiler_key_masked"] == "abcd…34" and r["style"] == "streets-v2" and r["maptiler_key_source"] == "admin settings"
    m = client.get("/api/config", headers=io_h).json()["map"]
    assert m == {**m, "provider": "maptiler", "maptiler_key": "abcdEFGH1234", "style": "streets-v2"}
    # environment variable overrides the database value
    monkeypatch.setenv("MAPTILER_KEY", "envKEY987654")
    assert client.get("/api/settings", headers=adm).json()["env_locked"] is True
    assert client.get("/api/config", headers=io_h).json()["map"]["maptiler_key"] == "envKEY987654"
    monkeypatch.delenv("MAPTILER_KEY")
    client.put("/api/settings/map", json={"maptiler_key": "", "style": "base-v4"}, headers=adm)
    assert client.get("/api/config", headers=io_h).json()["map"]["provider"] == "free"
    csp = client.get("/api/config", headers=io_h).headers["content-security-policy"]
    assert "https://api.maptiler.com" in csp


def _case(client, h, name):
    return client.post("/api/cases", json={"name": name}, headers=h).json()["id"]


def test_autodetect_file_formats(client, io_h):
    """Real format is detected from the content: portal '.xls' web pages, Excel-XML, LibreOffice, JSON,
    files without extension, UTF-16 text, .gz and ZIP archives. Non-data files get a clear message."""
    import csv, gzip, html, io, json, zipfile
    cid = _case(client, io_h, "Format test")
    rows = list(csv.reader(open(os.path.join(SAMPLE, "cdr_operatorA_airtel_style_S1.csv"), encoding="utf-8-sig")))
    tw = list(csv.reader(open(os.path.join(SAMPLE, "cell_towers.csv"), encoding="utf-8-sig")))
    ip = list(csv.reader(open(os.path.join(SAMPLE, "ipdr_operatorB_sessions.csv"), encoding="utf-8-sig")))
    n_cdr = len([r for r in rows[1:] if any(r)])

    def qi(name, data, cid=cid):
        r = client.post(f"/api/cases/{cid}/quick-import", files={"file": (name, data)}, headers=io_h)
        assert r.status_code == 200, r.text
        return r.json()

    # 1. HTML page saved as .xls with a title table above the data
    page = ("<html><body><table><tr><td>BHARTI AIRTEL LIMITED</td></tr></table><table>" +
            "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table></body></html>")
    r = qi("portal_export.xls", page.encode())
    assert r["status"] == "imported" and r["detected"]["format"] == "html" and r["report"]["kind"] == "cdr"
    assert r["report"]["rows_total"] == n_cdr and r["report"]["rows_imported"] > 300 and r["detected"]["operator"] == "Airtel"
    # 2. same records as UTF-16 tab text without extension -> duplicate records skipped, but read fine
    c2 = _case(client, io_h, "Format test 2")
    r = qi("cdr_noext", ("\ufeff" + "\n".join("\t".join(x) for x in rows)).encode("utf-16-le"), c2)
    assert r["status"] == "imported" and r["detected"]["format"] == "csv" and r["report"]["rows_total"] == n_cdr
    # 3. Excel-2003 XML with a cover sheet first -> picks the data sheet
    xml = ('<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
           'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="Cover"><Table><Row><Cell>'
           '<Data ss:Type="String">Notes</Data></Cell></Row></Table></Worksheet><Worksheet ss:Name="Sessions"><Table>' +
           "".join("<Row>" + "".join(f'<Cell><Data ss:Type="String">{html.escape(c)}</Data></Cell>' for c in x) + "</Row>" for x in ip) +
           "</Table></Worksheet></Workbook>")
    r = qi("ipdr.xls", xml.encode())
    assert r["status"] == "imported" and r["detected"]["format"] == "xmlss" and r["detected"]["sheet"] == "Sessions"
    assert r["report"]["kind"] == "ipdr"
    # 4. JSON cell-site list
    r = qi("sites.json", json.dumps({"records": [dict(zip(tw[0], x)) for x in tw[1:]]}).encode())
    assert r["status"] == "imported" and r["detected"]["format"] == "json" and r["report"]["kind"] == "tower"
    # 5. ZIP with several files (incl. a .gz and macOS junk) -> one result per file
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(os.path.join(SAMPLE, "cdr_operatorC_vi_style_S3.xlsx"), "case/vi.xlsx")
        z.writestr("case/jio.csv.gz", gzip.compress(open(os.path.join(SAMPLE, "cdr_operatorB_jio_style_S2.csv"), "rb").read()))
        z.write(os.path.join(SAMPLE, "tower_dump_kishangarh_operatorA.csv"), "case/dump.txt")
        z.writestr("__MACOSX/._vi.xlsx", "junk")
    r = qi("bundle.zip", buf.getvalue())
    assert r["status"] == "archive"
    got = {x["filename"]: (x["status"], x.get("report", {}).get("kind"), x.get("detected", {}).get("format")) for x in r["results"]}
    assert got == {"vi.xlsx": ("imported", "cdr", "xlsx"), "jio.csv.gz": ("imported", "cdr", "csv"),
                   "dump.txt": ("imported", "towerdump", "csv")}, got
    # 6. not data files
    for name, data, word in (("scan.pdf", b"%PDF-1.4 ...", "PDF"), ("photo.jpg", b"\xff\xd8\xff\xe0" + bytes(100), "JPEG"),
                             ("empty.csv", b"  \n", "empty")):
        r = client.post(f"/api/cases/{cid}/quick-import", files={"file": (name, data)}, headers=io_h)
        assert r.status_code == 400 and word in r.json()["detail"], r.text


# --- Airtel IPDR (LEA portal "Dynamic IPDR") layout - fully synthetic rows -------------------------------------
IPDR_HEAD = ("MSISDN_userID,IMEI,IMSI,Downlink_Vol,Uplink_Vol,Event_Start_Time,Session_Start_Time,Session_End_Time,Pre_Post,"
             "Roaming_Circle,ICR_Operator_Name,Home_Circle,Source_Public_IPv4,Source_Public_IPv6,Source_Public_Port,Destination_IP4,"
             "Destination_IP6,Destination_Port,Source_Private_IPV4,Source_Handset_Port,Duration,Charging_ID,Access_Point_Name,"
             "PACO_GW_IP,2g/4g/5g,  CGI Latitude, CGI Longitude, CGI")


def _ipdr_row(msisdn, imei, ev, s_start, s_end, ip4, ip6, port, dst4, dst6, dport, cid, cgi, down=5000000, up=200000):
    return (f"{msisdn},{imei},404700000000001,{down},{up},{ev},{s_start},{s_end},Pre,RAJASTHAN,,RAJASTHAN,{ip4},{ip6},{port},{dst4},"
            f"{dst6},{dport},100.64.1.2,40000,600,{cid},airtelgprs.com,10.0.0.1,4G,26.912400,75.787300,{cgi}")


def test_airtel_ipdr_event_format(client, io_h):
    cid = client.post("/api/cases", json={"name": "IPDR test"}, headers=io_h).json()["id"]
    # 1) IPDR requested for a public IP: several CGNAT users share 49.36.200.10 with different ports
    rows = [_ipdr_row("9000000001", "350000000000011", "01-Jan-2026 10:00:00", "01-Jan-2026 09:50:00", "01-Jan-2026 10:20:00",
                      "49.36.200.10", "", 41000, "157.240.1.35", "", 443, 111, "404-70-1-100"),
            _ipdr_row("9000000001", "350000000000011", "01-Jan-2026 10:00:05", "01-Jan-2026 09:50:00", "01-Jan-2026 10:20:00",
                      "49.36.200.10", "", 41001, "142.250.1.1", "", 443, 111, "404-70-1-100"),
            _ipdr_row("9000000002", "350000000000022", "01-Jan-2026 10:00:00", "01-Jan-2026 09:40:00", "01-Jan-2026 10:30:00",
                      "49.36.200.10", "", 52000, "8.8.8.8", "", 53, 222, "404-70-1-200"),
            "",
            "This is System generated report and doesn't require signature."]
    text = ("BHARTI AIRTEL LTD\n\nPan India\n\nDynamic IPDR OF PUBLIC IP4 : 49.36.200.10 from 01-Jan-2026 10:00:00 to "
            "01-Jan-2026 10:01:00\n\n" + IPDR_HEAD + "\n" + "\n".join(rows) + "\n")
    r = client.post(f"/api/cases/{cid}/quick-import", files={"file": ("public_ip4_49.36.200.10_1.csv", text.encode())}, headers=io_h)
    assert r.status_code == 200, r.text
    q = r.json()
    rep = q["report"]
    assert q["status"] == "imported" and q["detected"]["kind"] == "ipdr" and q["detected"]["confidence"] == "high"
    assert rep["rows_imported"] == 3 and rep["rows_rejected"] == 0, rep   # footer line is skipped, not rejected
    assert rep["file_info"]["input_type"] == "PUBLIC IP" and rep["file_info"]["input_value"] == "49.36.200.10"
    assert rep["ipdr"]["subscribers"] == 2 and rep["ipdr"]["sessions"] == 2

    # 2) IPDR requested for a mobile number: IPv6-only records, volumes repeated per event
    v6 = "2401:4900:1c2a:5e01:0:0:1a2b:3c4d"
    rows = [_ipdr_row("9000000003", "350000000000033", f"02-Jan-2026 11:00:0{i}", "02-Jan-2026 10:00:00", "02-Jan-2026 12:00:00",
                      "", v6, 33000 + i, "", "2a03:2880:f12d:83:face:b00c:0:25de", 443, 333, "404-70-1-300", down=8000000, up=100000)
            for i in range(4)]
    text = ("BHARTI AIRTEL LTD\n\nPan India\n\nDynamic IPDR OF Mobile No : 9000000003 from 02-Jan-2026 00:00:00 to "
            "03-Jan-2026 00:00:00\n\n" + IPDR_HEAD + "\n" + "\n".join(rows) + "\n")
    r = client.post(f"/api/cases/{cid}/quick-import?label_targets=true", files={"file": ("IP 9000000003.csv", text.encode())}, headers=io_h)
    q = r.json()
    assert q["status"] == "imported" and q["report"]["rows_imported"] == 4, q
    assert q["report"]["file_info"]["input_type"] == "MSISDN"
    assert any(w["type"] == "ipv6_only" for w in q["report"]["warnings"])
    assert q.get("new_suspects"), q   # the requested mobile number becomes a target

    s = client.get(f"/api/cases/{cid}/ipdr/summary", headers=io_h).json()
    sub = {x["msisdn"]: x for x in s["subscribers"]}
    assert sub["9000000003"]["down"] == 8000000      # counted once per session, not 4 x
    assert {x["type"] for x in s["requests"]} == {"PUBLIC IP", "MSISDN"}

    # IPv4 + port + time -> exactly one subscriber
    lk = client.get(f"/api/cases/{cid}/ipdr/lookup", params={"ip": "49.36.200.10", "port": 52000, "ts": "2026-01-01T10:00:00"}, headers=io_h).json()
    assert {m["msisdn"] for m in lk["strong"]} == {"9000000002"}
    # IPv6 (written compressed) -> the subscriber; another address in the same /64 still points to the same session
    lk = client.get(f"/api/cases/{cid}/ipdr/lookup", params={"ip": "2401:4900:1c2a:5e01::1a2b:3c4d"}, headers=io_h).json()
    assert [b["msisdn"] for b in lk["by_subscriber"]] == ["9000000003"]
    lk = client.get(f"/api/cases/{cid}/ipdr/lookup", params={"ip": "2401:4900:1c2a:5e01::99", "ts": "2026-01-02T11:00:00", "tolerance": 600}, headers=io_h).json()
    assert [b["msisdn"] for b in lk["by_subscriber"]] == ["9000000003"]

    apps = client.get(f"/api/cases/{cid}/ipdr/apps", params={"msisdn": "9000000001"}, headers=io_h).json()
    assert any("Meta" in a["service"] for a in apps) and any("Google" in a["service"] for a in apps)
    cells = client.get(f"/api/cases/{cid}/ipdr/cells", params={"msisdn": "9000000003"}, headers=io_h).json()
    assert cells["cells"][0]["lat"] and cells["cells"][0]["cell_id"] == "404-70-1-300"

    a = client.post(f"/api/cases/{cid}/assistant", json={"question": "Who used IP 2401:4900:1c2a:5e01::1a2b:3c4d?"}, headers=io_h).json()
    assert "9000000003" in a["answer"] and a["evidence"]
    a = client.post(f"/api/cases/{cid}/assistant", json={"question": "Summary of the case"}, headers=io_h).json()
    assert a["supported"] and "IPDR" in a["answer"]
    a = client.post(f"/api/cases/{cid}/assistant", json={"question": "Top contacts of 9000000003"}, headers=io_h).json()
    assert not a["supported"]   # no CDR -> says so clearly
    client.delete(f"/api/cases/{cid}", headers=login(client, "admin", "Admin@123"))


GPRS_HEAD = (" Mobile No.,IP Address,IMEI,IMSI,Downlink Vol,Uplink Vol,Total Vol,Session Start Time,Session End Time, Pre/Post,"
             "Roaming Circle,2g/4g/5g,ICR Operator Name,Home Circle,IP,  CGI Latitude, CGI Longitude, CGI")


def test_airtel_gprs_ipv6_request(client, io_h):
    """'GPRS OF PRIVATE IP6' files: one row per session; the requested address (logged by an app) usually differs from the
    operator's record in the last four blocks - the same /64 network identifies the session. Synthetic data only."""
    cid = client.post("/api/cases", json={"name": "IPv6 test"}, headers=io_h).json()["id"]
    asked = "2401:4900:7e00:f6aa:e4de:f0ff:fed1:a7fd"
    text = ("BHARTI AIRTEL LTD,,,\r\n,,,\r\nPan India,,,\r\n,,,\r\n"
            f"GPRS OF PRIVATE IP6 : {asked} from 23-Jul-2026 14:03:29 to 23-Jul-2026 14:33:29 and  from 24-Jul-2026 10:00:00 to 24-Jul-2026 10:30:00,,,\r\n"
            ",,,\r\n" + GPRS_HEAD + "\r\n"
            "9000000077    ,100.67.62.178,8671580000000011    ,404701250000001,148536748,8544094,157080842,23-07-2026 13:56,23-07-2026 14:25,"
            "Pre,RAJASTHAN,4G,,RAJASTHAN,2401:4900:7e00:f6aa:0:0:746b:b0b3,26.950822,72.649195,404-70-641-100000001\r\n"
            # same /64 re-used by someone else days later - outside the requested periods
            "9000000088,100.67.62.9,8671580000000099,404701250000009,1000,1000,2000,29-07-2026 08:00,29-07-2026 08:30,"
            "Pre,RAJASTHAN,4G,,RAJASTHAN,2401:4900:7e00:f6aa:0:0:1:2,26.95,72.64,404-70-641-100000002\r\n"
            ",,,\r\n This is System generated report, and needs no signature.,,,\r\n,,,\r\n 03-Aug-2026 10:39:33,,,\r\n")
    r = client.post(f"/api/cases/{cid}/quick-import", files={"file": ("private_ip6_x_1.csv", text.encode())}, headers=io_h)
    q = r.json()
    assert q["status"] == "imported" and q["detected"]["kind"] == "ipdr", q
    rep = q["report"]
    assert rep["rows_imported"] == 2 and rep["rows_rejected"] == 0, rep          # footer + timestamp line skipped
    assert rep["file_info"]["periods"] == [["2026-07-23 14:03:29", "2026-07-23 14:33:29"], ["2026-07-24 10:00:00", "2026-07-24 10:30:00"]]
    req = client.get(f"/api/cases/{cid}/ipdr/summary", headers=io_h).json()["requests"][0]
    assert req["ipv6"] and [h["msisdn"] for h in req["resolved"]] == ["9000000077"]
    assert req["resolved"][0]["match"] == "same /64 network"
    lk = client.get(f"/api/cases/{cid}/ipdr/lookup", params={"ip": asked, "ts": "2026-07-23T14:10:00"}, headers=io_h).json()
    assert [m["msisdn"] for m in lk["strong"]] == ["9000000077"] and lk["strong"][0]["strength"] == "ipv6_prefix"
    a = client.post(f"/api/cases/{cid}/assistant", json={"question": f"Who used IP {asked}?"}, headers=io_h).json()
    assert "9000000077" in a["answer"] and "9000000088" not in a["answer"] and a["evidence"], a["answer"]

    # unknown layout: column names that say nothing ("Address", "Addr2") - IP columns are recognised from their values
    text2 = ("GPRS OF PRIVATE IP6 : 2401:4900:aaaa:bbbb::1 from 01-Aug-2026 10:00:00 to 01-Aug-2026 11:00:00\n\n"
             "Subscriber No,Address,Addr2,Session Start Time,Session End Time\n"
             "9000000099,10.20.30.40,2401:4900:aaaa:bbbb:0:0:5:6,01-Aug-2026 10:05:00,01-Aug-2026 10:40:00\n")
    q = client.post(f"/api/cases/{cid}/quick-import", files={"file": ("export.csv", text2.encode())}, headers=io_h).json()
    assert q["status"] == "imported" and q["detected"]["kind"] == "ipdr", q
    s = client.get(f"/api/cases/{cid}/ipdr/summary", headers=io_h).json()
    r2 = [x for x in s["requests"] if x["value"] == "2401:4900:aaaa:bbbb::1"][0]
    assert [h["msisdn"] for h in r2["resolved"]] == ["9000000099"]
    client.delete(f"/api/cases/{cid}", headers=login(client, "admin", "Admin@123"))


def test_ai_model_settings_gemini(client, io_h, case_id, monkeypatch):
    """Admin -> Settings -> AI model: choose Google Gemini Flash, list models, test, save, and the assistant routes an
    unrecognised question through it. A local mock of Google's OpenAI-compatible API stands in for the internet."""
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from app import settings as S

    seen = []

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = _json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer AIzaTESTKEY123456":
                return self._send(401, {"error": {"message": "API key not valid"}})
            self._send(200, {"data": [{"id": "models/gemini-3.8-flash"}, {"id": "models/gemini-2.5-flash"},
                                      {"id": "models/text-embedding-004"}, {"id": "models/gemini-3.8-pro"}]})

        def do_POST(self):
            body = _json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if self.headers.get("Authorization") != "Bearer AIzaTESTKEY123456":
                return self._send(401, {"error": {"message": "API key not valid"}})
            if "reasoning_effort" in body:      # pretend this model does not accept the option -> client retries without
                return self._send(400, {"error": {"message": "reasoning_effort not supported"}})
            q = body["messages"][0]["content"]
            out = {"intent": "top", "parties": ["9829012345"], "start": None, "end": None}
            self._send(200, {"choices": [{"message": {"content": "```json\n" + _json.dumps(out) + "\n```"}}]})

    srv = HTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/v1beta/openai/chat/completions"
    for k in ("CDR_LLM_URL", "CDR_LLM_KEY", "CDR_LLM_MODEL", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setitem(S.LLM_PROVIDERS, "gemini", {**S.LLM_PROVIDERS["gemini"], "url": url})
    adm = login(client, "admin", "Admin@123")

    assert client.get("/api/settings/llm", headers=io_h).status_code == 403          # admins only
    d = client.get("/api/settings/llm", headers=adm).json()
    assert d["provider"] == "off" and not d["enabled"] and "gemini" in d["providers"]

    g = {"provider": "gemini", "model": "gemini-3.8-flash", "key": "AIzaTESTKEY123456"}
    m = client.post("/api/settings/llm/models", json=g, headers=adm).json()["models"]
    assert m[:2] == ["gemini-3.8-flash", "gemini-2.5-flash"] and "text-embedding-004" not in m
    bad = client.post("/api/settings/llm/test", json={**g, "key": "AIzaWRONGKEY0000"}, headers=adm).json()
    assert not bad["ok"] and "401" in bad["message"]
    t = client.post("/api/settings/llm/test", json=g, headers=adm).json()
    assert t["ok"] and t["understood"]["intent"] == "top", t
    assert any("reasoning_effort" in b for b in seen) and "reasoning_effort" not in seen[-1]   # retried without

    assert client.put("/api/settings/llm", json={"provider": "gemini", "model": "gemini-3.8-flash"}, headers=adm).status_code == 400  # no key
    d = client.put("/api/settings/llm", json=g, headers=adm).json()
    assert d["enabled"] and d["model"] == "gemini-3.8-flash" and d["key_masked"].startswith("AIza") and "TESTKEY" not in str(d)
    assert client.get("/api/config", headers=io_h).json()["assistant"] == {"llm_enabled": True, "llm_model": "gemini-3.8-flash"}

    # change only the model; the saved key is kept
    d = client.put("/api/settings/llm", json={"provider": "gemini", "model": "gemini-2.5-flash"}, headers=adm).json()
    assert d["model"] == "gemini-2.5-flash" and d["key_masked"]

    seen.clear()
    a = client.post(f"/api/cases/{case_id}/assistant", json={"question": "zorgle the blorp"}, headers=io_h).json()
    assert seen and seen[-1]["model"] == "gemini-2.5-flash"
    sent = seen[-1]["messages"][0]["content"]
    assert "zorgle the blorp" in sent and "cdr" not in _json.dumps(seen[-1]).lower().replace("cdr/ipdr", "")  # no records sent
    assert a["intent"] == "top" and a["supported"], a

    # the .env / environment wins over the page
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaENVKEY99999999")
    d = client.get("/api/settings/llm", headers=adm).json()
    assert d["env_locked"] and d["provider"] == "gemini" and d["model"] == "gemini-3.8-flash"
    assert client.put("/api/settings/llm", json=g, headers=adm).status_code == 409
    monkeypatch.delenv("GEMINI_API_KEY")
    assert client.put("/api/settings/llm", json={"provider": "off"}, headers=adm).json()["enabled"] is False
    srv.shutdown()
