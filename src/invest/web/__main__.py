"""Run the web app: python -m invest.web [--port 8000]"""

import argparse

import uvicorn

from invest.web.app import create_app

parser = argparse.ArgumentParser(description="Investment portfolio analytics")
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()

app = create_app()
print(f"Open http://{args.host}:{args.port}")
uvicorn.run(app, host=args.host, port=args.port)
