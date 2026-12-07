import test from "node:test";
import assert from "node:assert/strict";
import { webcrypto, generateKeyPairSync, privateDecrypt, createDecipheriv, constants } from "node:crypto";
import "../booking-rules.js";
import "../api.js";

if (!globalThis.crypto) globalThis.crypto = webcrypto;
const API = globalThis.SJTU_API;

test("generateSessionKey 长度为 16 且不含 '0'", () => {
  const allowed = new Set("123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ");
  for (let i = 0; i < 50; i++) {
    const key = API.generateSessionKey();
    assert.equal(key.length, 16);
    assert.equal(key.includes("0"), false);
    for (const ch of key) assert.ok(allowed.has(ch));
  }
});

test("rsaEncryptB64 使用随机生成 RSA 密钥对可完整解密还原", () => {
  const { publicKey, privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    publicKeyEncoding: { type: "spki", format: "der" },
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
  });
  const pubB64 = publicKey.toString("base64");
  const cipherB64 = API.rsaEncryptB64("ABCDEFGH12345678", pubB64);
  const cipherBuf = Buffer.from(cipherB64, "base64");
  assert.equal(cipherBuf.length, 256);

  const plain = privateDecrypt(
    { key: privateKey, padding: constants.RSA_PKCS1_PADDING },
    cipherBuf,
  ).toString("utf8");
  assert.equal(plain, "ABCDEFGH12345678");
});

test("默认学校公钥加密产出 256 字节密文", () => {
  const cipherB64 = API.rsaEncryptB64("1796270909447");
  assert.equal(Buffer.from(cipherB64, "base64").length, 256);
});

test("aesGcmEncrypt 输出格式与解密还原一致", async () => {
  const key = "ABCDEFGH12345678";
  const iv = Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
  const plain = JSON.stringify({ hello: "世界", spaces: [{ venuePrice: 40 }] });
  const encoded = await API.aesGcmEncrypt(plain, key, iv);
  const parts = encoded.split(".");
  assert.equal(parts.length, 2);

  const ivBuf = Buffer.from(parts[0], "base64");
  const ctAndTag = Buffer.from(parts[1], "base64");
  assert.equal(ivBuf.length, 12);
  assert.equal(ctAndTag.length, Buffer.byteLength(plain, "utf8") + 16);

  const ct = ctAndTag.subarray(0, ctAndTag.length - 16);
  const tag = ctAndTag.subarray(ctAndTag.length - 16);
  const decipher = createDecipheriv("aes-128-gcm", Buffer.from(key, "utf8"), ivBuf);
  decipher.setAuthTag(tag);
  const decrypted = Buffer.concat([decipher.update(ct), decipher.final()]).toString("utf8");
  assert.equal(decrypted, plain);
});

test("buildSpaces、buildOrderPayload、classifyConfirmResponse 与 evaluateOrderDetail 符合协议规范", () => {
  const field = {
    fieldId: "ff686d7c-c846-4400-84ea-bae06ca9c5f4",
    fieldName: "场地6",
    fieldDetailStatus: "3",
    priceList: [
      { count: 1, sign: "SIGN_PLACEHOLDER", price: "7", status: 0 },
      ...Array.from({ length: 14 }, () => ({ count: 1, sign: "SIGN_PLACEHOLDER", price: "7", status: -1 })),
    ],
  };
  const motion = {
    id: "19f69e5c-872f-4fbb-b9fe-70d6337c2d93",
    name: "网球",
    tension: "3",
  };
  const dateStr = "2026-12-06";
  const spaces = API.buildSpaces(field, 7);
  const jsPayload = JSON.stringify(API.buildOrderPayload("0c6edc93-87ac-41b0-9895-6b66fda93fe5", motion, dateStr, spaces));
  const expectedPayload = JSON.stringify({
    venTypeId: "19f69e5c-872f-4fbb-b9fe-70d6337c2d93",
    venueId: "0c6edc93-87ac-41b0-9895-6b66fda93fe5",
    fieldType: "网球",
    returnUrl: "https://sports.sjtu.edu.cn/#/paymentResult/1",
    scheduleDate: "2026-12-06",
    week: "0",
    spaces: [
      {
        count: 1,
        sign: "SIGN_PLACEHOLDER",
        venuePrice: "7",
        status: 1,
        scheduleTime: "07:00-08:00",
        subSitename: "场地6",
        subSiteId: "ff686d7c-c846-4400-84ea-bae06ca9c5f4",
        tensity: "3",
        venueNum: 1,
      },
    ],
    tenSity: "非常紧张",
  });
  assert.equal(jsPayload, expectedPayload);

  const samples = [
    { code: 0, data: "ord-1" },
    { code: 1002, msg: "captcha" },
    { code: 1003, msg: "clickWord" },
    { code: 10001, msg: "请完善个人信息" },
    { code: 500, msg: "请求过于频繁，请稍后再试" },
    { code: 500, msg: "服务器错误，请联系管理员" },
    { msg: "missing code" },
    { code: null, msg: "null code" },
    { code: "", msg: "empty code" },
    { code: false, msg: "bool code" },
  ];
  assert.deepEqual(
    samples.map(s => API.classifyConfirmResponse(s)),
    ["success", "captcha", "captcha", "profile", "rate", "taken_or_other", "unknown", "unknown", "unknown", "unknown"],
  );
  assert.deepEqual(
    samples.map(s => API.isServerError(s)),
    [false, false, false, false, true, true, false, false, false, false],
  );

  const orderIdSamples = [" ord-1 ", 12345, "", "  ", null, true, false, [], {}];
  assert.deepEqual(
    orderIdSamples.map(v => API.normalizeOrderId(v)),
    ["ord-1", "12345", "", "", "", "", "", "", ""],
  );

  const expectedOrder = {
    venueId: "venue-east",
    targetDate: "2026-12-10",
    scheduleTime: "20:00-21:00",
    fieldName: "场地4",
    fieldId: "field-4",
  };
  const validDetail = {
    venueid: "venue-east",
    orderstateid: "1",
    space: [{ scheduleDate: "2026-12-10 00:00:00", scheduleTime: "20:00-21:00", subSitename: "场地4", subSiteId: "field-4" }],
  };
  const detailSamples = [
    { code: 0, data: validDetail },
    { code: 0, data: { ...validDetail, space: [{ ...validDetail.space[0], scheduleTime: "20:00 - 21:00" }] } },
    { code: 0, data: { ...validDetail, orderstateid: "0" } },
    { code: 0, data: { ...validDetail, orderstateid: "2" } },
    { code: 0, data: { ...validDetail, orderstateid: "23" } },
    { code: 0, data: { ...validDetail, orderstateid: "99" } },
    { code: 0, data: { ...validDetail, venueid: "other-venue" } },
    { code: 0, data: { ...validDetail, space: [{ ...validDetail.space[0], scheduleTime: "19:00-20:00" }] } },
    { code: 0, data: { ...validDetail, space: [{ ...validDetail.space[0], subSiteId: "field-9" }] } },
    { code: 500, data: validDetail },
    null,
  ];
  assert.deepEqual(
    detailSamples.map(d => API.evaluateOrderDetail(d, expectedOrder)),
    [
      { status: "confirmed", verified: true, orderState: "1", reason: "" },
      { status: "confirmed", verified: true, orderState: "1", reason: "" },
      { status: "unpaid", verified: true, orderState: "0", reason: "" },
      { status: "cancelled", verified: false, orderState: "2", reason: "订单已取消或支付超时" },
      { status: "cancelled", verified: false, orderState: "23", reason: "订单已取消或支付超时" },
      { status: "unknown_state", verified: false, orderState: "99", reason: "未知订单状态码：99" },
      { status: "mismatch", verified: false, orderState: "1", reason: "场馆不一致" },
      { status: "mismatch", verified: false, orderState: "1", reason: "日期、时段或场地不一致" },
      { status: "mismatch", verified: false, orderState: "1", reason: "日期、时段或场地不一致" },
      { status: "unverified", verified: false, orderState: "", reason: "订单详情返回格式异常" },
      { status: "unverified", verified: false, orderState: "", reason: "订单详情返回格式异常" },
    ],
  );
});

test("confirmOrder 遇 HTTP 502 非 JSON 不误判为登录失效", async () => {
  const origFetch = globalThis.fetch;
  const origStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => "d-test", setItem: () => {} };
  globalThis.fetch = async () => ({
    status: 502,
    url: "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder",
    headers: new Map(),
    text: async () => "<html>502 Bad Gateway</html>",
  });
  try {
    const res = await API.confirmOrder({ venTypeId: "vt-1", spaces: [] });
    assert.equal(res.kind, "loading");
    assert.match(res.message, /HTTP 502/);
  } finally {
    globalThis.fetch = origFetch;
    globalThis.localStorage = origStorage;
  }
});

test("verifyAndOpenOrder 瞬时失败最多重试 3 次后可核实成功", async () => {
  const origFetch = globalThis.fetch;
  const origStorage = globalThis.localStorage;
  let calls = 0;
  const waits = [];
  globalThis.localStorage = { getItem: () => "d-test", setItem: () => {} };
  globalThis.fetch = async () => {
    calls++;
    if (calls < 3) {
      return {
        status: 500,
        url: "https://sports.sjtu.edu.cn/venue/personal/personalOrderDetail",
        headers: new Map(),
        text: async () => JSON.stringify({ code: 500, data: null }),
      };
    }
    return {
      status: 200,
      url: "https://sports.sjtu.edu.cn/venue/personal/personalOrderDetail",
      headers: new Map(),
      text: async () => JSON.stringify({
        code: 0,
        data: {
          venueid: "venue-east",
          orderstateid: "1",
          space: [{ scheduleDate: "2026-12-10", scheduleTime: "20:00-21:00", subSitename: "场地4", subSiteId: "field-4" }],
        },
      }),
    };
  };
  try {
    const res = await API.verifyAndOpenOrder(
      "ord-1",
      { venueId: "venue-east", targetDate: "2026-12-10", scheduleTime: "20:00-21:00", fieldName: "场地4", fieldId: "field-4" },
      { wait: async ms => { waits.push(ms); } },
    );
    assert.equal(calls, 3);
    assert.deepEqual(waits, [1000, 1000]);
    assert.equal(res.verified, true);
    assert.equal(res.verifyStatus, "confirmed");
    assert.equal(res.orderState, "1");
  } finally {
    globalThis.fetch = origFetch;
    globalThis.localStorage = origStorage;
  }
});

test("confirmOrder 缺少结果码时返回 responseKind=unknown", async () => {
  const origFetch = globalThis.fetch;
  const origStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => "d-test", setItem: () => {} };
  globalThis.fetch = async () => ({
    status: 500,
    url: "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder",
    headers: new Map(),
    text: async () => JSON.stringify({ message: "Internal Server Error" }),
  });
  try {
    const res = await API.confirmOrder({ venTypeId: "vt-1", spaces: [] });
    assert.equal(res.kind, "ready");
    assert.equal(res.responseKind, "unknown");
  } finally {
    globalThis.fetch = origFetch;
    globalThis.localStorage = origStorage;
  }
});

test("confirmOrder 遇 HTTP 200 非 JSON 响应返回 loading 而非 login", async () => {
  const origFetch = globalThis.fetch;
  const origStorage = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => "d-test", setItem: () => {} };
  try {
    for (const body of ["", "<html>gateway</html>"]) {
      globalThis.fetch = async () => ({
        status: 200,
        url: "https://sports.sjtu.edu.cn/venue/personal/ConfirmOrder",
        headers: new Map(),
        text: async () => body,
      });
      const res = await API.confirmOrder({ venTypeId: "vt-1", spaces: [] });
      assert.equal(res.kind, "loading");
      assert.match(res.message, /HTTP 200/);
    }
  } finally {
    globalThis.fetch = origFetch;
    globalThis.localStorage = origStorage;
  }
});
