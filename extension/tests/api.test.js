import test from "node:test";
import assert from "node:assert/strict";
import { webcrypto, generateKeyPairSync, privateDecrypt, createDecipheriv, constants } from "node:crypto";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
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

test("buildSpaces、buildOrderPayload 与 classifyConfirmResponse 与 Python 版逐字一致", () => {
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

  const samples = [
    { code: 0, data: "ord-1" },
    { code: 1002, msg: "captcha" },
    { code: 1003, msg: "clickWord" },
    { code: 10001, msg: "请完善个人信息" },
    { code: 500, msg: "请求过于频繁，请稍后再试" },
    { code: 500, msg: "服务器错误，请联系管理员" },
  ];
  const jsClassified = samples.map(s => API.classifyConfirmResponse(s));

  const script = [
    "import datetime as dt, json, sys",
    "from sjtu_tennis_toolkit.api.payload import build_spaces, build_order_payload, classify_confirm_response, js_json",
    "inp = json.loads(sys.stdin.read())",
    "spaces = build_spaces(inp['field'], 7)",
    "payload = build_order_payload('0c6edc93-87ac-41b0-9895-6b66fda93fe5', inp['motion'], dt.date.fromisoformat(inp['dateStr']), spaces)",
    "classified = [classify_confirm_response(s) for s in inp['samples']]",
    "print(json.dumps({'payload': js_json(payload), 'classified': classified}, ensure_ascii=False))",
  ].join("\n");

  const out = spawnSync("python", ["-X", "utf8", "-c", script], {
    cwd: fileURLToPath(new URL("../../", import.meta.url)),
    input: JSON.stringify({ field, motion, dateStr, samples }),
    encoding: "utf8",
  });
  assert.equal(out.status, 0, out.stderr);
  const expected = JSON.parse(out.stdout);
  assert.equal(jsPayload, expected.payload);
  assert.deepEqual(jsClassified, expected.classified);
});
