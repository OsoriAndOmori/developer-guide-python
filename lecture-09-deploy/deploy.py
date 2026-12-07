"""요청을 계속 보내면서 배포하고, 그동안 성공 / 실패를 센다.

사용법: python deploy.py 1   (1 ~ 5, 또는 all)
"""
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
APPS = ["app1", "app2"]
HEALTH = {"app1": "http://127.0.0.1:8091/health", "app2": "http://127.0.0.1:8092/health"}
LB_URL = "http://127.0.0.1:8090/work"


def compose(*args):
    subprocess.run(["docker", "compose", *args], cwd=HERE, check=True, capture_output=True)


def lb(app1="", app2=""):
    """LB 의 서버 목록을 바꾸고 reload. 옵션: "" / "down" / "weight=9" """
    lines = [f"    server {name}:8000 max_fails=0{' ' + opt if opt else ''};"
             for name, opt in (("app1", app1), ("app2", app2))]
    (HERE / "nginx" / "upstream.conf").write_text("upstream app {\n    zone app 64k;\n" + "\n".join(lines) + "\n}\n")
    compose("exec", "-T", "nginx", "nginx", "-s", "reload")
    time.sleep(0.5)


def set_version(app, version):
    (HERE / "deploy" / f"{app}.version").write_text(version + "\n")


def set_graceful(on):
    (HERE / "deploy" / "graceful").write_text("on\n" if on else "off\n")


def restart(*apps):
    compose("restart", *apps)  # SIGTERM 을 보내고, 끝나면 다시 띄운다


def wait_ready(app):
    for _ in range(100):
        try:
            urllib.request.urlopen(HEALTH[app], timeout=1)
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"{app} 이 준비되지 않음")


def reset():
    set_graceful(True)
    for app in APPS:
        set_version(app, "v1")
    restart(*APPS)
    for app in APPS:
        wait_ready(app)
    lb()


class Traffic:
    """동시 8명이 쉬지 않고 요청한다."""

    def __enter__(self):
        self.counts, self.lock, self.stop = Counter(), threading.Lock(), threading.Event()
        self.threads = [threading.Thread(target=self.run) for _ in range(8)]
        for t in self.threads:
            t.start()
        time.sleep(2)
        return self

    def run(self):
        while not self.stop.is_set():
            try:
                with urllib.request.urlopen(LB_URL, data=b"", timeout=10) as res:
                    key = "성공 " + json.load(res)["version"]
            except urllib.error.HTTPError as e:
                key = f"실패 {e.code}"
                time.sleep(0.2)
            except OSError:
                key = "실패 연결오류"
                time.sleep(0.2)
            with self.lock:
                self.counts[key] += 1

    def report(self, title):
        """지난 report 이후의 결과를 출력하고 비운다."""
        with self.lock:
            counts, self.counts = self.counts, Counter()
        failed = sum(n for k, n in counts.items() if k.startswith("실패"))
        detail = ", ".join(f"{k}: {n}" for k, n in sorted(counts.items()))
        print(f"  {title:<24} 실패 {failed:>3}건  |  {detail}")

    def __exit__(self, *exc):
        self.stop.set()
        for t in self.threads:
            t.join()


def all_at_once():
    print("\n[1] 두 대를 동시에 v2 로 재시작")
    set_graceful(False)
    with Traffic() as traffic:
        for app in APPS:
            set_version(app, "v2")
        restart(*APPS)
        time.sleep(5)
        traffic.report("배포 전체")


def naive_rolling():
    print("\n[2] 한 대씩 재시작 (LB 에서 빼지 않고, health check 도 안 함)")
    set_graceful(False)
    with Traffic() as traffic:
        for app in APPS:
            set_version(app, "v2")
            restart(app)
        time.sleep(5)
        traffic.report("배포 전체")


def drain_and_health_check(graceful):
    set_graceful(graceful)
    with Traffic() as traffic:
        for app in APPS:
            lb(**{app: "down"})      # 1. LB 에서 빼기
            set_version(app, "v2")
            restart(app)             # 2. 교체 (graceful 이면 처리 중인 요청을 끝내고 내려감)
            wait_ready(app)          # 3. health check 통과 확인
            lb()                     # 4. LB 에 다시 넣기
        time.sleep(2)
        traffic.report("배포 전체")


def without_graceful():
    print("\n[3] LB 에서 빼고 + health check, graceful shutdown 없음")
    drain_and_health_check(graceful=False)


def with_graceful():
    print("\n[4] LB 에서 빼고 + health check, graceful shutdown 있음")
    drain_and_health_check(graceful=True)


def blue_green():
    print("\n[5] blue/green, canary, 롤백 (app1 = blue, app2 = green)")
    lb(app2="down")
    with Traffic() as traffic:
        traffic.report("blue 만 서비스")
        set_version("app2", "v2")
        restart("app2")
        wait_ready("app2")
        traffic.report("green 에 v2 배포 중")
        lb(app1="weight=9", app2="weight=1")
        time.sleep(6)
        traffic.report("canary 9:1")
        lb(app1="down")
        time.sleep(4)
        traffic.report("green 으로 전환")
        lb(app2="down")
        time.sleep(4)
        traffic.report("blue 로 롤백")


STEPS = {"1": all_at_once, "2": naive_rolling, "3": without_graceful,
         "4": with_graceful, "5": blue_green}

if __name__ == "__main__":
    choice = sys.argv[1] if len(sys.argv) > 1 else "all"
    if choice != "all" and choice not in STEPS:
        sys.exit(__doc__)
    try:
        for key, step in STEPS.items():
            if choice in (key, "all"):
                reset()
                step()
    finally:
        reset()  # 파일과 서버를 처음 상태(v1)로
