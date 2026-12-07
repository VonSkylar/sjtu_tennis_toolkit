import test from "node:test";
import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import "../booking-rules.js";

test("content.js 截止后仍允许 api_verify_order，且 unknown 响应保持 binding.submitted 锁定", async () => {
  const readExt = rel => readFileSync(new URL("../" + rel, import.meta.url), "utf8");
  let messageListener = null;
  let verifyCalls = 0;
  let confirmCalls = 0;
  const venueId = globalThis.SJTU_BOOKING_RULES.venues.east.id;
  const sandbox = {
    URL,
    Date,
    crypto: webcrypto,
    document: { body: { innerText: "" }, querySelectorAll: () => [] },
    location: { href: `https://sports.sjtu.edu.cn/pc/?locale=zh#/apointmentDetails/1/${venueId}/%25E5%2585%25A8%25E9%2583%25A8/0` },
    addEventListener: () => {},
    getComputedStyle: () => ({ visibility: "visible", display: "block" }),
    MutationObserver: class { observe() {} disconnect() {} },
    chrome: {
      runtime: {
        id: "ext-test",
        sendMessage: async () => ({ ok: true, data: { ok: true } }),
        onMessage: { addListener: fn => { messageListener = fn; } },
      },
    },
  };
  vm.runInNewContext(readExt("booking-rules.js"), sandbox);
  vm.runInNewContext(readExt("route.js"), sandbox);
  sandbox.SJTU_PROBES = { geometry: { courtCount: 8 }, notice: () => "" };
  sandbox.SJTU_API = {
    queryCandidates: async () => ({
      kind: "ready",
      fieldCount: 1,
      fields: [{ fieldId: "f-4", fieldName: "场地4", fieldDetailStatus: "3", priceList: [{ status: 0 }] }],
      candidates: [{ hour: "21:00", court: 4, fieldId: "f-4" }],
    }),
    slotAvailable: () => true,
    buildSpaces: () => [{}],
    buildOrderPayload: () => ({}),
    confirmOrder: async () => {
      confirmCalls++;
      return { kind: "ready", code: undefined, msg: "网关异常", data: null, responseKind: "unknown", serverError: false, dailyLimit: false };
    },
    verifyAndOpenOrder: async orderId => {
      verifyCalls++;
      return { kind: "ready", orderId, verified: true, verifyStatus: "confirmed", orderState: "1", reason: "" };
    },
  };
  vm.runInNewContext(readExt("content.js"), sandbox);

  const sendToContent = msg => new Promise(resolve => {
    const ret = messageListener(msg, { id: "ext-test" }, reply => setImmediate(() => resolve(reply)));
    if (!ret) return;
  });

  const hello = await sendToContent({ type: "AGENT_HELLO" });
  const docId = hello.documentId;

  // 1. Expired deadline: api_submit is blocked by DEADLINE, api_verify_order still runs.
  await sendToContent({ type: "AGENT_BIND", runId: "run-expired", deadline: Date.now() - 1000 });
  const expiredSubmit = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-expired",
    commandId: "c-exp-submit",
    seq: 1,
    documentId: docId,
    action: "api_submit",
    venueId,
    fieldId: "f-4",
    slot: { hour: "21:00", court: "场地4" },
  });
  assert.equal(expiredSubmit.ok, false);
  assert.equal(expiredSubmit.error, "DEADLINE");

  const verifyAfterDeadline = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-expired",
    commandId: "c-exp-verify",
    seq: 2,
    documentId: docId,
    action: "api_verify_order",
    orderId: "ord-late-1",
    apiVenueId: "venue-east",
    targetDate: "2026-12-10",
    scheduleTime: "21:00-22:00",
    fieldName: "场地4",
    fieldId: "f-4",
  });
  assert.equal(verifyAfterDeadline.ok, true);
  assert.equal(verifyAfterDeadline.verifyStatus, "confirmed");
  assert.equal(verifyCalls, 1);

  // 2. Unknown confirm response keeps binding.submitted locked.
  await sendToContent({ type: "AGENT_BIND", runId: "run-unknown", deadline: Date.now() + 60000 });
  await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-unknown",
    commandId: "c-grid",
    seq: 1,
    documentId: docId,
    action: "api_grid",
    venueId,
    motionTypeId: "mt-1",
    targetDate: "2026-12-10",
    apiVenueId: "venue-east",
    dateId: "d-1",
    times: ["21:00-22:00"],
    courts: [4],
  });
  const firstSubmit = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-unknown",
    commandId: "c-sub-1",
    seq: 2,
    documentId: docId,
    action: "api_submit",
    venueId,
    apiVenueId: "venue-east",
    motionType: { id: "mt-1", name: "网球", tension: "3" },
    targetDate: "2026-12-10",
    fieldId: "f-4",
    slot: { hour: "21:00", court: "场地4" },
  });
  assert.equal(firstSubmit.ok, true);
  assert.equal(firstSubmit.responseKind, "unknown");
  const secondSubmit = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-unknown",
    commandId: "c-sub-2",
    seq: 3,
    documentId: docId,
    action: "api_submit",
    venueId,
    apiVenueId: "venue-east",
    motionType: { id: "mt-1", name: "网球", tension: "3" },
    targetDate: "2026-12-10",
    fieldId: "f-4",
    slot: { hour: "21:00", court: "场地4" },
  });
  assert.equal(secondSubmit.kind, "unknown");
  assert.equal(secondSubmit.clicked, false);
  assert.equal(confirmCalls, 1);

  // 3. Non-JSON loading response from confirmOrder also keeps binding.submitted locked.
  sandbox.SJTU_API.confirmOrder = async () => {
    confirmCalls++;
    return { kind: "loading", message: "接口返回非 JSON 响应（HTTP 200），服务端异常" };
  };
  await sendToContent({ type: "AGENT_BIND", runId: "run-nonjson", deadline: Date.now() + 60000 });
  await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-nonjson",
    commandId: "c-nj-grid",
    seq: 1,
    documentId: docId,
    action: "api_grid",
    venueId,
    motionTypeId: "mt-1",
    targetDate: "2026-12-10",
    apiVenueId: "venue-east",
    dateId: "d-1",
    times: ["21:00-22:00"],
    courts: [4],
  });
  const firstNonJson = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-nonjson",
    commandId: "c-nj-sub-1",
    seq: 2,
    documentId: docId,
    action: "api_submit",
    venueId,
    apiVenueId: "venue-east",
    motionType: { id: "mt-1", name: "网球", tension: "3" },
    targetDate: "2026-12-10",
    fieldId: "f-4",
    slot: { hour: "21:00", court: "场地4" },
  });
  assert.equal(firstNonJson.kind, "loading");
  const secondNonJson = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-nonjson",
    commandId: "c-nj-sub-2",
    seq: 3,
    documentId: docId,
    action: "api_submit",
    venueId,
    apiVenueId: "venue-east",
    motionType: { id: "mt-1", name: "网球", tension: "3" },
    targetDate: "2026-12-10",
    fieldId: "f-4",
    slot: { hour: "21:00", court: "场地4" },
  });
  assert.equal(secondNonJson.kind, "unknown");
  assert.equal(secondNonJson.clicked, false);
  assert.equal(confirmCalls, 2);
});

test("content.js 订单栏校验必须匹配日期，日期不符拒绝 open_order", async () => {
  const readExt = rel => readFileSync(new URL("../" + rel, import.meta.url), "utf8");
  let messageListener = null;
  const venueId = globalThis.SJTU_BOOKING_RULES.venues.east.id;
  const body = { tagName: "BODY", children: [], parentElement: null, innerText: "" };
  const card = { tagName: "DIV", children: [], parentElement: body, innerText: "2026-12-09 场地4 21:00-22:00", getBoundingClientRect: () => ({ width: 200, height: 30 }) };
  const leaf = { tagName: "SPAN", children: [], parentElement: card, innerText: "2026-12-09 场地4 21:00-22:00", getBoundingClientRect: () => ({ width: 200, height: 24 }) };
  card.children.push(leaf);
  body.children.push(card);
  const allNodes = [card, leaf];
  const sandbox = {
    URL,
    Date,
    crypto: webcrypto,
    document: { body, querySelectorAll: sel => (sel === "body *" ? allNodes : []) },
    location: { href: `https://sports.sjtu.edu.cn/pc/?locale=zh#/apointmentDetails/1/${venueId}/%25E5%2585%25A8%25E9%2583%25A8/0` },
    addEventListener: () => {},
    getComputedStyle: () => ({ visibility: "visible", display: "block" }),
    MutationObserver: class { observe() {} disconnect() {} },
    chrome: {
      runtime: {
        id: "ext-test",
        sendMessage: async () => ({ ok: true, data: { ok: true } }),
        onMessage: { addListener: fn => { messageListener = fn; } },
      },
    },
  };
  vm.runInNewContext(readExt("booking-rules.js"), sandbox);
  vm.runInNewContext(readExt("route.js"), sandbox);
  sandbox.SJTU_PROBES = { geometry: { courtCount: 8 }, notice: () => "" };
  sandbox.SJTU_API = {};
  vm.runInNewContext(readExt("content.js"), sandbox);

  const sendToContent = msg => new Promise(resolve => {
    const ret = messageListener(msg, { id: "ext-test" }, reply => setImmediate(() => resolve(reply)));
    if (!ret) return;
  });
  const hello = await sendToContent({ type: "AGENT_HELLO" });
  const docId = hello.documentId;
  await sendToContent({ type: "AGENT_BIND", runId: "run-date", deadline: Date.now() + 60000 });

  const mismatchRes = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-date",
    commandId: "c-date-mismatch",
    seq: 1,
    documentId: docId,
    action: "open_order",
    venueId,
    slot: { date: "2026-12-10", hour: "21:00", court: "场地4" },
  });
  assert.equal(mismatchRes.kind, "unavailable");
  assert.match(mismatchRes.message, /不一致/);

  // Matching date passes selected() check and moves on to wait for "立即下单" button.
  const matchRes = await sendToContent({
    type: "AGENT_COMMAND",
    runId: "run-date",
    commandId: "c-date-match",
    seq: 2,
    documentId: docId,
    action: "open_order",
    venueId,
    slot: { date: "2026-12-09", hour: "21:00", court: "场地4" },
  });
  assert.equal(matchRes.kind, "loading");
  assert.match(matchRes.message, /立即下单/);
});
