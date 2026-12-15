"""모니터링 / 로깅 실습용 서버. 일부러 문제를 만드는 API 가 들어 있다."""
import json
import logging
import os
import time

from fastapi import FastAPI, Request
from opentelemetry import trace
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
tracer = trace.get_tracer(__name__)  # OTel 을 끄면 아래 데코레이터는 아무것도 하지 않는다

with engine.begin() as conn:
    conn.execute(text("CREATE TABLE IF NOT EXISTS orders "
                      "(id BIGINT AUTO_INCREMENT PRIMARY KEY, total INT NOT NULL)"))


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


# ---------- 메서드 단위 tracing : 내가 만든 함수는 표시해 줘야 구간(span)이 생긴다 ----------
@tracer.start_as_current_span("check_stock")
def check_stock():
    with engine.connect() as conn:
        conn.execute(text("SELECT COUNT(*) FROM sample"))


@tracer.start_as_current_span("calculate_price")
def calculate_price(items: int) -> int:
    total = 0
    with engine.connect() as conn:
        for i in range(items):  # 일부러 N+1 : 상품마다 쿼리를 한 번씩
            total += conn.execute(text("SELECT 1000 + SLEEP(0.005) + :i"), {"i": i}).scalar()
    return int(total)


@tracer.start_as_current_span("save_order")
def save_order(total: int) -> int:
    with engine.begin() as conn:
        return conn.execute(text("INSERT INTO orders (total) VALUES (:t)"), {"t": total}).lastrowid


@tracer.start_as_current_span("send_notification")
def send_notification():
    time.sleep(0.3)  # 느린 외부 호출 흉내. 함수에 표시가 없으면 트레이스에는 빈 시간으로만 보인다


@tracer.start_as_current_span("create_order")
def create_order(items: int):
    check_stock()
    total = calculate_price(items)
    order_id = save_order(total)
    send_notification()
    return {"order_id": order_id, "total": total}


@app.post("/order")
def order(items: int = 20):
    return create_order(items)


# OTel 을 켰을 때만. 위의 observe 미들웨어보다 바깥에 붙어야 요청 로그에도 trace_id 가 남는다
if os.getenv("OTEL_SERVICE_NAME"):
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app)
