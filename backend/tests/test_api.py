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
