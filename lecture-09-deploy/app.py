"""서버 한 대 역할. 표준 라이브러리만 써서 종료 처리가 눈에 보이게 했다."""
import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

NAME = os.environ["APP_NAME"]
DEPLOY = Path("/deploy")
VERSION = (DEPLOY / f"{NAME}.version").read_text().strip()
READY_AT = time.monotonic() + 3  # 떠도 3초 동안은 준비가 안 됨 (DB 연결, 캐시 적재 흉내)


def log(message):
    print(f"[{NAME} {VERSION}] {message}", flush=True)


class Handler(BaseHTTPRequestHandler):
    def reply(self, status):
        body = json.dumps({"app": NAME, "version": VERSION}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # /health : 프로세스가 떠 있나가 아니라 "받을 준비가 됐나"
        self.reply(200 if time.monotonic() >= READY_AT else 503)

    def do_POST(self):  # /work : 1초 걸리는 요청 (주문, 결제 같은 것)
        if time.monotonic() < READY_AT:
            return self.reply(503)
        time.sleep(1)
        self.reply(200)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = False  # server_close() 가 처리 중인 요청 스레드를 기다리게 한다
    request_queue_size = 128  # 접속 대기열. 기본값 5 는 한 대에 몰리면 접속이 밀린다


server = Server(("0.0.0.0", 8000), Handler)


def on_sigterm(signum, frame):
    if (DEPLOY / "graceful").read_text().strip() != "on":
        log("SIGTERM -> 바로 종료 (처리 중인 요청은 끊김)")
        os._exit(0)
    log("SIGTERM -> 새 요청은 받지 않고, 처리 중인 요청은 끝낸다")
    threading.Thread(target=server.shutdown).start()  # serve_forever 루프를 멈춘다


signal.signal(signal.SIGTERM, on_sigterm)
log("시작")
server.serve_forever()
server.server_close()  # 소켓을 닫고, 남은 요청이 끝날 때까지 기다린다
log("남은 요청을 끝내고 종료")
