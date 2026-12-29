"""Direct links to each reader page must survive a reload."""

import re
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from briefing.repo.state import StateStore
from briefing.web.server import READER_PAGES, STATIC_DIR, ReaderApp, make_handler


@pytest.fixture
def base_url(tmp_path):
    app = ReaderApp(StateStore(tmp_path / "state.json"), public_url="http://127.0.0.1")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_server_serves_every_client_page(base_url):
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    pages = set(re.findall(r'data-page="(/[^"]*)"', html))
    assert pages == READER_PAGES - {"/index.html"}
    for page in pages:
        for path in (page, page.rstrip("/") + "/"):
            with urlopen(base_url + path) as res:
                assert res.status == 200
                assert res.headers["Content-Type"].startswith("text/html")


def test_unknown_path_is_still_404(base_url):
    with pytest.raises(HTTPError) as err:
        urlopen(base_url + "/nope")
    assert err.value.code == 404
