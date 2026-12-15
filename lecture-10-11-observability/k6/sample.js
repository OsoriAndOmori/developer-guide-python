// 실행 : docker compose run --rm k6
import http from "k6/http";
import { check } from "k6";

export let options = {
    duration: "10s", // 10초 동안 실행
    vus: 10,         // 동시 사용자는 10명
};

export default function () {
    let res = http.get("http://nginx/sample?id=1");
    check(res, { "status was 200": (r) => r.status == 200 });
}
