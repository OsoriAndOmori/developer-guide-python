"""모니터링 / 로깅 실습용 서버. 일부러 문제를 만드는 API 가 들어 있다."""
import json
import logging
import os
import time

from fastapi import FastAPI, Request
from prometheus_client import Counter, Gauge, Histogram, start_http_server
from sqlalchemy import create_engine, text


# ---------- 로그: 한 줄에 JSON 하나. 파일(filebeat 용)과 화면 둘 다 ----------
class JsonFormatter(logging.Formatter):
    def format(self, record):
        body = {"time": self.formatTime(record), "level": record.levelname,
                "logger": record.name, "message": record.getMessage()}
        body.update(getattr(record, "fields", {}))
        trace_id = getattr(record, "otelTraceID", "0")  # OTel 을 켰을 때만 붙는다
        if trace_id != "0":
            body["trace_id"] = trace_id
        if record.exc_info:
            body["exception"] = self.formatException(record.exc_info)[-4000:]
        return json.dumps(body, ensure_ascii=False)


handlers = [logging.StreamHandler(), logging.FileHandler("/var/log/app/app.log")]
for handler in handlers:
    handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=handlers)
log = logging.getLogger("app")

# ---------- DB 커넥션 풀 (Spring 의 HikariCP 역할) ----------
engine = create_engine("mysql+pymysql://dev:dev.password@mysql:3306/dev_guide",
                       pool_size=5, max_overflow=0, pool_timeout=3, pool_pre_ping=True)

# ---------- 지표: 8081 /metrics (Spring 의 actuator/prometheus 역할) ----------
REQUESTS = Counter("http_requests_total", "요청 수", ["method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "응답 시간", ["path"])
Gauge("db_pool_size", "풀 크기").set_function(lambda: engine.pool.size())
Gauge("db_pool_checked_out", "빌려 간 연결 수").set_function(lambda: engine.pool.checkedout())
start_http_server(8081)

app = FastAPI()
leaks: list[bytes] = []


@app.middleware("http")
async def observe(request: Request, call_next):
    start, status = time.perf_counter(), 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = route.path if route else "unknown"  # 실제 URL 을 라벨로 쓰면 시계열이 폭증한다
        elapsed = time.perf_counter() - start
        REQUESTS.labels(request.method, path, status).inc()
        LATENCY.labels(path).observe(elapsed)
        log.info("request", extra={"fields": {"path": path, "status": status,
                                              "ms": round(elapsed * 1000, 1)}})


@app.get("/sample")
def sample(id: int = 1):
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id, name FROM sample WHERE id = :id"), {"id": id}).first()
    return {"id": id, "name": row.name if row else None}


@app.get("/db/slow")
def slow_query(seconds: float = 5):
    """연결을 오래 쥔다 -> 동시에 5개를 넘으면 나머지는 3초 기다리다 실패."""
    with engine.connect() as conn:
        conn.execute(text("SELECT SLEEP(:s)"), {"s": seconds})
    return {"slept": seconds}


@app.get("/heap-full")
def fill_heap():
    """10MB 씩 계속 쌓는다. 512MB 를 넘으면 OS 가 프로세스를 죽인다."""
    while True:
        leaks.append(b"x" * (10 * 1024 * 1024))
        log.warning("memory", extra={"fields": {"leaked_mb": len(leaks) * 10}})
        time.sleep(0.3)  # 그래프에서 올라가는 모습이 보이게


@app.get("/heap-clear")
def clear_heap():
    leaks.clear()
    return "Heap Cleared"


@app.get("/stack-overflow")
def stack_overflow():
    def recurse(depth):
        return recurse(depth + 1)

    try:
        recurse(0)
    except RecursionError:
        log.exception("stack overflow")
        raise


# OTel 을 켰을 때만. 위의 observe 미들웨어보다 바깥에 붙어야 요청 로그에도 trace_id 가 남는다
if os.getenv("OTEL_SERVICE_NAME"):
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app)
