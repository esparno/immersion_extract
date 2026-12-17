"""A local stand-in for podcast hosts: a feed, its audio files and Apple's public lookup."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse
from xml.sax.saxutils import escape


def episode(number, **more):
    """A feed episode as the fake serves it; any field can be replaced."""
    base = {
        "guid": f"guid-{number}",
        "title": f"Episodio {number}",
        "date": f"Mon, {number:02d} Jan 2024 08:00:00 +0000",  # up to 28 episodes
        "audio": f"/audio/ep{number}.mp3",
        "size": None,  # None: the real size of the audio served
        "type": "audio/mpeg",
        "duration": "00:00:05",  # about as long as the fake audio is
        "link": f"https://example.org/episodes/{number}?utm_source=rss&utm_medium=rss",
        "transcript": None,  # a path on this host, to be listed as the episode's transcript
        "transcript_type": "application/srt",
        "transcript_language": "es",
    }
    return base | more


def audio_body(path):
    """What the fake serves for an audio path."""
    return b"FAKE MP3 " + path.encode()


class FakePodcastHost:
    """Serves feeds, audio, and Apple's lookup, all on one local port."""

    def __init__(self):
        self.feeds = {}  # path -> {"title", "language", "episodes"}
        self.audio_status = {}  # audio path -> an HTTP status to answer with instead
        self.audio_bytes = {}  # audio path -> the bytes to serve instead
        self.audio_types = {}  # audio path -> the content type to say it has instead
        self.apple = None  # {"id", "title", "count", "feed", "episodes", "country"} for the lookup
        self.requests = []  # (method, path and query) of everything asked for
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, status=200, content_type="application/octet-stream"):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                owner.requests.append((self.command, self.path))
                split = parse.urlsplit(self.path)
                query = parse.parse_qs(split.query)
                if split.path in owner.feeds:
                    xml = owner.feed_xml(split.path)
                    return self.reply(xml.encode(), content_type="application/rss+xml")
                if split.path == "/lookup":
                    return self.reply(
                        json.dumps(owner.lookup(query)).encode(), content_type="application/json"
                    )
                if split.path.startswith("/go/"):  # like the tracking redirects feeds use
                    self.send_response(302)
                    self.send_header("Location", split.path[3:])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                if split.path in owner.audio_status:
                    return self.reply(b"no", owner.audio_status[split.path])
                if split.path.startswith("/audio/") or split.path.startswith("/transcripts/"):
                    body = owner.audio_bytes.get(split.path) or audio_body(split.path)
                    return self.reply(
                        body, content_type=owner.audio_types.get(split.path, "audio/mpeg")
                    )
                return self.reply(b"not found", 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        # A short poll interval makes close() quick: it waits for the loop to notice the request.
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def add_feed(self, episodes, path="/feed.xml", title="Mi Podcast", language="es"):
        """Serve a feed at a path; returns its address."""
        self.feeds[path] = {"title": title, "language": language, "episodes": episodes}
        return f"{self.url}{path}"

    def feed_xml(self, path):
        feed = self.feeds[path]
        items = []
        for ep in feed["episodes"]:
            size = ep["size"] if ep["size"] is not None else len(audio_body(ep["audio"]))
            transcript = (
                f'<podcast:transcript url="{self.url}{ep["transcript"]}" '
                f'type="{ep["transcript_type"]}" language="{ep["transcript_language"]}"/>'
                if ep["transcript"]
                else ""
            )
            enclosure = (
                f'<enclosure url="{self.url}{ep["audio"]}" length="{size}" type="{ep["type"]}"/>'
                if ep["audio"]
                else ""
            )
            items.append(
                f"<item><title>{escape(ep['title'])}</title><guid>{escape(ep['guid'])}</guid>"
                f"<pubDate>{ep['date']}</pubDate><link>{escape(ep['link'])}</link>"
                f"<itunes:duration>{ep['duration']}</itunes:duration>{enclosure}{transcript}</item>"
            )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" '
            'xmlns:podcast="https://podcastindex.org/namespace/1.0">'
            f"<channel><title>{escape(feed['title'])}</title><language>{feed['language']}</language>"
            f"<link>https://example.org/show</link>{''.join(items)}</channel></rss>"
        )

    def set_apple(self, show_id, title, count, feed_path="/feed.xml", episodes=(), country=None):
        """Make Apple's lookup know a show. `feed_path` None means it has no public feed.

        With a country, the lookup answers only when it is asked for that store.
        """
        self.apple = {
            "id": show_id,
            "title": title,
            "count": count,
            "feed": f"{self.url}{feed_path}" if feed_path else None,
            "episodes": list(episodes),
            "country": country,
        }

    def lookup(self, query):
        """Apple's answer to a lookup: the show, then its newest episodes."""
        apple = self.apple
        if not apple or query.get("id", [""])[0] != apple["id"]:
            return {"resultCount": 0, "results": []}
        if apple["country"] and query.get("country", [""])[0] != apple["country"]:
            return {"resultCount": 0, "results": []}
        show = {
            "wrapperType": "track",
            "kind": "podcast",
            "collectionId": int(apple["id"]),
            "collectionName": apple["title"],
            "trackCount": apple["count"],
        }
        if apple["feed"]:
            show["feedUrl"] = apple["feed"]
        results = [show]
        if query.get("entity", [""])[0] == "podcastEpisode":
            limit = int(query.get("limit", ["50"])[0])
            results += apple["episodes"][:limit]
        return {"resultCount": len(results), "results": results}

    def apple_episode(self, ep, track_id):
        """Apple's record of a feed episode (see episode())."""
        return {
            "wrapperType": "podcastEpisode",
            "trackId": track_id,
            "trackName": ep["title"],
            "releaseDate": "2024-01-01T08:00:00Z",
            "trackTimeMillis": 5000,
            "episodeUrl": f"{self.url}{ep['audio']}",
            "episodeGuid": ep["guid"],
            "trackViewUrl": f"https://podcasts.apple.com/us/podcast/x/id1?i={track_id}",
        }
