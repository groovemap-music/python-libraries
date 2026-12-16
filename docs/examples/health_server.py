import json
import urllib.request

from common import HealthServer


server = HealthServer(0, lambda: {"status": "healthy", "queue_depth": 0})  # port 0 picks a free port
server.start_background()
try:
    port = server.server_address[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
        assert response.status == 200  # any status but "healthy" answers 503
        assert json.load(response)["status"] == "healthy"
finally:
    server.stop()
