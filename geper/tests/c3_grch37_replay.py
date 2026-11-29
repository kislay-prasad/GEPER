"""
Replay layer for the C3 GRCh37 full-engine validation. Serves ONLY recorded real HTTP responses, plus lossless parts of them:

* exact match: same HTTP method, URL and parameters (only `tool`, `email`, `api_key` are ignored);
* a sub-range of a recorded `sequence/region` window (GET, same host and parameters). Only `seq` (the sub-range) and
  `query` (rewritten to describe the sub-range) differ from the recorded body; every other field is the recorded one
  (including `id`, which still names the recorded window). The engine reads only `seq`;
* ClinVar `esummary`/`efetch`: the requested ids out of the single recorded response, only if EVERY requested id is
  recorded, no id is repeated and the other parameters equal the recorded ones (never a partial answer);
* GRCh38 control only: a DERIVED `esearch`, only for a GET whose parameters other than `term` equal the recorded esearch's
  and whose term the rule accepts; every derived response is logged in `derived`.

Refused (recorded in `unrecorded`, then `UnrecordedRequest` is raised): anything else, including a URL that repeats a query
parameter, an inverted `sequence/region` range, a repeated id in an id list, and an id-list endpoint whose recorded
response is missing or ambiguous. `UnrecordedRequest` is a BaseException, so no broad `except Exception` in the engine can
swallow it.

`install_network_guard` additionally refuses every outgoing TCP/UDP connection and every name lookup in the process (a
request that does not go through `requests` -- `urllib`, `http.client`, `httpx`, sockets -- can therefore not reach the
network either); each attempt is recorded in `network_escapes` and raises `NetworkEscape` (an `UnrecordedRequest`).
"""

import gzip
import json
import re
import socket
from urllib.parse import urlsplit, parse_qsl

import requests

IGNORED_PARAMS = ("tool", "email", "api_key")  # contact/credential parameters only; everything else must match


class UnrecordedRequest(BaseException):
    pass


class NetworkEscape(UnrecordedRequest):
    """A connection or name lookup outside the replay (it would have reached the real network)."""


def load_capture(path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def _norm(params):
    return {k: str(v) for k, v in (params or {}).items() if k not in IGNORED_PARAMS}


def split_url(url):
    """(base URL, parameters, repeated parameter names) of a request URL. Repeated names are reported, not merged."""
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path}"
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    names = [k for k, _ in pairs]
    repeated = sorted({k for k in names if names.count(k) > 1})
    return base, dict(pairs), repeated


class Replay:
    def __init__(self, records, derived_esearch=None, esummary_override=None):
        self.records = records
        self.served = []  # (kind, url, params)
        self.unrecorded = []
        self.network_escapes = []  # connections / name lookups refused by install_network_guard
        self.derived = []  # every DERIVED (not recorded) response: {"method", "url", "params", "term", "ids", "rule"}
        self.derived_esearch = derived_esearch  # callable(term)->list[str] | None   (GRCh38 control only, disclosed)
        self.esummary_override = (
            esummary_override  # dict uid->entry                    (GRCh38 control only, disclosed)
        )

    # ----- helpers
    def _find(self, method, base, params):
        """The recorded response for exactly this method, URL and (normalised) parameters, else None."""
        want = _norm(params)
        for r in self.records:
            if r["status"] == 200 and r["method"] == method and r["url"] == base and _norm(r["params"]) == want:
                return r
        return None

    def _refuse(self, method, url, params, why):
        self.unrecorded.append((method, url, _norm(params)))
        if getattr(self, "discover", False):
            return 503, json.dumps({"error": f"DISCOVERY: {why}"}), "application/json"
        raise UnrecordedRequest(f"UNRECORDED HTTP REQUEST ({why}): {method} {url} {_norm(params)}")

    def _recorded_union(self, endpoint):
        """The single recorded GET response for a ClinVar id-list endpoint (esummary / efetch), else None."""
        found = [x for x in self.records if x["url"].endswith(endpoint) and x["status"] == 200 and x["method"] == "GET"]
        return found[0] if len(found) == 1 else None

    @staticmethod
    def _requested_ids(params):
        ids = [i.strip() for i in (params or {}).get("id", "").split(",")]
        if not ids or any(not i.isdigit() for i in ids):
            return None
        return ids

    @staticmethod
    def _same_non_id_params(params, recorded_params):
        strip = lambda p: {k: v for k, v in _norm(p).items() if k != "id"}  # noqa: E731
        return strip(params) == strip(recorded_params)

    def _region_records(self, host, coord):
        return [
            r
            for r in self.records
            if r["status"] == 200
            and r["url"].startswith(f"{host}/sequence/region/human/17:")
            and (r["params"] or {}).get("coord_system_version") == coord
        ]

    def handle(self, method, url, body=None):
        """Entry point for a complete request URL (query string included), as `requests` sends it."""
        base, params, repeated = split_url(url)
        if repeated:
            return self._refuse(method, base, params, f"repeated query parameter(s) {repeated}")
        return self.respond(method, base, params, body)

    def respond(self, method, url, params, body=None):
        base = url.split("?")[0]
        # 1. exact recorded response (same method, URL and parameters)
        r = self._find(method, base, params)
        if r is not None:
            self.served.append(("exact", base, _norm(params)))
            return 200, r["body"], r["content_type"]
        # 2. lossless slice of a recorded sequence/region window (GET only, same host and coord_system_version)
        m = re.match(r"^(https://[^/]+)/sequence/region/human/17:(\d+)[-.]+(\d+)(?::1)?$", base)
        if m and method == "GET":
            host, s, e = m.group(1), int(m.group(2)), int(m.group(3))
            if s > e:
                return self._refuse(method, url, params, f"inverted sequence/region range {s}-{e}")
            for rec in self._region_records(host, (params or {}).get("coord_system_version")):
                mm = re.search(r"/17:(\d+)-(\d+)$", rec["url"])
                rs, re_ = int(mm.group(1)), int(mm.group(2))
                if rs <= s and e <= re_ and _norm(params) == _norm(rec["params"]):
                    payload = json.loads(rec["body"])
                    seq = payload["seq"][s - rs : e - rs + 1]
                    payload = {
                        **payload,
                        "seq": seq,
                        "query": f"chromosome:{(params or {}).get('coord_system_version')}:17:{s}..{e}:1",
                    }
                    self.served.append(("slice", base, _norm(params)))
                    return 200, json.dumps(payload), "application/json"
        # 3. ClinVar esummary / efetch: EVERY requested id must be present, else the request is refused (never partial)
        if base.endswith("/esummary.fcgi") or base.endswith("/efetch.fcgi"):
            endpoint = "/esummary.fcgi" if base.endswith("/esummary.fcgi") else "/efetch.fcgi"
            recorded = self._recorded_union(endpoint)
            if recorded is None:
                return self._refuse(method, url, params, f"no single recorded {endpoint} response")
            if method != "GET" or base != recorded["url"] or not self._same_non_id_params(params, recorded["params"]):
                return self._refuse(
                    method, url, params, f"{endpoint} with a method/URL/parameters that were not recorded"
                )
            ids = self._requested_ids(params)
            if ids is None:
                return self._refuse(method, url, params, f"{endpoint} with a malformed id list")
            if len(set(ids)) != len(ids):
                return self._refuse(method, url, params, f"{endpoint} with a repeated id")
            if endpoint == "/esummary.fcgi":
                if self.esummary_override is not None:
                    available, entries, header = set(self.esummary_override), self.esummary_override, None
                    kind = "esummary(frozen c2 records)"
                else:
                    d = json.loads(recorded["body"])
                    available, entries, header = set(d["result"]["uids"]), d["result"], d.get("header")
                    kind = "esummary(subset of recorded)"
                missing = [i for i in ids if i not in available]
                if missing:
                    return self._refuse(method, url, params, f"esummary ids not recorded: {missing}")
                out = {"result": {"uids": ids, **{i: entries[i] for i in ids}}}
                if header is not None:
                    out = {"header": header, **out}
                self.served.append((kind, base, {"n": len(ids)}))
                return 200, json.dumps(out), "application/json"
            head, rest = recorded["body"].split("<ClinVarResult-Set>", 1)
            archives = {
                re.search(r'VariationID="(\d+)"', a[:600]).group(1): a
                for a in re.findall(r"<VariationArchive\b.*?</VariationArchive>", rest, flags=re.S)
            }
            missing = [i for i in ids if i not in archives]
            if missing:
                return self._refuse(method, url, params, f"efetch VariationIDs not recorded: {missing}")
            keep = [
                a for vid, a in archives.items() if vid in set(ids)
            ]  # recorded order, each requested id exactly once
            self.served.append(("efetch(subset of recorded)", base, {"n": len(keep)}))
            return 200, head + "<ClinVarResult-Set>" + "".join(keep) + "</ClinVarResult-Set>", "text/xml"
        # 4. DERIVED esearch (GRCh38 control only): the complete request must have exactly the recorded esearch shape
        if base.endswith("/esearch.fcgi") and self.derived_esearch is not None:
            template = next(
                (x for x in self.records if x["url"] == base and x["method"] == "GET" and x["status"] == 200), None
            )
            expected = {k: v for k, v in _norm(template["params"]).items() if k != "term"} if template else None
            got = {k: v for k, v in _norm(params).items() if k != "term"}
            term = (params or {}).get("term")
            ids = self.derived_esearch(term) if (method == "GET" and expected is not None and got == expected) else None
            if ids is None:
                return self._refuse(
                    method, url, params, "esearch that cannot be derived (unexpected method, parameters or term)"
                )
            out = {
                "header": {"type": "esearch", "version": "0.3"},
                "esearchresult": {"count": str(len(ids)), "retmax": str(len(ids)), "retstart": "0", "idlist": ids},
            }
            self.served.append(("esearch(DERIVED)", base, _norm(params)))
            self.derived.append(
                {
                    "method": method,
                    "url": base,
                    "params": _norm(params),
                    "term": term,
                    "ids": ids,
                    "rule": getattr(self.derived_esearch, "rule", "derived"),
                }
            )
            return 200, json.dumps(out), "application/json"
        return self._refuse(method, url, params, "no recorded response")

    def install(self):
        replay = self

        def fake_send(session, request, **kwargs):
            status, text, ctype = replay.handle(request.method, request.url, request.body)
            resp = requests.models.Response()
            resp.status_code = status
            resp._content = text.encode("utf-8")
            resp.url = request.url
            resp.encoding = "utf-8"
            resp.headers["Content-Type"] = ctype or "application/json"
            resp.request = request
            return resp

        self._patch = __import__("unittest.mock").mock.patch.object(requests.Session, "send", fake_send)
        self._patch.start()


_NETWORK_FAMILIES = (socket.AF_INET, socket.AF_INET6)


def install_network_guard(replay):
    """Refuse every network connection and name lookup in this process (process-wide; for the driver subprocess only).

    Unix-domain sockets stay allowed (local IPC, never the network). Each refused attempt is appended to
    `replay.network_escapes` before `NetworkEscape` is raised.
    """

    def refuse(what):
        replay.network_escapes.append(what)
        raise NetworkEscape(f"NETWORK ACCESS OUTSIDE THE REPLAY: {what}")

    original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(sock, address):
        if sock.family in _NETWORK_FAMILIES:
            refuse(f"socket.connect {address!r}")
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if sock.family in _NETWORK_FAMILIES:
            refuse(f"socket.connect_ex {address!r}")
        return original_connect_ex(sock, address)

    def create_connection(address, *args, **kwargs):
        refuse(f"socket.create_connection {address!r}")

    def getaddrinfo(host, *args, **kwargs):
        refuse(f"socket.getaddrinfo {host!r}")

    def gethostbyname(host, *args, **kwargs):
        refuse(f"socket.gethostbyname {host!r}")

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.create_connection = create_connection
    socket.getaddrinfo = getaddrinfo
    socket.gethostbyname = gethostbyname


def derived_snv_esearch(frozen_entries, build, field):
    """GRCh38 control only. ClinVar `chrpos` search for ONE position, derived from the frozen real esummary records: the SNV
    records whose own `variation_loc` start in `build` equals the position. Validated against the real GRCh37 captures
    (4 positions, 12 SNV ids, exact equality); non-SNV records (indels, haplotypes) are NOT produced."""

    def fn(term):
        m = re.match(rf"^17\[chr\] AND (\d+)\[{field}\]$", term or "")
        if not m:
            return None
        pos = int(m.group(1))
        return sorted(
            (
                u
                for u, e in frozen_entries.items()
                if e.get("obj_type") == "single nucleotide variant"
                and any(
                    loc["assembly_name"] == build and int(loc["start"]) == pos
                    for c in e["variation_set"]
                    for loc in c["variation_loc"]
                )
            ),
            key=int,
        )

    fn.rule = (
        f"SNV records of the frozen real esummary set whose own {build} variation_loc start equals the searched position "
        f"(term '17[chr] AND <pos>[{field}]' only)"
    )
    return fn
