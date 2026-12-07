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
test("插件的规则文件与 Python 读取的源文件一致",()=>{
  const source=readFileSync(new URL("../../sjtu_tennis_toolkit/booking_rules.json",import.meta.url),"utf8");
  assert.deepEqual(globalThis.SJTU_BOOKING_RULES,JSON.parse(source));
  const manifest=JSON.parse(read("manifest.json"));
  assert.deepEqual(manifest.host_permissions,[globalThis.SJTU_BOOKING_RULES.schoolOrigin+"/*"]);
});
test("插件的页面探针与 Python sync_probes 生成结果一致",()=>{
  const out=spawnSync("python",["-X","utf8","-c","from extension.tools.sync_probes import generate; print(generate(), end='')"],{
    cwd:fileURLToPath(new URL("../../",import.meta.url)),
    encoding:"utf8",
  });
  assert.equal(out.status,0,out.stderr);
  assert.equal(read("probes.js").replace(/\r\n/g,"\n"),out.stdout.replace(/\r\n/g,"\n"));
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
