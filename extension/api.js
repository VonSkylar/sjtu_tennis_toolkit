// Native WebCrypto/BigInt RSA+AES-GCM client for SJTU sports booking APIs.
// Reads endpoints, keys and status rules from globalThis.SJTU_BOOKING_RULES.
(() => {
  "use strict";
  const B64_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  const rules = () => globalThis.SJTU_BOOKING_RULES;
  const apiRules = () => rules().api;

  function bytesToBase64(bytes) {
    const data = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    let out = "";
    for (let i = 0; i < data.length; i += 3) {
      const a = data[i];
      const b = i + 1 < data.length ? data[i + 1] : 0;
      const c = i + 2 < data.length ? data[i + 2] : 0;
      const triple = (a << 16) | (b << 8) | c;
      out += B64_CHARS[(triple >> 18) & 63];
      out += B64_CHARS[(triple >> 12) & 63];
      out += i + 1 < data.length ? B64_CHARS[(triple >> 6) & 63] : "=";
      out += i + 2 < data.length ? B64_CHARS[triple & 63] : "=";
    }
    return out;
  }

  function base64ToBytes(b64) {
    const clean = String(b64).replace(/\s+/g, "").replace(/=+$/, "");
    const len = clean.length;
    const outLen = (len * 3) >> 2;
    const out = new Uint8Array(outLen);
    let p = 0;
    for (let i = 0; i < len; i += 4) {
      const c0 = B64_CHARS.indexOf(clean[i]);
      const c1 = B64_CHARS.indexOf(clean[i + 1]);
      const c2 = i + 2 < len ? B64_CHARS.indexOf(clean[i + 2]) : 0;
      const c3 = i + 3 < len ? B64_CHARS.indexOf(clean[i + 3]) : 0;
      if (c0 < 0 || c1 < 0 || (i + 2 < len && c2 < 0) || (i + 3 < len && c3 < 0)) {
        throw Error("Base64 解码失败");
      }
      const triple = (c0 << 18) | (c1 << 12) | (c2 << 6) | c3;
      if (p < outLen) out[p++] = (triple >> 16) & 255;
      if (p < outLen && i + 2 < len) out[p++] = (triple >> 8) & 255;
      if (p < outLen && i + 3 < len) out[p++] = triple & 255;
    }
    return out;
  }

  function readDerNode(bytes, pos) {
    if (pos >= bytes.length) throw Error("DER 数据意外结束");
    const tag = bytes[pos++];
    let length = bytes[pos++];
    if (length & 0x80) {
      const count = length & 0x7f;
      if (count === 0 || count > 4 || pos + count > bytes.length) throw Error("DER 长度无效");
      length = 0;
      for (let i = 0; i < count; i++) length = (length << 8) | bytes[pos++];
    }
    const start = pos;
    const end = pos + length;
    if (end > bytes.length) throw Error("DER 节点越界");
    return { tag, start, end, next: end };
  }

  function bytesToBigInt(bytes) {
    let hex = "";
    for (let i = 0; i < bytes.length; i++) hex += bytes[i].toString(16).padStart(2, "0");
    return hex ? BigInt("0x" + hex) : 0n;
  }

  function bigIntToFixedBytes(value, byteLength) {
    let hex = value.toString(16);
    if (hex.length > byteLength * 2) throw Error("RSA 块长度溢出");
    hex = hex.padStart(byteLength * 2, "0");
    const out = new Uint8Array(byteLength);
    for (let i = 0; i < byteLength; i++) {
      out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
    }
    return out;
  }

  function modPow(base, exp, mod) {
    let result = 1n;
    let b = base % mod;
    let e = exp;
    while (e > 0n) {
      if (e & 1n) result = (result * b) % mod;
      e >>= 1n;
      b = (b * b) % mod;
    }
    return result;
  }

  const spkiCache = new Map();
  function parseSpkiRsaPublicKey(publicKeyB64) {
    if (spkiCache.has(publicKeyB64)) return spkiCache.get(publicKeyB64);
    const bytes = base64ToBytes(publicKeyB64);
    const spki = readDerNode(bytes, 0);
    if (spki.tag !== 0x30) throw Error("SPKI 外层不是 SEQUENCE");
    const algId = readDerNode(bytes, spki.start);
    if (algId.tag !== 0x30) throw Error("SPKI 算法标识无效");
    const bitString = readDerNode(bytes, algId.next);
    if (bitString.tag !== 0x03 || bytes[bitString.start] !== 0x00) throw Error("SPKI 公钥 BIT STRING 无效");
    const rsaSeq = readDerNode(bytes, bitString.start + 1);
    if (rsaSeq.tag !== 0x30) throw Error("RSAPublicKey 不是 SEQUENCE");
    const modNode = readDerNode(bytes, rsaSeq.start);
    const expNode = readDerNode(bytes, modNode.next);
    if (modNode.tag !== 0x02 || expNode.tag !== 0x02) throw Error("RSA 参数不是 INTEGER");
    const n = bytesToBigInt(bytes.subarray(modNode.start, modNode.end));
    const e = bytesToBigInt(bytes.subarray(expNode.start, expNode.end));
    const keyBytes = Math.ceil(n.toString(2).length / 8);
    const parsed = { n, e, keyBytes };
    spkiCache.set(publicKeyB64, parsed);
    return parsed;
  }

  function nonZeroRandomBytes(length) {
    const out = new Uint8Array(length);
    const buf = new Uint8Array(Math.max(length * 2, 32));
    let filled = 0;
    while (filled < length) {
      globalThis.crypto.getRandomValues(buf);
      for (let i = 0; i < buf.length && filled < length; i++) {
        if (buf[i] !== 0) out[filled++] = buf[i];
      }
    }
    return out;
  }

  function rsaEncryptB64(text, publicKeyB64 = apiRules().rsaPublicKeyB64) {
    const { n, e, keyBytes } = parseSpkiRsaPublicKey(publicKeyB64);
    const raw = new globalThis.TextEncoder().encode(String(text));
    const maxChunk = keyBytes - 11;
    const chunks = [];
    if (raw.length <= maxChunk) {
      chunks.push(raw);
    } else {
      for (let offset = 0; offset < raw.length; offset += maxChunk) {
        chunks.push(raw.subarray(offset, offset + maxChunk));
      }
    }
    const output = new Uint8Array(chunks.length * keyBytes);
    chunks.forEach((chunk, idx) => {
      const psLen = keyBytes - chunk.length - 3;
      const em = new Uint8Array(keyBytes);
      em[0] = 0x00;
      em[1] = 0x02;
      em.set(nonZeroRandomBytes(psLen), 2);
      em[2 + psLen] = 0x00;
      em.set(chunk, 3 + psLen);
      const cipher = modPow(bytesToBigInt(em), e, n);
      output.set(bigIntToFixedBytes(cipher, keyBytes), idx * keyBytes);
    });
    return bytesToBase64(output);
  }

  function generateSessionKey() {
    const alphabet = apiRules().sessionKeyAlphabet;
    const length = apiRules().sessionKeyLength;
    const maxIdx = alphabet.length - 1;
    const limit = Math.floor(256 / maxIdx) * maxIdx;
    const rand = new Uint8Array(length * 2);
    let out = "";
    while (out.length < length) {
      globalThis.crypto.getRandomValues(rand);
      for (let i = 0; i < rand.length && out.length < length; i++) {
        if (rand[i] < limit) out += alphabet[1 + (rand[i] % maxIdx)];
      }
    }
    return out;
  }

  async function aesGcmEncrypt(plain, key, ivBytes = null) {
    const iv = ivBytes
      ? (ivBytes instanceof Uint8Array ? ivBytes : new Uint8Array(ivBytes))
      : globalThis.crypto.getRandomValues(new Uint8Array(12));
    if (iv.length !== 12) throw Error("AES-GCM IV 必须为 12 字节");
    const encoder = new globalThis.TextEncoder();
    const keyBytes = encoder.encode(key);
    const plainBytes = encoder.encode(plain);
    const cryptoKey = await globalThis.crypto.subtle.importKey(
      "raw",
      keyBytes,
      { name: "AES-GCM" },
      false,
      ["encrypt"],
    );
    const encrypted = await globalThis.crypto.subtle.encrypt(
      { name: "AES-GCM", iv, tagLength: 128 },
      cryptoKey,
      plainBytes,
    );
    return `${bytesToBase64(iv)}.${bytesToBase64(new Uint8Array(encrypted))}`;
  }

  function pickMotionType(venueData) {
    const motionTypes = venueData?.motionTypes;
    if (!Array.isArray(motionTypes) || !motionTypes.length) {
      throw Error("场馆信息缺少 motionTypes");
    }
    const tennis = motionTypes.find(item => item && typeof item === "object" && String(item.name || "").includes("网球"));
    const picked = tennis || motionTypes[0];
    if (!picked || typeof picked !== "object") throw Error("场馆 motionTypes 格式无效");
    return picked;
  }

  function tensionLabel(tension) {
    if (tension === null || tension === undefined || tension === "") return "";
    const labels = apiRules().tensionLabels;
    const key = String(Number.isNaN(Number(tension)) ? tension : parseInt(tension, 10));
    if (Object.hasOwn(labels, key)) return labels[key];
    return typeof tension === "string" && Number.isNaN(Number(tension)) ? tension : "";
  }

  function hourToSlotIndex(hour) {
    const { openHour, closeHour } = rules();
    if (!Number.isInteger(hour) || hour < openHour || hour >= closeHour) {
      throw Error(`小时必须在 ${openHour} 到 ${closeHour - 1} 之间：${hour}`);
    }
    return hour - openHour;
  }

  function periodLabel(hour) {
    hourToSlotIndex(hour);
    return `${String(hour).padStart(2, "0")}:00-${String(hour + 1).padStart(2, "0")}:00`;
  }

  function slotAvailable(field, hour) {
    const idx = hourToSlotIndex(hour);
    const priceList = field?.priceList;
    if (!Array.isArray(priceList) || idx >= priceList.length) return false;
    const cell = priceList[idx];
    if (!cell || typeof cell !== "object") return false;
    return cell.status === 0 || cell.status === "0";
  }

  function buildSpaces(field, hour) {
    const idx = hourToSlotIndex(hour);
    const priceList = field?.priceList;
    if (!Array.isArray(priceList) || idx >= priceList.length) {
      throw Error(`场地 ${field?.fieldName || "?"} 缺少 ${String(hour).padStart(2, "0")}:00 时段数据`);
    }
    const cell = priceList[idx];
    if (!cell || typeof cell !== "object") throw Error("priceList 时段项格式无效");
    const item = structuredClone(cell);
    item.scheduleTime = periodLabel(hour);
    item.subSitename = field.fieldName;
    item.subSiteId = field.fieldId;
    item.tensity = field.fieldDetailStatus;
    item.venueNum = 1;
    item.status = 1;
    return JSON.parse(JSON.stringify([item]).replace(/price/g, "venuePrice"));
  }

  function buildOrderPayload(venueId, motionType, targetDateStr, spaces) {
    const { schoolOrigin, api } = rules();
    return {
      venTypeId: motionType.id,
      venueId,
      fieldType: motionType.name,
      returnUrl: `${schoolOrigin}${api.endpoints.returnUrlPath}`,
      scheduleDate: targetDateStr,
      week: String(new Date(`${targetDateStr}T12:00:00+08:00`).getUTCDay()),
      spaces,
      tenSity: tensionLabel(motionType.tension),
    };
  }

  function isDailyLimitMessage(msg) {
    const text = String(msg || "");
    return apiRules().rateLimitKeywords.daily.some(keyword => text.includes(keyword));
  }

  function isFrequentMessage(msg) {
    const text = String(msg || "");
    return apiRules().rateLimitKeywords.frequent.some(keyword => text.includes(keyword));
  }

  function hasResultCode(code) {
    if (typeof code === "number") return Number.isFinite(code);
    if (typeof code === "string") return code.trim().length > 0;
    return false;
  }

  function classifyConfirmResponse(payload) {
    if (!payload || typeof payload !== "object" || Array.isArray(payload) || !hasResultCode(payload.code)) {
      return "unknown";
    }
    const code = payload?.code;
    const msg = String(payload?.msg || "");
    const { success, captcha, profile } = apiRules().responseCodes;
    const matches = list => list.some(c => code === c || code === String(c));
    if (matches(success)) return "success";
    if (matches(captcha)) return "captcha";
    if (matches(profile)) return "profile";
    if (isFrequentMessage(msg) || isDailyLimitMessage(msg)) return "rate";
    return "taken_or_other";
  }

  function isServerError(payload) {
    const code = payload?.code;
    const msg = String(payload?.msg || "");
    const { serverError } = apiRules().responseCodes;
    if (serverError.some(c => code === c || code === String(c))) return true;
    return apiRules().serverErrorKeywords.some(keyword => msg.includes(keyword));
  }

  function extractCourtNumber(field) {
    const match = String(field?.fieldName || "").match(/(\d+)/);
    return match ? Number(match[1]) : null;
  }

  function getOrCreateDeviceId() {
    let id = globalThis.localStorage.getItem("venue-device-id");
    if (!id) {
      id = `d-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 11)}`;
      globalThis.localStorage.setItem("venue-device-id", id);
    }
    return id;
  }

  async function fetchJson(path, { method = "GET", headers = {}, body = null, timeoutMs = apiRules().requestTimeoutMs || 22000, suppressFrequent = false, nonJsonAsLoading = false } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const resp = await globalThis.fetch(path, {
        method,
        credentials: "include",
        headers: {
          "X-Device-Id": getOrCreateDeviceId(),
          ...headers,
        },
        body,
        signal: controller.signal,
      });
      const finalUrl = String(resp.url || "").toLowerCase();
      if (finalUrl.includes("/login") || finalUrl.includes("jaccount.sjtu.edu.cn") || resp.status === 401 || resp.status === 403) {
        return { kind: "login", message: "请在学校页面完成登录" };
      }
      let clockOffsetSeconds = null;
      const dateHeader = resp.headers?.get?.("date");
      if (dateHeader) {
        const parsed = Date.parse(dateHeader);
        if (Number.isFinite(parsed)) clockOffsetSeconds = (parsed - Date.now()) / 1000;
      }
      const text = await resp.text();
      let payload;
      try {
        payload = JSON.parse(text);
      } catch {
        if (nonJsonAsLoading || resp.status >= 500 || resp.status === 0) {
          return { kind: "loading", message: `接口返回非 JSON 响应（HTTP ${resp.status}），服务端异常` };
        }
        return { kind: "login", message: "请在学校页面完成登录" };
      }
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
        return { kind: "loading", message: "接口返回格式异常，正在重试" };
      }
      const msg = String(payload.msg || "");
      if (isDailyLimitMessage(msg)) {
        return { kind: "daily_limit", message: `学校系统提示：${msg}` };
      }
      if (!suppressFrequent && isFrequentMessage(msg)) {
        return { kind: "frequent", message: `学校系统提示：${msg}` };
      }
      return { kind: "ready", payload, clockOffsetSeconds };
    } catch (err) {
      if (err?.name === "AbortError") {
        return { kind: "loading", message: "学校接口响应超时，正在重试", timedOut: true };
      }
      return { kind: "loading", message: `接口请求失败：${err?.message || err}` };
    } finally {
      clearTimeout(timer);
    }
  }

  async function warmup(venueUrlId) {
    const { endpoints } = apiRules();
    const userRes = await fetchJson(endpoints.currentUser);
    if (userRes.kind !== "ready") return userRes;
    if (!userRes.payload.data) return { kind: "login", message: "请在学校页面完成登录" };

    const venueRes = await fetchJson(endpoints.venueInfo, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
      body: `id=${encodeURIComponent(venueUrlId)}`,
    });
    if (venueRes.kind !== "ready") return venueRes;
    const venueData = venueRes.payload.data;
    if (!venueData || !venueData.venueId) {
      throw Error(`获取场馆信息失败：${venueRes.payload.msg || "数据为空"}`);
    }
    const motionType = pickMotionType(venueData);
    return {
      kind: "ready",
      venueId: String(venueData.venueId),
      motionType: { id: motionType.id, name: motionType.name, tension: motionType.tension },
      clockOffsetSeconds: venueRes.clockOffsetSeconds ?? userRes.clockOffsetSeconds,
    };
  }

  async function checkUser() {
    const userRes = await fetchJson(apiRules().endpoints.currentUser);
    if (userRes.kind !== "ready") return userRes;
    if (!userRes.payload.data) return { kind: "login", message: "请在学校页面完成登录" };
    return { kind: "ready" };
  }

  async function findDateId(venueUrlId, motionTypeId, todayStr, targetDateStr) {
    const res = await fetchJson(apiRules().endpoints.dateList, {
      method: "POST",
      headers: { "Content-Type": "application/json;charset=utf-8" },
      body: JSON.stringify({ id: venueUrlId, feildType: motionTypeId, date: todayStr }),
    });
    if (res.kind !== "ready") return res;
    const entries = Array.isArray(res.payload.data) ? res.payload.data : [];
    const matched = entries.find(item => item && typeof item === "object" && item.date === targetDateStr);
    return {
      kind: "ready",
      found: Boolean(matched),
      dateId: matched ? String(matched.dateId) : null,
    };
  }

  async function queryCandidates(motionTypeId, targetDateStr, venueId, dateId, times, courts) {
    const res = await fetchJson(apiRules().endpoints.fieldSituation, {
      method: "POST",
      headers: { "Content-Type": "application/json;charset=utf-8" },
      body: JSON.stringify({ fieldType: motionTypeId, date: targetDateStr, venueId, dateId }),
    });
    if (res.kind !== "ready") return res;
    if (res.payload.code !== 0 && res.payload.code !== "0") {
      return {
        kind: "loading",
        message: `查询空场失败（code=${res.payload.code}）：${res.payload.msg || ""}`,
        apiError: true,
      };
    }
    const fields = Array.isArray(res.payload.data) ? res.payload.data : [];
    const byCourt = new Map();
    for (const field of fields) {
      const n = extractCourtNumber(field);
      if (n !== null && !byCourt.has(n)) byCourt.set(n, field);
    }
    const candidates = [];
    for (const timeRange of times) {
      const hour = Number(String(timeRange).slice(0, 2));
      const hourStr = `${String(hour).padStart(2, "0")}:00`;
      for (const court of courts) {
        const field = byCourt.get(Number(court));
        if (field && slotAvailable(field, hour)) {
          candidates.push({ hour: hourStr, court: Number(court), fieldId: String(field.fieldId) });
        }
      }
    }
    return { kind: "ready", fields, fieldCount: fields.length, candidates };
  }

  async function confirmOrder(payload) {
    const sessionKey = generateSessionKey();
    const timestampMs = String(Date.now());
    const sid = rsaEncryptB64(sessionKey);
    const tim = rsaEncryptB64(timestampMs);
    const body = await aesGcmEncrypt(JSON.stringify(payload), sessionKey);
    const res = await fetchJson(apiRules().endpoints.confirmOrder, {
      method: "POST",
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
        Accept: "application/json, text/plain, */*",
        sid,
        tim,
      },
      body,
      suppressFrequent: true,
      nonJsonAsLoading: true,
    });
    if (res.kind !== "ready") return res;
    const raw = res.payload;
    const msg = String(raw.msg || "");
    return {
      kind: "ready",
      code: raw.code,
      msg,
      data: raw.data,
      responseKind: classifyConfirmResponse(raw),
      serverError: isServerError(raw),
      dailyLimit: isDailyLimitMessage(msg),
    };
  }

  function normalizeOrderId(rawOrderId) {
    if (typeof rawOrderId === "number") {
      return Number.isFinite(rawOrderId) ? String(rawOrderId).trim() : "";
    }
    if (typeof rawOrderId === "string") {
      return rawOrderId.trim();
    }
    return "";
  }

  function evaluateOrderDetail(detailResp, expected = {}) {
    if (!detailResp || typeof detailResp !== "object" || Array.isArray(detailResp)) {
      return { status: "unverified", verified: false, orderState: "", reason: "订单详情返回格式异常" };
    }
    if (Object.hasOwn(detailResp, "code") && detailResp.code !== null && detailResp.code !== undefined && detailResp.code !== 0 && detailResp.code !== "0") {
      return { status: "unverified", verified: false, orderState: "", reason: "订单详情返回格式异常" };
    }
    const detail = detailResp.data;
    if (!detail || typeof detail !== "object" || Array.isArray(detail)) {
      return { status: "unverified", verified: false, orderState: "", reason: "订单详情返回格式异常" };
    }

    const rawState = detail.orderstateid;
    const orderState = rawState === null || rawState === undefined ? "" : String(rawState).trim();

    const expectedVenueId = String(expected.venueId || "").trim();
    const actualVenueId = detail.venueid === null || detail.venueid === undefined ? "" : String(detail.venueid).trim();
    if (expectedVenueId && actualVenueId !== expectedVenueId) {
      return { status: "mismatch", verified: false, orderState, reason: "场馆不一致" };
    }

    const targetDateStr = String(expected.targetDate || "").trim();
    const expectedTime = String(expected.scheduleTime || "").replace(/\s+/g, "");
    const expectedFieldName = String(expected.fieldName || "").trim();
    const expectedFieldId = expected.fieldId === null || expected.fieldId === undefined ? "" : String(expected.fieldId).trim();

    const spaces = detail.space;
    if (!Array.isArray(spaces) || !spaces.length) {
      return { status: "mismatch", verified: false, orderState, reason: "日期、时段或场地不一致" };
    }

    const matched = spaces.some(space => {
      if (!space || typeof space !== "object" || Array.isArray(space)) return false;
      const spaceDate = String(space.scheduleDate || "").slice(0, 10);
      if (targetDateStr && spaceDate !== targetDateStr) return false;
      const spaceTime = String(space.scheduleTime || "").replace(/\s+/g, "");
      if (expectedTime && spaceTime !== expectedTime) return false;
      const spaceName = String(space.subSitename || "").trim();
      if (expectedFieldName && spaceName !== expectedFieldName) return false;
      const rawSubSiteId = space.subSiteId;
      const spaceFieldId = rawSubSiteId === null || rawSubSiteId === undefined ? "" : String(rawSubSiteId).trim();
      if (expectedFieldId && spaceFieldId && spaceFieldId !== expectedFieldId) return false;
      return true;
    });

    if (!matched) {
      return { status: "mismatch", verified: false, orderState, reason: "日期、时段或场地不一致" };
    }

    const verifyCfg = apiRules().orderVerify || {};
    const confirmedStates = (verifyCfg.confirmedStates || ["1", "16"]).map(String);
    const unpaidStates = (verifyCfg.unpaidStates || ["0", "9"]).map(String);
    const cancelledStates = (verifyCfg.cancelledStates || ["2", "8", "23"]).map(String);

    if (confirmedStates.includes(orderState)) {
      return { status: "confirmed", verified: true, orderState, reason: "" };
    }
    if (unpaidStates.includes(orderState)) {
      return { status: "unpaid", verified: true, orderState, reason: "" };
    }
    if (cancelledStates.includes(orderState)) {
      return { status: "cancelled", verified: false, orderState, reason: "订单已取消或支付超时" };
    }
    return {
      status: "unknown_state",
      verified: false,
      orderState,
      reason: `未知订单状态码：${orderState || "空"}`,
    };
  }

  async function verifyAndOpenOrder(orderId, expected, { wait = null } = {}) {
    const id = normalizeOrderId(orderId);
    const { endpoints, orderVerify } = apiRules();
    const expectedObj = typeof expected === "string" ? { targetDate: expected } : (expected || {});
    const maxAttempts = Number(orderVerify?.maxAttempts || 3);
    const retryDelayMs = Number(orderVerify?.retryDelayMs || 1000);
    const requestTimeoutMs = Number(orderVerify?.requestTimeoutMs || 6000);
    const waitFn = typeof wait === "function" ? wait : (ms => new Promise(resolve => setTimeout(resolve, ms)));

    let evaluation = { status: "unverified", verified: false, orderState: "", reason: "未获取到订单详情" };
    if (id) {
      for (let attempt = 1; attempt <= maxAttempts; attempt++) {
        try {
          const res = await fetchJson(`${endpoints.orderDetail}?orderId=${encodeURIComponent(id)}`, {
            timeoutMs: requestTimeoutMs,
          });
          if (res.kind === "ready") {
            evaluation = evaluateOrderDetail(res.payload, expectedObj);
          } else {
            evaluation = {
              status: "unverified",
              verified: false,
              orderState: "",
              reason: res.message || "订单详情查询失败",
            };
          }
        } catch (err) {
          evaluation = {
            status: "unverified",
            verified: false,
            orderState: "",
            reason: String(err?.message || err),
          };
        }
        if (evaluation.status !== "unverified") break;
        if (attempt < maxAttempts) {
          try {
            await waitFn(retryDelayMs);
          } catch {
            break;
          }
        }
      }
      try {
        globalThis.sessionStorage.setItem("newOrderDetailsId", id);
      } catch {}
    } else {
      evaluation = { status: "unverified", verified: false, orderState: "", reason: "缺少有效订单号" };
    }
    try {
      globalThis.location.href = `${rules().schoolOrigin}${endpoints.orderDetailRoute}`;
    } catch {}
    return {
      kind: "ready",
      orderId: id,
      verified: evaluation.verified,
      verifyStatus: evaluation.status,
      orderState: evaluation.orderState,
      reason: evaluation.reason,
    };
  }

  globalThis.SJTU_API = Object.freeze({
    bytesToBase64,
    base64ToBytes,
    parseSpkiRsaPublicKey,
    rsaEncryptB64,
    generateSessionKey,
    aesGcmEncrypt,
    pickMotionType,
    tensionLabel,
    hourToSlotIndex,
    periodLabel,
    slotAvailable,
    buildSpaces,
    buildOrderPayload,
    classifyConfirmResponse,
    isServerError,
    isDailyLimitMessage,
    isFrequentMessage,
    extractCourtNumber,
    getOrCreateDeviceId,
    normalizeOrderId,
    evaluateOrderDetail,
    warmup,
    checkUser,
    findDateId,
    queryCandidates,
    confirmOrder,
    verifyAndOpenOrder,
  });
})();
