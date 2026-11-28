import http from "k6/http";
import { sleep } from "k6";

export const BASE_URL = __ENV.BASE_URL || "http://nginx";
export const TREND_STATS = ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max", "count"];

export function createOpenShowtime(rows, cols, title) {
  const body = JSON.stringify({
    title: title,
    hall: "Bench",
    rows: rows,
    cols: cols,
    price: 1000,
    sale_opens_at: new Date(Date.now() - 1000).toISOString(),
  });
  const created = http.post(`${BASE_URL}/api/admin/showtimes`, body, { headers: { "Content-Type": "application/json" } });
  if (created.status !== 201) {
    throw new Error(`create showtime failed: ${created.status} ${created.body}`);
  }
  return created.json("id");
}

export function waitOpen(showtimeId, timeoutSeconds) {
  const deadline = Date.now() + timeoutSeconds * 1000;
  while (Date.now() < deadline) {
    const response = http.get(`${BASE_URL}/api/tickets/showtimes/${showtimeId}/seats`, { tags: { phase: "setup" } });
    if (response.status === 200) {
      return;
    }
    sleep(0.2);
  }
  throw new Error(`showtime ${showtimeId} did not open`);
}

export function reserve(showtimeId, userId, seats, tags) {
  return http.post(
    `${BASE_URL}/api/tickets/showtimes/${showtimeId}/reservations`,
    JSON.stringify({ seats: seats.map(([row, col]) => ({ row: row, col: col })) }),
    { headers: { "Content-Type": "application/json", "X-User-Id": userId }, tags: tags, responseCallback: http.expectedStatuses(202, 409) },
  );
}

export function summaryFile(name) {
  return `${__ENV.RESULTS_DIR || "/results"}/${name}-${__ENV.LABEL || "run"}.json`;
}
