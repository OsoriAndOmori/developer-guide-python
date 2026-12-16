# lecture 10 · 11 - 로깅과 모니터링

`developer-guide-spring` 의 docker compose 와 같은 구성을 Python(FastAPI) 앱에 붙였다.

```
요청 -> nginx :80 -> app :8080 -> mysql :3306
                      |
   지표  app :8081/metrics <- prometheus :9090 <- grafana :3000
   로그  nginx, app 로그 파일 -> filebeat -> logstash :5044 -> elasticsearch :9200
                                                        -> loki :3100 <- grafana
                                          elasticsearch <- kibana :5601
   부하  k6 -> influxdb :8086 <- grafana
```

## 실행

```bash
docker compose up -d --build     # 처음은 이미지를 받느라 오래 걸린다. 로그 수집은 1~2분 뒤부터
docker compose run --rm k6       # 10초 동안 동시 10명
docker compose down              # 데이터까지 지우려면 down -v
```

Spring repo 컨테이너와 포트가 같아서 둘을 동시에 띄울 수 없다.

## Grafana (http://localhost:3000, admin / admin)

처음 로그인하면 비밀번호 변경을 묻는데 `Skip` 해도 된다.

데이터 소스 4개와 대시보드 4개가 `init/grafana/` 의 파일로 자동 등록된다. **Dashboards > lecture**

| 대시보드 | 데이터 소스 | 보는 것 |
|---|---|---|
| lecture app | Prometheus | 요청 수, 95% 응답 시간, 커넥션 풀, 메모리, CPU, up, 에러 로그 |
| k6 부하 테스트 | InfluxDB | 초당 요청, 동시 사용자, 응답 시간, 실패 비율 |
| 로그 | Loki | 로그 유입량, 레벨별 건수, 앱 / nginx 로그 (위의 검색어 칸) |
| 로그 분석 | Elasticsearch | 상태 코드별, 평균 응답 시간, 많이 불린 URL, 에러 로그 |

### 패널 직접 만들기

1. Dashboards > New > New dashboard > Add visualization
2. 데이터 소스 `Prometheus` 선택
3. 아래 Query 에서 `Code` 로 바꾸고 PromQL 입력 (11강 표 참고) > Run queries
4. 오른쪽에서 Title, Unit 설정 (Legend 는 쿼리의 Options 에서 `{{status}}` 처럼)
5. Save dashboard

파일에서 온 대시보드는 화면에서 고쳐 저장해도 파일에는 반영되지 않는다.
남기려면 Export > Export as JSON 으로 받아 `init/grafana/dashboards/app.json` 을 바꾼다.

### 데이터 소스를 직접 추가하면

Connections > Data sources > Add new data source. Grafana 도 컨테이너라 `localhost` 가 아니라 서비스 이름을 쓴다.
(자동 등록된 것은 화면에서 고칠 수 없으니, 연습할 때는 다른 이름으로 하나 더 만든다)

| 종류 | URL | 추가 설정 |
|---|---|---|
| Prometheus | `http://prometheus:9090` | |
| Loki | `http://loki:3100` | |
| InfluxDB | `http://influxdb:8086` | Database `k6` |
| Elasticsearch | `http://elasticsearch:9200` | Index `logs-*`, Time field `@timestamp` |

### 남이 만든 대시보드 가져오기

Dashboards > New > Import 에 grafana.com/grafana/dashboards 의 ID 나 JSON 파일을 넣고 데이터 소스를 고른다.

## Kibana (http://localhost:5601, 로그인 없음)

왼쪽 메뉴 > Discover. `logs` data view 는 `kibana-setup` 컨테이너가 만들어 둔다. 처음 뜨는 데 1~2분 걸린다.
오른쪽 위 시간 범위를 넓히지 않으면 빈 화면일 수 있다.

검색창(KQL) 예

| 찾는 것 | 입력 |
|---|---|
| 에러 | `level : "ERROR"` |
| nginx 500 | `log_type : "nginx" and http.response.status_code : 500` |
| 3초 넘게 걸린 요청 | `app.ms > 3000` |

왼쪽 필드 이름을 누르면 값의 분포가 나오고, `+` 로 표의 컬럼에 추가한다.

## 10강 로깅

| 해 볼 것 | 방법 |
|---|---|
| 앱 로그 설정 보기 | `app/main.py` 의 `JsonFormatter`, `docker compose logs app` |
| 로그가 흘러가는 길 | `init/filebeat`, `init/logstash` 설정 읽기 |
| Elasticsearch 에서 찾기 | `curl 'localhost:9200/logs-*/_search?q=log_type:app&size=3&pretty'` |
| Loki 에서 찾기 (Explore) | `{log_type="app", level="ERROR"}`, `{log_type="nginx"} \|= "/db/slow"` |

## 11강 모니터링

Explore 에서 PromQL 로 먼저 보고, 대시보드 패널로 옮긴다.

| 보는 것 | PromQL |
|---|---|
| 초당 요청 수 | `sum by (path, status) (rate(http_requests_total[1m]))` |
| 95% 응답 시간 | `histogram_quantile(0.95, sum by (le, path) (rate(http_request_duration_seconds_bucket[1m])))` |
| 커넥션 풀 | `db_pool_checked_out`, `db_pool_size` |
| 메모리 | `process_resident_memory_bytes{job="dev-guide-python-app"}` |
| CPU | `rate(process_cpu_seconds_total{job="dev-guide-python-app"}[1m])` |

### 일부러 망가뜨리기

```bash
# 커넥션 풀 소진 : 풀 5개, 대기 3초 -> 10개를 보내면 5개는 500
for i in $(seq 1 10); do curl -s -o /dev/null -w "%{http_code} %{time_total}\n" 'localhost/db/slow?seconds=5' & done; wait

# 메모리 소진 : 512MB 에서 컨테이너가 죽고 다시 뜬다 (요청은 502)
curl -i localhost/heap-full

# 스택 오버플로 : 500, 로그에 traceback
curl -i localhost/stack-overflow
```

### 수집 주기

`init/prometheus/prometheus.yml` 의 `scrape_interval` 을 1s 에서 15s 로 바꾸고 `docker compose restart prometheus`.
풀 소진처럼 몇 초 만에 끝나는 일은 수집 사이에 지나가 그래프에 안 보일 수 있다.

## Spring repo 와 다른 점

- 앱도 컨테이너로 띄운다. Python 은 JVM 의 `-Xmx` 같은 힙 상한이 없어서 컨테이너 메모리 제한을 둔다.
  그래서 메모리를 다 쓰면 예외(OutOfMemoryError)가 아니라 프로세스가 죽는다.
- 앱 로그 파일도 filebeat 가 수집한다.
- nginx 로그 파일 이름을 `app.access.log` 로 바꿨다. 기본 이름은 stdout 으로 가는 링크라 파일로 읽을 수 없다.
- uvicorn 워커는 1개다. 여러 개면 워커마다 지표가 따로라 별도 설정(multiprocess mode)이 필요하다.
- pinpoint 와 slack 알람은 넣지 않았다. tracing 은 아래의 OTel + Jaeger 로 본다.

## 마지막: OTel 과 Jaeger

앞의 실습을 다 한 뒤, 내렸다가 파일 하나를 덧붙여 다시 올린다.

```bash
docker compose down
docker compose -f docker-compose.yml -f docker-compose.otel.yml up -d --build
```

Jaeger : http://localhost:16686 > Service `dev-guide-python-app` > Find Traces

```
app (OTel SDK) --OTLP :4317--> jaeger
```

| 해 볼 것 | 보이는 것 |
|---|---|
| `curl 'localhost/sample?id=1'` | 요청 안에 `connect` 와 `SELECT` 구간 |
| `curl -X POST localhost/order` | 내가 만든 함수의 호출 트리. `calculate_price` 아래 `SELECT` 20개(N+1), `send_notification` 0.3초 |
| `/db/slow?seconds=4` 를 7개 동시에 | 성공은 `SELECT` 가 4초, 실패는 `connect` 가 3초이고 SQL 까지 못 감 (풀 고갈) |
| Kibana 에서 `app.trace_id : *` | 로그의 `app.trace_id` 를 Jaeger 오른쪽 위 검색창에 넣으면 그 요청의 트레이스 |

- 켜는 방법은 `docker-compose.otel.yml` 에 있다. SQLAlchemy 와 logging 은 `opentelemetry-instrument` 로 감싸기만 하면 된다.
- 내가 만든 함수는 자동으로 안 잡힌다. `app/main.py` 의 `@tracer.start_as_current_span(...)` 처럼 표시한다.
- FastAPI 는 요청 로그에도 trace_id 가 남도록 `app/main.py` 맨 아래에서 직접 붙인다.
- 여기서는 앱이 Jaeger 로 바로 보낸다. 실제로는 중간에 OTel Collector 를 두는 경우가 많다.
- 끌 때: `docker compose -f docker-compose.yml -f docker-compose.otel.yml down`

## Jaeger 대신 Grafana 에서 보기 (Tempo)

```bash
docker compose -f docker-compose.yml -f docker-compose.tempo.yml up -d --build
docker compose restart nginx
```

```
app (OTel SDK) --OTLP :4317--> tempo <-- grafana
```

| 해 볼 것 | 방법 |
|---|---|
| 트레이스 찾기 | Grafana > Explore > Tempo > Search, Service Name `dev-guide-python-app` |
| 트레이스 → 로그 | 트레이스의 span 옆 로그 링크 |
| 로그 → 트레이스 | Explore > Loki 에서 `{job="logstash"} \|= "trace_id"`, 줄을 펼쳐 `trace_id` 링크 |

