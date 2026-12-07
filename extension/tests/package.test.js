import test from "node:test";
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {readFileSync,existsSync} from "node:fs";
import {fileURLToPath} from "node:url";
import vm from "node:vm";
import "../booking-rules.js";
const read=path=>readFileSync(new URL("../"+path,import.meta.url),"utf8");
test("Manifest 仅声明已批准的学校权限，所有入口存在",()=>{
  const m=JSON.parse(read("manifest.json"));assert.equal(m.manifest_version,3);
  assert.deepEqual(m.host_permissions,["https://sports.sjtu.edu.cn/*"]);
  assert.deepEqual([...m.permissions].sort(),["storage","alarms","sidePanel","notifications","offscreen"].sort());
  for(const file of [m.background.service_worker,m.side_panel.default_path,...m.content_scripts.flatMap(s=>s.js),...Object.values(m.icons)]) assert.ok(existsSync(new URL("../"+file,import.meta.url)),file);
  assert.equal(m.content_scripts[0].all_frames,false);
});
test("Python 运行时解析的规则与 extension/booking-rules.js 一致",()=>{
  const out=spawnSync("python",["-X","utf8","-c","import json; from sjtu_tennis_toolkit.runtime import load_booking_rules; print(json.dumps(load_booking_rules(), ensure_ascii=False))"],{
    cwd:fileURLToPath(new URL("../../",import.meta.url)),
    encoding:"utf8",
  });
  assert.equal(out.status,0,out.stderr);
  assert.deepEqual(globalThis.SJTU_BOOKING_RULES,JSON.parse(out.stdout));
  const manifest=JSON.parse(read("manifest.json"));
  assert.deepEqual(manifest.host_permissions,[globalThis.SJTU_BOOKING_RULES.schoolOrigin+"/*"]);
});
test("页面探针引用的几何字段均已在 SJTU_PROBES.geometry 中声明",()=>{
  const probesSource=read("probes.js");
  const sandbox={};
  vm.runInNewContext(read("booking-rules.js"),sandbox);
  vm.runInNewContext(probesSource,sandbox);
  const geomKeys=new Set(Object.keys(sandbox.SJTU_PROBES.geometry));
  const usedKeys=new Set([...probesSource.matchAll(/\bgeom\.([A-Za-z][A-Za-z0-9]*)/g)].map(m=>m[1]));
  assert.ok(usedKeys.size>0);
  for(const key of usedKeys) assert.ok(geomKeys.has(key),`missing geometry key: ${key}`);
  assert.equal(sandbox.SJTU_PROBES.geometry.courtCount,globalThis.SJTU_BOOKING_RULES.courtCount);
});
test("页面探针和接口客户端是静态可执行函数，无 eval 或远程加载",()=>{
  const sandbox={};
  vm.runInNewContext(read("booking-rules.js"),sandbox);
  vm.runInNewContext(read("probes.js"),sandbox);
  vm.runInNewContext(read("api.js"),sandbox);
  for(const name of ["cell","scan","dates","grid","notice","scroll"]) assert.equal(typeof sandbox.SJTU_PROBES[name],"function");
  for(const name of ["rsaEncryptB64","generateSessionKey","aesGcmEncrypt","buildSpaces","buildOrderPayload","confirmOrder"]) assert.equal(typeof sandbox.SJTU_API[name],"function");
  assert.equal(sandbox.SJTU_PROBES.geometry.courtCount,globalThis.SJTU_BOOKING_RULES.courtCount);
  for(const file of ["api.js","content.js","probes.js","background.js","controller.js","sidepanel.js"]) assert.doesNotMatch(read(file),/\beval\s*\(|new\s+Function\s*\(/);
});
