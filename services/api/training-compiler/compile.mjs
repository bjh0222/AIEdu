import {runClang} from "@yowasp/clang";
import {readFileSync} from "node:fs";

console.log = console.info = (...args) => { if(!String(args[0]).startsWith("yowasp-llvm:")) console.error(...args); };
const src = readFileSync(0,"utf8");
const isC = process.argv[2] === "C17";
const filename = isC ? "main.c" : "main.cpp";
const headers = "algorithm array bitset cctype climits cmath cstdio cstdlib cstring deque functional iomanip iostream limits map numeric queue set sstream stack string tuple unordered_map unordered_set utility vector".split(" ");
const all = headers.map(h => "#include <"+h+">").join("\n");
try {
  const language = isC ? ["clang", "-std=c17"] : ["clang++", "-std=c++17", "-fno-exceptions"];
  const out = await runClang([...language,"-Wl,-z,stack-size=4194304","-O1","-ferror-limit=4","-I.",filename,"-lc-printscan-long-double","-o","answer.wasm"],
    {[filename]:src, bits:{"stdc++.h":all}});
  process.stdout.write(out["answer.wasm"]);
} catch (error) {
  console.error(String(error).slice(0,500));
  process.exitCode = 1;
}
