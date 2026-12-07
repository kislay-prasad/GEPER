# ruff: noqa: F811, F401, F403, E402, E731, E741, PGH004, B018
"""QA area 10 (API): concurrency + latency over the REAL app / REAL Postgres, in-process (no network hop)."""

import threading
import time
import pytest
from clinical.tests.onb_http_support import app_env, env, login, logged_in, make_client  # noqa: F401
from clinical.tests.onb_dao_support import Hospital

pytestmark = [pytest.mark.password_policy, pytest.mark.mandatory_mfa]


def _pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


def test_latency_and_concurrency(env, make_client):
    h = Hospital(env)
    _, email, secret, _ = h.staff("Orderer")
    base = logged_in(env, make_client, email, secret)
    for i in range(200):
        assert (
            base.post("/clinic/patients", json={"name": f"Perf {i}", "dob": "1990-01-01", "sex": "F"}).status_code
            == 201
        )
    t = []
    for _ in range(100):
        s = time.perf_counter()
        r = base.get("/clinic/patients", params={"limit": 50})
        t.append((time.perf_counter() - s) * 1000)
        assert r.status_code == 200
    print(
        f"PERF single-user GET /clinic/patients n=100 p50={_pct(t, 0.5):.1f}ms p95={_pct(t, 0.95):.1f}ms max={max(t):.1f}ms"
    )
    w = []
    for i in range(50):
        s = time.perf_counter()
        r = base.post("/clinic/patients", json={"name": f"W {i}", "dob": "1991-01-01", "sex": "M"})
        w.append((time.perf_counter() - s) * 1000)
        assert r.status_code == 201
    print(f"PERF single-user POST /clinic/patients n=50 p50={_pct(w, 0.5):.1f}ms p95={_pct(w, 0.95):.1f}ms")

    # 20 concurrent users (each its own session), 15 requests each
    users = []
    for k in range(20):
        _, e, sct, _ = h.staff("Orderer")
        users.append(logged_in(env, make_client, e, sct, ip=f"203.0.113.{k + 1}"))
    lat, errs, lock = [], [], threading.Lock()

    def work(c):
        for _ in range(15):
            s = time.perf_counter()
            try:
                r = c.get("/clinic/patients", params={"limit": 20})
                ok = r.status_code == 200
            except Exception as ex:  # noqa
                ok = False
                r = None
            d = (time.perf_counter() - s) * 1000
            with lock:
                lat.append(d)
                if not ok:
                    errs.append(getattr(r, "status_code", "exc"))

    th = [threading.Thread(target=work, args=(c,)) for c in users]
    t0 = time.perf_counter()
    [x.start() for x in th]
    [x.join() for x in th]
    wall = time.perf_counter() - t0
    print(
        f"PERF 20 concurrent users x15 GET: total={len(lat)} errors={len(errs)} {sorted(set(errs))} wall={wall:.1f}s rps={len(lat) / wall:.0f} p50={_pct(lat, 0.5):.0f}ms p95={_pct(lat, 0.95):.0f}ms p99={_pct(lat, 0.99):.0f}ms max={max(lat):.0f}ms"
    )
    assert not errs, "errors under concurrent load"

    # concurrent logins (bcrypt cost)
    ll = []

    def lg(k):
        _, e, sct, _ = h.staff("Orderer")
        c = make_client(f"198.51.100.{k + 1}")
        s = time.perf_counter()
        r = login(env, c, e, sct)
        ll.append(((time.perf_counter() - s) * 1000, r.status_code))

    th = [threading.Thread(target=lg, args=(k,)) for k in range(10)]
    [x.start() for x in th]
    [x.join() for x in th]
    print(
        "PERF 10 concurrent logins:",
        f"p50={_pct([a for a, _ in ll], 0.5):.0f}ms max={max(a for a, _ in ll):.0f}ms statuses={sorted(set(b for _, b in ll))}",
    )
