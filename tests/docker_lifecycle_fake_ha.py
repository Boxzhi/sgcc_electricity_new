"""Private loopback-only HA REST test double, no production access."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

states = {"sensor.other_5282":{"entity_id":"sensor.other_5282","state":"99","attributes":{}}}
lock = Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_json(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        with lock:
            if self.path == "/api/states":
                self.send_json(200, list(states.values()))
            elif self.path.startswith("/api/states/"):
                state = states.get(self.path.rsplit("/", 1)[-1])
                self.send_json(200 if state else 404, state or {})
            else:
                self.send_json(404, {})

    def do_POST(self):
        if not self.path.startswith("/api/states/"):
            self.send_json(404, {})
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        entity = self.path.rsplit("/", 1)[-1]
        with lock:
            existed = entity in states
            states[entity] = {"entity_id": entity, "state":str(body["state"]),
                              "attributes": body.get("attributes", {})}
            self.send_json(200 if existed else 201, states[entity])


ThreadingHTTPServer(("127.0.0.1", 18765), Handler).serve_forever()
