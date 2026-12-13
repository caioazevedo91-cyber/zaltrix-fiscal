import json
from tests.test_web import app  # noqa: F401



def test_app_instalavel(app):
    client = app.test_client()
    r = client.get("/sw.js")
    assert r.status_code == 200 and b"serviceWorker" not in r.data and b"fetch" in r.data
    assert r.headers.get("Service-Worker-Allowed") == "/"
    assert client.get("/offline").status_code == 200
    m = json.loads(client.get("/static/manifest.webmanifest").data)
    assert m["display"] == "standalone" and any(i["purpose"] == "maskable" for i in m["icons"])
