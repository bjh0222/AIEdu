import {runClang} from "@yowasp/clang";
import {readFileSync} from "node:fs";

console.log = console.info = (...args) => { if(!String(args[0]).startsWith("yowasp-llvm:")) console.error(...args); };
const src = readFileSync(0,"utf8");
const headers = "algorithm array bitset cctype climits cmath cstdio cstdlib cstring deque functional iomanip iostream limits map numeric queue set sstream stack string tuple unordered_map unordered_set utility vector".split(" ");
const all = headers.map(h => "#include <"+h+">").join("\n");
try {
  const out = await runClang(["clang++","-std=c++17","-fno-exceptions","-Wl,-z,stack-size=4194304","-O1","-ferror-limit=4","-I.","main.cpp","-lc-printscan-long-double","-o","answer.wasm"],
    {"main.cpp":src, bits:{"stdc++.h":all}});
  process.stdout.write(out["answer.wasm"]);
} catch (error) {
  console.error(String(error).slice(0,500));
  process.exitCode = 1;
}
