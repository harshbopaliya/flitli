"""Run separately in an Indic-Speak environment. Never import model code into Flitli."""

import argparse
import io
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if (self.path != "/speech" or self.headers.get("Origin") or
                self.headers.get("X-Flitli-Voice") != "1" or
                self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"):
            return self.send_error(403)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 32768:
                return self.send_error(413)
            data = json.loads(self.rfile.read(n))
            text, speaker = data["text"], data["speaker"]
            if not isinstance(text, str) or not 1 <= len(text) <= 2500 or not isinstance(speaker, str):
                return self.send_error(400)
        except (ValueError, TypeError, KeyError):
            return self.send_error(400)
        try:
            audio = self.server.generate(text, speaker)
        except Exception as exc:
            self.log_error("synthesis failed: %s", type(exc).__name__)
            return self.send_error(500)
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_dir", type=Path, help="Trusted local Indic-Speak checkout including inference.py and weights")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    directory = args.model_dir.resolve(strict=True)
    if not (directory / "inference.py").is_file():
        parser.error("Missing inference.py")
    import soundfile
    sys.path.insert(0, str(directory))
    from inference import TTS

    model = TTS(str(directory))

    def generate(text, speaker):
        buf = io.BytesIO()
        soundfile.write(buf, model(text, speaker=speaker), 24000, subtype="PCM_16", format="WAV")
        return buf.getvalue()

    with HTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.generate = generate
        print(f"Set FLITLI_INDIC_PORT={server.server_port} in Flitli", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
