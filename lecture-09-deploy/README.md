# lecture 09 - 배포

"새 버전을 올리는 동안 사용자는 어떻게 되나?"

```
deploy.py (동시 8명이 계속 요청) -> nginx :8090 -> app1 :8091
                                              -> app2 :8092
```

## 실행

```bash
docker compose up -d
python deploy.py all      # 또는 1 ~ 5 하나씩
docker compose logs app1  # 종료할 때 무슨 일이 있었는지
docker compose down
```

표준 라이브러리만 써서 pip 설치는 필요 없다.

## 단계와 결과

실패 건수는 노트북에서 3번 돌린 값이다. 환경마다 달라진다.

| 단계 | 하는 일 | 실패 |
|---|---|---|
| 1 | 두 대를 동시에 재시작 | 88 ~ 93 |
| 2 | 한 대씩 재시작, health check 없음 | 114 ~ 115 |
| 3 | LB 에서 빼기 + health check, graceful shutdown 없음 | 6 ~ 8 |
| 4 | LB 에서 빼기 + health check, graceful shutdown 있음 | 0 |
| 5 | blue/green, canary 9:1, 롤백 | 0 |

- 2 가 1 보다 나을 게 없는 이유: 첫 서버가 아직 준비 중(503)인데 다음 서버를 내린다.
- 3 의 실패(502): LB 에서 빼도 이미 보낸 요청은 그 서버에서 처리 중인데, 바로 종료해서 끊긴다.

## graceful shutdown

종료 신호(SIGTERM)를 받았을 때 (`app.py` 의 `on_sigterm`)

1. 새 요청을 받지 않는다 (`server.shutdown()`)
2. 처리 중인 요청은 끝낸다 (`server.server_close()`, `daemon_threads = False`)
3. 종료한다

유예 시간(`stop_grace_period`, docker 기본 10초 / k8s 기본 30초)이 지나면 SIGKILL 로 강제 종료된다.
그래서 가장 오래 걸리는 요청보다 유예 시간이 길어야 한다.

확인할 것
- SIGTERM 이 앱까지 오는가. 셸 스크립트나 `CMD python app.py`(셸 형식)로 띄우면 셸이 받고 끝날 수 있다.
- 프레임워크 설정. gunicorn `--graceful-timeout`, uvicorn `--timeout-graceful-shutdown`, Spring Boot `server.shutdown=graceful`

## 실제 환경과 다른 점

- nginx 오픈소스에는 능동 health check 가 없어서 스크립트가 직접 확인하고 서버 목록을 바꾼다.
  클라우드 LB 나 k8s(readiness probe)는 이 일을 대신 해 준다.
- k8s 는 서비스에서 빼는 것과 SIGTERM 이 동시에 진행되어서, `preStop` 에서 잠깐 기다리게 하기도 한다.
- 이 순서를 여러 서버에 대신 해 주는 것이 Ansible, k8s 같은 도구다.
